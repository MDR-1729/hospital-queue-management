from datetime import date, datetime, time, timedelta

from django.contrib import messages
from django.contrib.auth import get_user_model, login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import AuthenticationForm
from django.db import IntegrityError, transaction
from django.db.models import Count, Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.text import slugify
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from .models import (
    Appointment, Branch, Organization, Queue, QueueEvent, QueueToken, Service,
    ServiceCounter, UserProfile,
)
from .forms import TeamMemberCreationForm

User = get_user_model()
APPOINTMENT_SLOT_MINUTES = 30
APPOINTMENT_DAYS_AHEAD = 30
APPOINTMENT_OPENING_TIME = time(9, 0)
APPOINTMENT_CLOSING_TIME = time(17, 0)

def _profile(user):
    profile, _ = UserProfile.objects.get_or_create(user=user)
    if user.is_superuser and profile.role != UserProfile.Role.SUPER_ADMIN:
        profile.role = UserProfile.Role.SUPER_ADMIN
        profile.save(update_fields=["role"])
    return profile


def _is_platform_admin(user):
    return user.is_superuser or _profile(user).role == UserProfile.Role.SUPER_ADMIN


def _queues_for_user(user):
    queues = Queue.objects.select_related("service__branch__organization")
    if _is_platform_admin(user):
        return queues
    profile = _profile(user)
    if profile.role == UserProfile.Role.CUSTOMER or not profile.organization_id:
        return queues.none()
    queues = queues.filter(service__branch__organization_id=profile.organization_id)
    if profile.role == UserProfile.Role.STAFF:
        if not profile.branch_id:
            return queues.none()
        queues = queues.filter(service__branch_id=profile.branch_id)
    return queues


def _services_for_user(user):
    services = Service.objects.select_related("branch__organization")
    if _is_platform_admin(user):
        return services
    profile = _profile(user)
    if profile.role == UserProfile.Role.CUSTOMER or not profile.organization_id:
        return services.none()
    services = services.filter(branch__organization_id=profile.organization_id)
    if profile.role == UserProfile.Role.STAFF:
        if not profile.branch_id:
            return services.none()
        services = services.filter(branch_id=profile.branch_id)
    return services


def _can_manage_queue(user, queue):
    if not user.is_authenticated:
        return False
    if _is_platform_admin(user):
        return True
    profile = _profile(user)
    if profile.role == UserProfile.Role.CUSTOMER:
        return False
    branch = queue.service.branch
    if profile.organization_id != branch.organization_id:
        return False
    if profile.role == UserProfile.Role.ORG_ADMIN:
        return True
    return profile.role == UserProfile.Role.STAFF and profile.branch_id == branch.id


def _record(token, event_type, actor=None, note=""):
    QueueEvent.objects.create(
        token=token, event_type=event_type, actor=actor, note=note
    )


def _available_counter(service, exclude_token=None):
    busy_tokens = QueueToken.objects.filter(
        queue__service=service,
        queue__date=timezone.localdate(),
        status__in=[QueueToken.Status.CALLED, QueueToken.Status.SERVING],
    )
    if exclude_token:
        busy_tokens = busy_tokens.exclude(pk=exclude_token.pk)
    busy_counter_ids = busy_tokens.values_list("counter_id", flat=True)
    return service.counters.filter(is_active=True).exclude(pk__in=busy_counter_ids).first()


def _call_token(token, actor):
    if token.status != QueueToken.Status.WAITING:
        return False
    counter = _available_counter(token.queue.service)
    if not counter:
        return False
    token.status = QueueToken.Status.CALLED
    token.counter = counter
    token.called_at = timezone.now()
    token.save(update_fields=["status", "counter", "called_at"])
    _record(token, QueueEvent.EventType.CALLED, actor)
    return True


@login_required
def dashboard(request):
    profile = _profile(request.user)
    is_platform_admin = _is_platform_admin(request.user)
    if profile.role == UserProfile.Role.CUSTOMER and not is_platform_admin:
        return redirect("join_queue")
    queues = _queues_for_user(request.user)
    today = timezone.localdate()
    branches = Branch.objects.filter(is_active=True)
    if not is_platform_admin and profile.organization_id:
        branches = branches.filter(organization_id=profile.organization_id)
    if profile.role == UserProfile.Role.STAFF and profile.branch_id:
        branches = branches.filter(id=profile.branch_id)

    today_queues = queues.filter(date=today, service__branch__in=branches)
    tokens = QueueToken.objects.filter(queue__in=today_queues)
    waiting = tokens.filter(status=QueueToken.Status.WAITING)
    called = tokens.filter(status=QueueToken.Status.CALLED)
    serving = tokens.filter(status=QueueToken.Status.SERVING)
    completed = tokens.filter(status=QueueToken.Status.COMPLETED)
    wait_durations = [
        (called - joined).total_seconds() / 60
        for joined, called in tokens.filter(
            status=QueueToken.Status.COMPLETED, called_at__isnull=False
        ).values_list("joined_at", "called_at")
    ]
    average_wait_minutes = round(sum(wait_durations) / len(wait_durations)) if wait_durations else 0
    services = Service.objects.filter(branch__in=branches)
    recent_tokens = tokens.select_related("queue__service", "counter").order_by("-joined_at")[:6]
    service_stats = list(services.annotate(
        token_count=Count(
            "queues__tokens",
            filter=Q(queues__date=today),
        )
    ).order_by("-token_count", "name").values("name", "token_count"))
    chart_total = sum(service["token_count"] for service in service_stats)
    chart_services = []
    palette = ["#3478ed", "#20bb88", "#f4b740", "#ee7482", "#a7b3c4"]

    for index, service in enumerate(service_stats[:5]):
        chart_services.append({
            "name": service["name"],
            "value": service["token_count"],
            "color": palette[index],
        })

    other_count = sum(service["token_count"] for service in service_stats[5:])
    if other_count:
        chart_services.append({
            "name": "Other services",
            "value": other_count,
            "color": palette[4],
        })
    elif len(service_stats) > 5:
        chart_services.append({
            "name": "Other services",
            "value": 0,
            "color": palette[4],
        })

    hour_counts = []
    for hour in range(8, 19):
        hour_counts.append({
            "hour": f"{hour:02d}:00",
            "count": tokens.filter(joined_at__hour=hour).count(),
        })
    max_hour = max([point["count"] for point in hour_counts] or [1]) or 1
    for point in hour_counts:
        point["bar_height"] = max(3, round(point["count"] / max_hour * 100))

    active_counters = ServiceCounter.objects.filter(
        service__in=services.filter(is_active=True),
        is_active=True,
        tokens__queue__in=today_queues,
        tokens__status__in=[QueueToken.Status.CALLED, QueueToken.Status.SERVING],
    ).distinct().count()
    return render(request, "app/dashboard.html", {
        "display_name": request.user.get_full_name() or request.user.username,
        "total_today": tokens.count(),
        "served_today": completed.count(),
        "waiting_count": waiting.count(),
        "called_count": called.count(),
        "serving_count": serving.count(),
        "counter_count": active_counters,
        "average_wait": average_wait_minutes,
        "recent_tokens": recent_tokens,
        "services": services,
        "chart_services": chart_services,
        "chart_total": chart_total,
        "hour_counts": hour_counts,
        "max_hour": max_hour,
        "active_page": "dashboard",
    })


def sign_in(request):
    if request.user.is_authenticated:
        return redirect("dashboard")
    form = AuthenticationForm(request, data=request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = form.get_user()
        login(request, user)
        if _profile(user).role == UserProfile.Role.CUSTOMER and not _is_platform_admin(user):
            return redirect("join_queue")
        return redirect(request.GET.get("next") or "dashboard")
    return render(request, "app/login.html", {"form": form, "public_page": True})


@login_required
def live_queue(request):
    if _profile(request.user).role == UserProfile.Role.CUSTOMER and not _is_platform_admin(request.user):
        messages.error(request, "Patient accounts cannot access staff queue tools.")
        return redirect("join_queue")
    queues = _queues_for_user(request.user).filter(date=timezone.localdate())
    tokens = QueueToken.objects.filter(queue__in=queues).select_related(
        "queue__service__branch", "counter", "customer"
    )
    selected_status = request.GET.get("status", "")
    if selected_status:
        tokens = tokens.filter(status=selected_status)
    return render(request, "app/live_queue.html", {
        "tokens": tokens.order_by("joined_at"),
        "status_choices": QueueToken.Status.choices,
        "selected_status": selected_status,
        "queues": queues,
        "active_page": "queue",
    })


@login_required
@require_POST
def call_next(request, queue_id):
    queue = get_object_or_404(_queues_for_user(request.user), pk=queue_id, date=timezone.localdate())
    if not _can_manage_queue(request.user, queue):
        messages.error(request, "You do not have permission to manage this branch.")
        return redirect("live_queue")
    if not queue.is_open:
        messages.error(request, "This queue is closed.")
        return redirect("live_queue")
    with transaction.atomic():
        queue = Queue.objects.select_for_update().get(pk=queue.pk)
        token = QueueToken.objects.select_for_update().filter(
            queue=queue, status=QueueToken.Status.WAITING
        ).order_by("joined_at").first()
        if token and not _call_token(token, request.user):
            messages.error(request, "No available active counter is configured for this service.")
        elif token:
            messages.success(request, f"{token.token_number} has been called.")
        else:
            messages.info(request, "There are no waiting patients in this queue.")
    return redirect("live_queue")


@login_required
@require_POST
def token_action(request, token_id, action):
    token = get_object_or_404(
        QueueToken.objects.select_related("queue__service__branch", "queue__service"),
        pk=token_id,
    )
    if not _can_manage_queue(request.user, token.queue):
        messages.error(request, "You do not have permission to manage this token.")
        return redirect("join_queue" if _profile(request.user).role == UserProfile.Role.CUSTOMER else "live_queue")
    transitions = {
        "call": (QueueToken.Status.WAITING, QueueToken.Status.CALLED, QueueEvent.EventType.CALLED),
        "serve": (QueueToken.Status.CALLED, QueueToken.Status.SERVING, QueueEvent.EventType.SERVING),
        "complete": (
            (QueueToken.Status.CALLED, QueueToken.Status.SERVING),
            QueueToken.Status.COMPLETED, QueueEvent.EventType.COMPLETED,
        ),
        "skip": (
            (QueueToken.Status.WAITING, QueueToken.Status.CALLED),
            QueueToken.Status.SKIPPED, QueueEvent.EventType.SKIPPED,
        ),
        "no-show": (QueueToken.Status.CALLED, QueueToken.Status.NO_SHOW, QueueEvent.EventType.NO_SHOW),
    }
    if action not in transitions:
        messages.error(request, "Unknown queue action.")
        return redirect("live_queue")
    previous, new_status, event = transitions[action]
    with transaction.atomic():
        Queue.objects.select_for_update().get(pk=token.queue_id)
        token = QueueToken.objects.select_for_update().select_related("queue__service").get(pk=token.pk)
        allowed_previous = previous if isinstance(previous, tuple) else (previous,)
        if token.status not in allowed_previous:
            messages.error(request, f"This action is not available for a {token.get_status_display().lower()} token.")
        elif action == "call" and not _available_counter(token.queue.service, token):
            messages.error(request, "No available active counter is configured for this service.")
        else:
            token.status = new_status
            updates = ["status"]
            if action == "call":
                token.counter = _available_counter(token.queue.service, token)
                token.called_at = timezone.now()
                updates.extend(["counter", "called_at"])
            elif action == "serve":
                token.started_at = timezone.now()
                updates.append("started_at")
            elif action == "complete":
                token.completed_at = timezone.now()
                updates.append("completed_at")
            token.save(update_fields=updates)
            _record(token, event, request.user)
            messages.success(request, f"{token.token_number} updated to {token.get_status_display()}.")
    return redirect("live_queue")


def patient_portal(request):
    return render(request, "app/patient_portal.html", {"public_page": True})


def join_token(request):
    branches = Branch.objects.filter(is_active=True, services__is_active=True).distinct()
    branch_id = request.GET.get("branch")
    if branch_id:
        branches = branches.filter(pk=branch_id)
    services = Service.objects.filter(branch__in=branches, is_active=True).select_related(
        "branch", "branch__organization"
    )
    if request.method == "POST":
        service = get_object_or_404(
            Service.objects.select_related("branch"), pk=request.POST.get("service"), is_active=True,
            branch__is_active=True,
        )
        name = request.POST.get("name", "").strip()
        phone = request.POST.get("phone", "").strip()
        if not name or not phone:
            messages.error(request, "Please enter the patient's name and phone number.")
        else:
            today = timezone.localdate()
            try:
                with transaction.atomic():
                    Branch.objects.select_for_update().get(pk=service.branch_id)
                    queue, _ = Queue.objects.get_or_create(service=service, date=today)
                    queue = Queue.objects.select_for_update().get(pk=queue.pk)
                    number = QueueToken.objects.filter(
                        queue__service__branch=service.branch, queue__date=today
                    ).count() + 1001
                    active_ahead = queue.tokens.filter(status=QueueToken.Status.WAITING).count()
                    token = QueueToken.objects.create(
                        queue=queue, customer=request.user if request.user.is_authenticated else None,
                        token_number=f"QF-{number}", guest_name=name, guest_phone=phone,
                        estimated_wait_minutes=active_ahead * service.average_service_minutes,
                    )
                    _record(token, QueueEvent.EventType.JOINED, request.user if request.user.is_authenticated else None)
            except IntegrityError:
                messages.error(request, "We could not issue your token just now. Please try again.")
            else:
                return redirect("track_token", public_id=token.public_id)
    return render(request, "app/join.html", {"services": services, "public_page": True})


def _available_appointment_slots(service, selected_date):
    today = timezone.localdate()
    if selected_date < today or selected_date > today + timedelta(days=APPOINTMENT_DAYS_AHEAD):
        return []
    if selected_date.weekday() >= 5:
        return []

    booked_appointments = Appointment.objects.filter(
        service=service,
        starts_at__date=selected_date,
        status=Appointment.Status.BOOKED,
    )
    booked_starts = set(booked_appointments.values_list("starts_at", flat=True))
    current_time = timezone.now()
    current_slot = datetime.combine(selected_date, APPOINTMENT_OPENING_TIME)
    closing_time = datetime.combine(selected_date, APPOINTMENT_CLOSING_TIME)
    slots = []
    while current_slot < closing_time:
        starts_at = timezone.make_aware(
            current_slot, timezone.get_current_timezone()
        )
        if starts_at > current_time and starts_at not in booked_starts:
            slots.append({
                "value": starts_at.isoformat(),
                "label": timezone.localtime(starts_at).strftime("%I:%M %p").lstrip("0"),
            })
        current_slot += timedelta(minutes=APPOINTMENT_SLOT_MINUTES)
    return slots


def _appointment_page_context(selected_service=None, selected_date=None,
                              patient_name="", patient_phone=""):
    today = timezone.localdate()
    selected_date = selected_date or today
    services = Service.objects.filter(
        is_active=True, branch__is_active=True
    ).select_related("branch", "branch__organization")
    if selected_service:
        slots = _available_appointment_slots(
            selected_service, selected_date
        )
    else:
        slots = []
    return {
        "services": services,
        "selected_service": selected_service,
        "selected_date": selected_date,
        "min_date": today.isoformat(),
        "max_date": (today + timedelta(days=APPOINTMENT_DAYS_AHEAD)).isoformat(),
        "slots": slots,
        "patient_name": patient_name,
        "patient_phone": patient_phone,
        "public_page": True,
    }


def _parse_appointment_date(value):
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        return None


def book_appointment(request):
    services = Service.objects.filter(
        is_active=True, branch__is_active=True
    ).select_related("branch")
    service_key = request.POST.get("service") if request.method == "POST" else request.GET.get("service", "")
    selected_service = (
        services.filter(pk=service_key).first()
        if service_key and service_key.isdigit() else None
    )
    raw_date = request.POST.get("date") if request.method == "POST" else request.GET.get("date", "")
    selected_date = _parse_appointment_date(raw_date) if raw_date else timezone.localdate()
    if selected_date is None:
        selected_date = timezone.localdate()
        messages.error(request, "Choose a valid appointment date.")

    slots = _available_appointment_slots(selected_service, selected_date) if selected_service else []
    patient_name = request.POST.get("patient_name", "").strip()
    patient_phone = request.POST.get("patient_phone", "").strip()

    if request.method == "POST":
        if selected_service is None:
            messages.error(request, "Choose an active hospital department.")
        elif not patient_name or not patient_phone:
            messages.error(request, "Enter the patient's name and phone number.")
        else:
            selected_slot = next(
                (slot for slot in slots if slot["value"] == request.POST.get("slot")),
                None,
            )
            if selected_slot is None:
                messages.error(request, "That appointment time is unavailable. Choose another slot.")
            else:
                try:
                    with transaction.atomic():
                        appointment = Appointment.objects.create(
                            service=selected_service,
                            patient_name=patient_name,
                            patient_phone=patient_phone,
                            starts_at=datetime.fromisoformat(selected_slot["value"]),
                        )
                except IntegrityError:
                    messages.error(request, "That time was just booked. Please choose another slot.")
                else:
                    messages.success(request, "Your hospital appointment is confirmed.")
                    return redirect("manage_appointment", public_id=appointment.public_id)

    context = _appointment_page_context(
        selected_service, selected_date, patient_name, patient_phone
    )
    return render(request, "app/appointment_booking.html", context)


def _mark_past_appointments_missed(appointments):
    return appointments.filter(
        status=Appointment.Status.BOOKED,
        starts_at__lt=timezone.now() - timedelta(minutes=APPOINTMENT_SLOT_MINUTES),
    ).update(status=Appointment.Status.MISSED)


def manage_appointment(request, public_id):
    appointment = get_object_or_404(
        Appointment.objects.select_related("service__branch__organization"),
        public_id=public_id,
    )
    if (
        appointment.status == Appointment.Status.BOOKED
        and appointment.starts_at + timedelta(minutes=APPOINTMENT_SLOT_MINUTES) <= timezone.now()
    ):
        appointment.status = Appointment.Status.MISSED
        appointment.save(update_fields=["status", "updated_at"])

    today = timezone.localdate()
    raw_date = request.POST.get("date") if request.method == "POST" else request.GET.get("date", "")
    selected_date = _parse_appointment_date(raw_date) if raw_date else max(
        timezone.localtime(appointment.starts_at).date(), today
    )
    if selected_date is None:
        selected_date = today
        messages.error(request, "Choose a valid rescheduling date.")
    slots = _available_appointment_slots(
        appointment.service, selected_date
    )

    if request.method == "POST":
        action = request.POST.get("action")
        if action == "cancel":
            if appointment.status not in (Appointment.Status.BOOKED, Appointment.Status.MISSED):
                messages.error(request, "This appointment can no longer be cancelled.")
            else:
                appointment.status = Appointment.Status.CANCELLED
                appointment.save(update_fields=["status", "updated_at"])
                messages.success(request, "Your appointment has been cancelled.")
                return redirect("manage_appointment", public_id=appointment.public_id)
        elif action == "reschedule":
            if appointment.status not in (Appointment.Status.BOOKED, Appointment.Status.MISSED):
                messages.error(request, "Only booked or missed appointments can be rescheduled.")
            else:
                selected_slot = next(
                    (slot for slot in slots if slot["value"] == request.POST.get("slot")),
                    None,
                )
                if selected_slot is None:
                    messages.error(request, "Choose an available appointment time.")
                else:
                    try:
                        with transaction.atomic():
                            appointment = Appointment.objects.select_for_update().get(
                                pk=appointment.pk
                            )
                            appointment.rescheduled_from = appointment.starts_at
                            appointment.starts_at = datetime.fromisoformat(selected_slot["value"])
                            appointment.status = Appointment.Status.BOOKED
                            appointment.save(update_fields=[
                                "starts_at", "status", "rescheduled_from", "updated_at",
                            ])
                    except IntegrityError:
                        appointment.refresh_from_db()
                        messages.error(request, "That time was just booked. Please choose another slot.")
                    else:
                        messages.success(request, "Your appointment has been rescheduled.")
                        return redirect("manage_appointment", public_id=appointment.public_id)
        else:
            messages.error(request, "Choose whether to reschedule or cancel this appointment.")

    context = _appointment_page_context(
        appointment.service,
        selected_date,
    )
    context.update({
        "appointment": appointment,
        "public_page": True,
    })
    return render(request, "app/appointment_detail.html", context)


@login_required
def staff_appointments(request):
    profile = _profile(request.user)
    if profile.role == UserProfile.Role.CUSTOMER and not _is_platform_admin(request.user):
        messages.error(request, "Patient accounts cannot access staff appointment tools.")
        return redirect("join_queue")

    services = _services_for_user(request.user)
    appointments = Appointment.objects.filter(
        service__in=services,
        starts_at__date__gte=timezone.localdate(),
        starts_at__date__lte=timezone.localdate() + timedelta(days=APPOINTMENT_DAYS_AHEAD),
    ).select_related("service__branch").order_by("starts_at")
    _mark_past_appointments_missed(appointments)
    if request.method == "POST":
        appointment = get_object_or_404(
            appointments, pk=request.POST.get("appointment")
        )
        action = request.POST.get("action")
        if action not in ("complete", "no-show"):
            messages.error(request, "Unknown appointment action.")
        elif appointment.status not in (
            Appointment.Status.BOOKED, Appointment.Status.MISSED
        ):
            messages.error(request, "Only booked or missed appointments can be updated.")
        elif appointment.starts_at > timezone.now():
            messages.error(request, "This appointment has not started yet.")
        elif (
            action == "no-show"
            and appointment.starts_at + timedelta(minutes=APPOINTMENT_SLOT_MINUTES) > timezone.now()
        ):
            messages.error(request, "Mark an appointment missed only after its 30-minute slot ends.")
        else:
            appointment.status = (
                Appointment.Status.COMPLETED
                if action == "complete" else Appointment.Status.MISSED
            )
            appointment.save(update_fields=["status", "updated_at"])
            messages.success(request, f"Appointment marked {appointment.get_status_display().lower()}.")
        return redirect("staff_appointments")

    current_time = timezone.now()
    appointments = list(appointments)
    for appointment in appointments:
        appointment.can_update = (
            appointment.starts_at <= current_time
            and appointment.status in (
                Appointment.Status.BOOKED,
                Appointment.Status.MISSED,
            )
        )
        appointment.can_mark_missed = (
            appointment.status == Appointment.Status.BOOKED
            and appointment.starts_at + timedelta(minutes=APPOINTMENT_SLOT_MINUTES) <= current_time
        )
    return render(request, "app/staff_appointments.html", {
        "appointments": appointments,
        "current_time": current_time,
        "active_page": "appointments",
    })


def track_token(request, public_id):
    token = get_object_or_404(
        QueueToken.objects.select_related("queue__service__branch__organization", "counter"),
        public_id=public_id,
    )
    ahead = QueueToken.objects.filter(
        queue=token.queue, status=QueueToken.Status.WAITING, joined_at__lt=token.joined_at
    ).count() if token.status == QueueToken.Status.WAITING else 0
    return render(request, "app/track_token.html", {
        "token": token,
        "ahead": ahead,
        "estimated_wait": ahead * token.queue.service.average_service_minutes,
        "public_page": True,
    })


@require_POST
def cancel_token(request, public_id):
    token = get_object_or_404(QueueToken, public_id=public_id)
    with transaction.atomic():
        Queue.objects.select_for_update().get(pk=token.queue_id)
        token = QueueToken.objects.select_for_update().get(pk=token.pk)
        if token.status != QueueToken.Status.WAITING:
            messages.error(request, "Only a waiting token can be cancelled.")
        else:
            token.status = QueueToken.Status.CANCELLED
            token.save(update_fields=["status"])
            _record(token, QueueEvent.EventType.CANCELLED)
            messages.success(request, "Your token has been cancelled.")
    return redirect("track_token", public_id=public_id)


@login_required
def service_management(request):
    profile = _profile(request.user)
    is_platform_admin = _is_platform_admin(request.user)
    can_manage = is_platform_admin or profile.role == UserProfile.Role.ORG_ADMIN
    if not can_manage:
        messages.error(request, "Only hospital admins can manage hospital services.")
        return redirect("dashboard")
    branches = Branch.objects.all() if is_platform_admin else Branch.objects.filter(
        organization_id=profile.organization_id
    )
    if request.method == "POST":
        if request.POST.get("action") == "add_counter":
            service = get_object_or_404(
                Service, pk=request.POST.get("service"), branch__in=branches, is_active=True
            )
            counter_name = request.POST.get("counter_name", "").strip()
            if not counter_name:
                counter_name = f"Counter {service.counters.count() + 1}"
            if service.counters.filter(name__iexact=counter_name).exists():
                messages.error(request, "A counter with that name already exists for this service.")
            else:
                ServiceCounter.objects.create(service=service, name=counter_name)
                messages.success(request, f"{counter_name} added to {service.name}.")
                return redirect("services")
            return redirect("services")
        branch = get_object_or_404(branches, pk=request.POST.get("branch"), is_active=True)
        name = request.POST.get("name", "").strip()
        description = request.POST.get("description", "").strip()
        try:
            average = int(request.POST.get("average_service_minutes", "8"))
        except ValueError:
            average = 0
        if not name or not 1 <= average <= 240:
            messages.error(request, "Enter a service name and a duration between 1 and 240 minutes.")
        else:
            service = Service.objects.create(
                branch=branch, name=name, description=description,
                average_service_minutes=average,
            )
            ServiceCounter.objects.create(service=service, name="Counter 1")
            messages.success(request, f"{service.name} is ready with Counter 1.")
            return redirect("services")
    services = Service.objects.filter(branch__in=branches).select_related(
        "branch", "branch__organization"
    ).annotate(counter_count=Count("counters"))
    return render(request, "app/services.html", {
        "services": services, "branches": branches, "active_page": "services",
    })


@login_required
def branch_management(request):
    profile = _profile(request.user)
    is_platform_admin = _is_platform_admin(request.user)
    if not (is_platform_admin or profile.role == UserProfile.Role.ORG_ADMIN):
        messages.error(request, "Only hospital admins can manage campuses.")
        return redirect("dashboard")
    organizations = Organization.objects.all()
    if not is_platform_admin:
        organizations = organizations.filter(pk=profile.organization_id)
    if request.method == "POST":
        org = get_object_or_404(organizations, pk=request.POST.get("organization"))
        name = request.POST.get("name", "").strip()
        address = request.POST.get("address", "").strip()
        if not name:
            messages.error(request, "Campus name is required.")
        else:
            Branch.objects.create(organization=org, name=name, address=address)
            messages.success(request, "Hospital campus added.")
            return redirect("branches")
    branches = Branch.objects.filter(organization__in=organizations).select_related("organization").annotate(
        service_count=Count("services")
    )
    return render(request, "app/branches.html", {
        "branches": branches, "organizations": organizations, "active_page": "branches",
    })


@login_required
def organization_management(request):
    if not _is_platform_admin(request.user):
        messages.error(request, "Only platform admins can manage hospitals.")
        return redirect("dashboard")
    if request.method == "POST":
        name = request.POST.get("name", "").strip()
        email = request.POST.get("email", "").strip()
        phone = request.POST.get("phone", "").strip()
        slug = slugify(name)
        if not name or not slug:
            messages.error(request, "Enter a valid hospital name.")
        elif Organization.objects.filter(slug=slug).exists():
            messages.error(request, "A hospital with that name already exists.")
        else:
            Organization.objects.create(name=name, slug=slug, email=email, phone=phone)
            messages.success(request, f"{name} added. You can now add its campuses.")
            return redirect("organizations")
    organizations = Organization.objects.annotate(
        branch_count=Count("branches", distinct=True),
        member_count=Count("users", distinct=True),
    ).order_by("name")
    return render(request, "app/organizations.html", {
        "organizations": organizations, "active_page": "organizations",
    })


@login_required
def team_management(request):
    profile = _profile(request.user)
    is_platform_admin = _is_platform_admin(request.user)
    if not (is_platform_admin or profile.role == UserProfile.Role.ORG_ADMIN):
        messages.error(request, "Only hospital admins can manage team accounts.")
        return redirect("dashboard")
    organizations = Organization.objects.all()
    branches = Branch.objects.select_related("organization").filter(is_active=True)
    if not is_platform_admin:
        organizations = organizations.filter(pk=profile.organization_id)
        branches = branches.filter(organization_id=profile.organization_id)

    role_options = [
        (UserProfile.Role.STAFF, UserProfile.Role.STAFF.label),
        (UserProfile.Role.CUSTOMER, UserProfile.Role.CUSTOMER.label),
    ]
    if is_platform_admin:
        role_options.insert(
            0,
            (UserProfile.Role.ORG_ADMIN, UserProfile.Role.ORG_ADMIN.label),
        )

    form = TeamMemberCreationForm(request.POST or None)
    if request.method == "POST":
        selected_role = request.POST.get("role", "")
        organization = get_object_or_404(organizations, pk=request.POST.get("organization"))
        branch_id = request.POST.get("branch", "")
        branch = None
        if branch_id:
            branch = get_object_or_404(branches, pk=branch_id, organization=organization)
        allowed_roles = {UserProfile.Role.STAFF, UserProfile.Role.CUSTOMER}
        if is_platform_admin:
            allowed_roles.add(UserProfile.Role.ORG_ADMIN)
        role_allowed = selected_role in allowed_roles
        if not role_allowed:
            messages.error(request, "You cannot assign that role.")
        elif selected_role == UserProfile.Role.STAFF and branch is None:
            messages.error(request, "Staff accounts must be assigned to a hospital campus.")
        elif form.is_valid():
            member = form.save()
            UserProfile.objects.create(
                user=member,
                role=selected_role,
                organization=organization,
                branch=branch if selected_role == UserProfile.Role.STAFF else None,
            )
            messages.success(request, f"Account for {member.username} created.")
            return redirect("team")
    members = UserProfile.objects.select_related("user", "organization", "branch").filter(
        role__in=[
            UserProfile.Role.STAFF,
            UserProfile.Role.ORG_ADMIN,
            UserProfile.Role.CUSTOMER,
        ],
        organization__in=organizations,
    ).order_by("organization__name", "user__username")
    role_cards = [
        {
            "name": UserProfile.Role.SUPER_ADMIN.label,
            "description": "Configure organizations and oversee the whole platform.",
            "icon": "bi-globe2",
        },
        {
            "name": UserProfile.Role.ORG_ADMIN.label,
            "description": "Manage branches, services, counters and team members.",
            "icon": "bi-building-gear",
        },
        {
            "name": UserProfile.Role.STAFF.label,
            "description": "Call and serve tokens at an assigned branch.",
            "icon": "bi-person-workspace",
        },
        {
            "name": UserProfile.Role.CUSTOMER.label,
            "description": "Join a service queue and track a personal token.",
            "icon": "bi-person-check",
        },
    ]
    return render(request, "app/team.html", {
        "form": form,
        "members": members,
        "organizations": organizations,
        "branches": branches,
        "role_options": role_options,
        "role_cards": role_cards,
        "selected_role": request.POST.get("role", ""),
        "is_platform_admin": is_platform_admin,
        "active_page": "team",
    })


def live_display(request, branch_id):
    branch = get_object_or_404(Branch, pk=branch_id, is_active=True)
    return render(request, "app/display.html", {"branch": branch, "public_page": True})


@require_GET
def live_display_data(request, branch_id):
    branch = get_object_or_404(Branch, pk=branch_id, is_active=True)
    tokens = QueueToken.objects.filter(
        queue__service__branch=branch, queue__date=timezone.localdate()
    ).select_related("queue__service", "counter")
    active = tokens.filter(status__in=[QueueToken.Status.CALLED, QueueToken.Status.SERVING]).order_by("called_at")
    waiting = tokens.filter(status=QueueToken.Status.WAITING).order_by("joined_at")[:6]
    return JsonResponse({
        "branch": branch.name,
        "active": [{
            "number": token.token_number,
            "service": token.queue.service.name,
            "counter": token.counter.name if token.counter else "Please wait",
        } for token in active[:4]],
        "next": [{
            "number": token.token_number, "service": token.queue.service.name,
        } for token in waiting],
    })
