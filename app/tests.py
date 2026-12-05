from datetime import datetime, timedelta
from io import StringIO

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from .models import (
    Appointment, Branch,
    Organization,
    Queue,
    QueueEvent,
    QueueToken,
    Service,
    ServiceCounter,
    UserProfile,
)

User = get_user_model()


class QueueFlowTests(TestCase):
    def setUp(self):
        self.organization = Organization.objects.create(name="City Health", slug="city-health")
        self.branch = Branch.objects.create(organization=self.organization, name="Central")
        self.service = Service.objects.create(
            branch=self.branch, name="Outpatient consultation", average_service_minutes=10
        )
        self.counter = ServiceCounter.objects.create(service=self.service, name="Counter 1")
        self.queue = Queue.objects.create(service=self.service, date=timezone.localdate())
        self.staff = User.objects.create_user(username="staff", password="StrongPass123")
        UserProfile.objects.create(
            user=self.staff, role=UserProfile.Role.STAFF,
            organization=self.organization, branch=self.branch,
        )

    def test_patient_can_join_and_track_a_walk_in_token(self):
        response = self.client.post(reverse("join_token"), {
            "service": self.service.pk, "name": "Alex Customer", "phone": "555-0101",
        })

        token = QueueToken.objects.get()
        self.assertRedirects(response, reverse("track_token", args=[token.public_id]))
        self.assertEqual(token.token_number, "QF-1001")
        self.assertEqual(token.status, QueueToken.Status.WAITING)
        self.assertEqual(token.events.get().event_type, QueueEvent.EventType.JOINED)
        self.assertContains(self.client.get(reverse("track_token", args=[token.public_id])), "QF-1001")

    def test_tokens_are_unique_across_services_at_a_branch(self):
        another_service = Service.objects.create(branch=self.branch, name="Payments")

        self.client.post(reverse("join_token"), {
            "service": self.service.pk, "name": "First Customer", "phone": "555-0101",
        })
        self.client.post(reverse("join_token"), {
            "service": another_service.pk, "name": "Second Customer", "phone": "555-0102",
        })

        numbers = list(QueueToken.objects.order_by("joined_at").values_list("token_number", flat=True))
        self.assertEqual(numbers, ["QF-1001", "QF-1002"])

    def test_staff_calls_next_then_completes_token(self):
        token = QueueToken.objects.create(queue=self.queue, token_number="QF-1001", guest_name="Pat")
        self.client.force_login(self.staff)

        response = self.client.post(reverse("call_next", args=[self.queue.pk]))
        token.refresh_from_db()
        self.assertRedirects(response, reverse("live_queue"))
        self.assertEqual(token.status, QueueToken.Status.CALLED)
        self.assertEqual(token.counter, self.counter)

        self.client.post(reverse("token_action", args=[token.pk, "serve"]))
        self.client.post(reverse("token_action", args=[token.pk, "complete"]))
        token.refresh_from_db()
        self.assertEqual(token.status, QueueToken.Status.COMPLETED)
        self.assertEqual(
            list(token.events.values_list("event_type", flat=True)),
            [QueueEvent.EventType.CALLED, QueueEvent.EventType.SERVING, QueueEvent.EventType.COMPLETED],
        )

    def test_staff_dashboard_renders(self):
        self.client.force_login(self.staff)
        response = self.client.get(reverse("dashboard"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Queue activity")

    def test_dashboard_chart_data_matches_tokens(self):
        QueueToken.objects.create(
            queue=self.queue,
            token_number="QF-1001",
            guest_name="",
        )
        self.client.force_login(self.staff)

        response = self.client.get(reverse("dashboard"))

        self.assertEqual(response.context["chart_total"], 1)
        self.assertEqual(
            response.context["chart_services"],
            [{"name": "Outpatient consultation", "value": 1, "color": "#3478ed"}],
        )
        self.assertContains(response, "data-chart-group=\"activity\"")
        first_hour = response.context["hour_counts"][0]
        expected_height = max(
            3,
            round(first_hour["count"] / response.context["max_hour"] * 100),
        )
        self.assertContains(response, f'data-bar-height="{expected_height}"')
        self.assertNotContains(response, 'style="height:')

    def test_dashboard_starts_with_zero_queue_metrics(self):
        self.client.force_login(self.staff)

        response = self.client.get(reverse("dashboard"))

        self.assertEqual(response.context["total_today"], 0)
        self.assertEqual(response.context["served_today"], 0)
        self.assertEqual(response.context["average_wait"], 0)
        self.assertEqual(response.context["counter_count"], 0)
        self.assertEqual(response.context["waiting_count"], 0)
        self.assertEqual(response.context["called_count"], 0)
        self.assertEqual(response.context["serving_count"], 0)
        self.assertContains(response, "Welcome back")
        for status in ("WAITING", "CALLED", "SERVING"):
            self.assertContains(response, f"status={status}")

    def test_patient_portal_offers_appointments_and_walk_in_tokens(self):
        response = self.client.get(reverse("join_queue"))

        self.assertContains(response, "Book an appointment")
        self.assertContains(response, "Join the live queue")
        self.assertContains(response, reverse("join_token"))
        self.assertContains(response, reverse("book_appointment"))

    def test_staff_can_open_patient_portal_and_display_pages(self):
        self.client.force_login(self.staff)

        join_response = self.client.get(reverse("join_queue"))
        token_response = self.client.get(reverse("join_token"))
        display_response = self.client.get(reverse("live_display", args=[self.branch.pk]))

        self.assertContains(join_response, "Book an appointment")
        self.assertContains(token_response, "Get a queue token")
        self.assertContains(display_response, "Now serving")

    def test_patient_can_book_an_available_hospital_appointment(self):
        appointment_date = self._next_weekday()
        booking_url = (
            f"{reverse('book_appointment')}?service={self.service.pk}"
            f"&date={appointment_date.isoformat()}"
        )
        available_response = self.client.get(booking_url)
        slots = available_response.context["slots"]
        slot = slots[0]
        slot_times = [
            timezone.localtime(datetime.fromisoformat(item["value"]))
            for item in slots[:2]
        ]
        self.assertEqual((slot_times[1] - slot_times[0]).total_seconds(), 30 * 60)
        self.assertEqual(slot_times[0].hour, 9)
        self.assertEqual(slot_times[0].weekday(), appointment_date.weekday())

        response = self.client.post(reverse("book_appointment"), {
            "service": self.service.pk,
            "date": appointment_date.isoformat(),
            "slot": slot["value"],
            "patient_name": "Alex Patient",
            "patient_phone": "555-0110",
        })

        appointment = Appointment.objects.get()
        self.assertRedirects(
            response,
            reverse("manage_appointment", args=[appointment.public_id]),
        )
        self.assertEqual(timezone.localtime(appointment.starts_at).isoformat(), slot["value"])
        self.assertEqual(appointment.status, Appointment.Status.BOOKED)
        reschedule_response = self.client.get(
            f"{reverse('manage_appointment', args=[appointment.public_id])}"
            f"?date={appointment_date.isoformat()}"
        )
        self.assertNotIn(
            slot["value"],
            [available["value"] for available in reschedule_response.context["slots"]],
        )

    def test_appointments_are_not_offered_on_weekends(self):
        days_until_saturday = (5 - timezone.localdate().weekday()) % 7
        saturday = timezone.localdate() + timedelta(days=days_until_saturday)
        response = self.client.get(
            f"{reverse('book_appointment')}?service={self.service.pk}"
            f"&date={saturday.isoformat()}"
        )

        self.assertEqual(response.context["slots"], [])

    def test_a_booked_slot_cannot_be_taken_twice(self):
        appointment_date = self._next_weekday()
        booking_url = (
            f"{reverse('book_appointment')}?service={self.service.pk}"
            f"&date={appointment_date.isoformat()}"
        )
        slot = self.client.get(booking_url).context["slots"][0]
        Appointment.objects.create(
            service=self.service,
            patient_name="Existing Patient",
            patient_phone="555-0111",
            starts_at=datetime.fromisoformat(slot["value"]),
        )

        response = self.client.post(reverse("book_appointment"), {
            "service": self.service.pk,
            "date": appointment_date.isoformat(),
            "slot": slot["value"],
            "patient_name": "Another Patient",
            "patient_phone": "555-0112",
        })

        self.assertEqual(Appointment.objects.count(), 1)
        self.assertContains(response, "That appointment time is unavailable")

    def test_patient_can_reschedule_a_missed_appointment(self):
        missed_time = timezone.now() - timedelta(days=1)
        appointment = Appointment.objects.create(
            service=self.service,
            patient_name="Missed Patient",
            patient_phone="555-0113",
            starts_at=missed_time,
        )
        appointment_date = self._next_weekday()
        appointment_url = reverse("manage_appointment", args=[appointment.public_id])

        self.client.get(appointment_url)
        appointment.refresh_from_db()
        self.assertEqual(appointment.status, Appointment.Status.MISSED)

        available_response = self.client.get(
            f"{appointment_url}?date={appointment_date.isoformat()}"
        )
        slot = available_response.context["slots"][0]
        response = self.client.post(appointment_url, {
            "action": "reschedule",
            "date": appointment_date.isoformat(),
            "slot": slot["value"],
        })

        appointment.refresh_from_db()
        self.assertRedirects(response, appointment_url)
        self.assertEqual(appointment.status, Appointment.Status.BOOKED)
        self.assertEqual(appointment.rescheduled_from, missed_time)
        self.assertEqual(timezone.localtime(appointment.starts_at).isoformat(), slot["value"])

    def test_no_show_token_offers_same_service_appointment(self):
        token = QueueToken.objects.create(
            queue=self.queue,
            token_number="QF-1001",
            status=QueueToken.Status.NO_SHOW,
        )

        response = self.client.get(reverse("track_token", args=[token.public_id]))

        self.assertContains(response, "Your queue turn was missed")
        self.assertContains(
            response,
            f"{reverse('book_appointment')}?service={self.service.pk}",
        )

    def test_staff_appointment_list_is_limited_to_assigned_branch(self):
        appointment = Appointment.objects.create(
            service=self.service,
            patient_name="Today Patient",
            patient_phone="555-0114",
            starts_at=timezone.now() + timedelta(minutes=15),
        )
        other_branch = Branch.objects.create(
            organization=Organization.objects.create(name="Other Hospital", slug="other-hospital"),
            name="Other",
        )
        other_service = Service.objects.create(branch=other_branch, name="Other department")
        Appointment.objects.create(
            service=other_service,
            patient_name="Private Patient",
            patient_phone="555-0115",
            starts_at=timezone.now() + timedelta(minutes=20),
        )
        self.client.force_login(self.staff)

        response = self.client.get(reverse("staff_appointments"))

        self.assertContains(response, "Today Patient")
        self.assertNotContains(response, "Private Patient")
        self.assertEqual(list(response.context["appointments"]), [appointment])

    def test_staff_cannot_mark_an_appointment_missed_before_its_slot_ends(self):
        appointment = Appointment.objects.create(
            service=self.service,
            patient_name="Late Patient",
            patient_phone="555-0116",
            starts_at=timezone.now() - timedelta(minutes=5),
        )
        self.client.force_login(self.staff)

        self.client.post(reverse("staff_appointments"), {
            "appointment": appointment.pk,
            "action": "no-show",
        })

        appointment.refresh_from_db()
        self.assertEqual(appointment.status, Appointment.Status.BOOKED)

    @staticmethod
    def _next_weekday():
        appointment_date = timezone.localdate() + timedelta(days=1)
        while appointment_date.weekday() >= 5:
            appointment_date += timedelta(days=1)
        return appointment_date

    def test_organization_admin_can_create_branch_scoped_staff(self):
        admin = User.objects.create_user(username="org-admin", password="StrongPass123")
        UserProfile.objects.create(
            user=admin, role=UserProfile.Role.ORG_ADMIN, organization=self.organization,
        )
        self.client.force_login(admin)

        response = self.client.post(reverse("team"), {
            "username": "new-staff",
            "first_name": "New",
            "last_name": "Staff",
            "email": "new-staff@example.test",
            "password1": "Queue-Tower-75!Mix",
            "password2": "Queue-Tower-75!Mix",
            "organization": self.organization.pk,
            "branch": self.branch.pk,
            "role": UserProfile.Role.STAFF,
        })

        member = User.objects.get(username="new-staff")
        member_profile = member.queueflow_profile
        self.assertRedirects(response, reverse("team"))
        self.assertEqual(member_profile.role, UserProfile.Role.STAFF)
        self.assertEqual(member_profile.branch, self.branch)

    def test_team_page_lists_four_access_roles(self):
        admin = User.objects.create_user(username="team-admin", password="StrongPass123")
        UserProfile.objects.create(
            user=admin,
            role=UserProfile.Role.ORG_ADMIN,
            organization=self.organization,
        )
        self.client.force_login(admin)

        response = self.client.get(reverse("team"))

        self.assertEqual(len(response.context["role_cards"]), 4)
        self.assertEqual(
            {role for role, _ in response.context["role_options"]},
            {UserProfile.Role.STAFF, UserProfile.Role.CUSTOMER},
        )

    def test_organization_admin_can_add_a_service_counter(self):
        admin = User.objects.create_user(username="service-admin", password="StrongPass123")
        UserProfile.objects.create(
            user=admin, role=UserProfile.Role.ORG_ADMIN, organization=self.organization,
        )
        self.client.force_login(admin)

        response = self.client.post(reverse("services"), {
            "action": "add_counter",
            "service": self.service.pk,
            "counter_name": "Counter 2",
        })

        self.assertRedirects(response, reverse("services"))
        self.assertTrue(self.service.counters.filter(name="Counter 2").exists())

    def test_staff_cannot_manage_team_accounts(self):
        self.client.force_login(self.staff)
        response = self.client.get(reverse("team"))

        self.assertRedirects(response, reverse("dashboard"))

    def test_platform_admin_can_create_an_organization(self):
        admin = User.objects.create_superuser(
            username="platform-admin", password="StrongPass123", email="admin@example.test",
        )
        self.client.force_login(admin)

        response = self.client.post(reverse("organizations"), {
            "name": "Northside Clinic", "email": "hello@example.test", "phone": "555-0100",
        })

        self.assertRedirects(response, reverse("organizations"))
        self.assertTrue(Organization.objects.filter(slug="northside-clinic").exists())

    def test_demo_seed_is_hospital_only_and_starts_empty(self):
        call_command(
            "seed_demo",
            password="Example-Strong-Password-27!",
            stdout=StringIO(),
        )

        hospital = Organization.objects.filter(slug="riverside-community-hospital")
        self.assertEqual(hospital.count(), 1)
        self.assertFalse(Organization.objects.filter(slug="northstar-bank").exists())
        self.assertFalse(
            QueueToken.objects.filter(
                queue__service__branch__organization__in=hospital,
            ).exists()
        )

    def test_staff_cannot_use_django_admin_to_change_organizations(self):
        self.staff.is_staff = True
        self.staff.save(update_fields=["is_staff"])
        self.client.force_login(self.staff)

        response = self.client.get("/admin/app/organization/")

        self.assertEqual(response.status_code, 403)

    def test_call_next_does_not_reuse_a_busy_counter(self):
        QueueToken.objects.create(
            queue=self.queue, token_number="QF-1001",
            status=QueueToken.Status.SERVING, counter=self.counter,
        )
        waiting = QueueToken.objects.create(queue=self.queue, token_number="QF-1002")
        self.client.force_login(self.staff)

        self.client.post(reverse("call_next", args=[self.queue.pk]))
        waiting.refresh_from_db()
        self.assertEqual(waiting.status, QueueToken.Status.WAITING)

    def test_customer_role_cannot_manage_staff_queue(self):
        customer = User.objects.create_user(username="customer", password="StrongPass123")
        UserProfile.objects.create(
            user=customer, role=UserProfile.Role.CUSTOMER, organization=self.organization,
        )
        token = QueueToken.objects.create(queue=self.queue, token_number="QF-1001")
        self.client.force_login(customer)
        response = self.client.post(reverse("token_action", args=[token.pk, "call"]))
        appointment_response = self.client.get(reverse("staff_appointments"))
        token.refresh_from_db()
        self.assertRedirects(response, reverse("join_queue"))
        self.assertRedirects(appointment_response, reverse("join_queue"))
        self.assertEqual(token.status, QueueToken.Status.WAITING)

    def test_staff_cannot_manage_another_organization(self):
        other_org = Organization.objects.create(name="Other Org", slug="other-org")
        other_branch = Branch.objects.create(organization=other_org, name="Other")
        other_service = Service.objects.create(branch=other_branch, name="Other service")
        other_queue = Queue.objects.create(service=other_service, date=timezone.localdate())
        token = QueueToken.objects.create(queue=other_queue, token_number="QF-1001")
        self.client.force_login(self.staff)

        response = self.client.post(reverse("call_next", args=[other_queue.pk]))
        token.refresh_from_db()
        self.assertEqual(response.status_code, 404)
        self.assertEqual(token.status, QueueToken.Status.WAITING)

    def test_dashboard_requires_staff_sign_in(self):
        response = self.client.get(reverse("dashboard"))
        self.assertRedirects(response, f"{reverse('login')}?next=/")