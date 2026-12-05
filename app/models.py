import uuid

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone


class Organization(models.Model):
    name = models.CharField(max_length=160)
    slug = models.SlugField(unique=True)
    email = models.EmailField(blank=True)
    phone = models.CharField(max_length=32, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.name


class Branch(models.Model):
    organization = models.ForeignKey(
        Organization, on_delete=models.CASCADE, related_name="branches"
    )
    name = models.CharField(max_length=120)
    address = models.CharField(max_length=255, blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return f"{self.name} · {self.organization.name}"


class UserProfile(models.Model):
    class Role(models.TextChoices):
        SUPER_ADMIN = "SUPER_ADMIN", "Super admin"
        ORG_ADMIN = "ORG_ADMIN", "Hospital admin"
        STAFF = "STAFF", "Staff"
        CUSTOMER = "CUSTOMER", "Patient"

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="queueflow_profile"
    )
    role = models.CharField(max_length=20, choices=Role.choices, default=Role.CUSTOMER)
    organization = models.ForeignKey(
        Organization, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="users",
    )
    branch = models.ForeignKey(
        Branch, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="users",
    )

    def __str__(self):
        return f"{self.user.get_full_name() or self.user.username} · {self.get_role_display()}"


class Service(models.Model):
    branch = models.ForeignKey(Branch, on_delete=models.CASCADE, related_name="services")
    name = models.CharField(max_length=120)
    description = models.CharField(max_length=255, blank=True)
    average_service_minutes = models.PositiveSmallIntegerField(default=8)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return f"{self.name} · {self.branch.name}"


class Appointment(models.Model):
    class Status(models.TextChoices):
        BOOKED = "BOOKED", "Booked"
        MISSED = "MISSED", "Missed"
        COMPLETED = "COMPLETED", "Completed"
        CANCELLED = "CANCELLED", "Cancelled"

    service = models.ForeignKey(
        Service, on_delete=models.CASCADE, related_name="appointments"
    )
    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    patient_name = models.CharField(max_length=120)
    patient_phone = models.CharField(max_length=32)
    starts_at = models.DateTimeField()
    status = models.CharField(
        max_length=12, choices=Status.choices, default=Status.BOOKED
    )
    rescheduled_from = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["starts_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["service", "starts_at"],
                condition=Q(status="BOOKED"),
                name="unique_appt_service_slot",
            )
        ]

    def __str__(self):
        return f"{self.patient_name} · {self.service.name} · {self.starts_at}"


class ServiceCounter(models.Model):
    service = models.ForeignKey(Service, on_delete=models.CASCADE, related_name="counters")
    name = models.CharField(max_length=80)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return f"{self.name} · {self.service.name}"


class Queue(models.Model):
    service = models.ForeignKey(Service, on_delete=models.CASCADE, related_name="queues")
    date = models.DateField(default=timezone.localdate)
    is_open = models.BooleanField(default=True)

    class Meta:
        ordering = ["-date"]
        constraints = [
            models.UniqueConstraint(fields=["service", "date"], name="unique_service_queue_day")
        ]

    def __str__(self):
        return f"{self.service.name} · {self.date}"


class QueueToken(models.Model):
    class Status(models.TextChoices):
        WAITING = "WAITING", "Waiting"
        CALLED = "CALLED", "Called"
        SERVING = "SERVING", "Serving"
        COMPLETED = "COMPLETED", "Completed"
        CANCELLED = "CANCELLED", "Cancelled"
        SKIPPED = "SKIPPED", "Skipped"
        NO_SHOW = "NO_SHOW", "No show"

    queue = models.ForeignKey(Queue, on_delete=models.CASCADE, related_name="tokens")
    customer = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="queue_tokens",
    )
    counter = models.ForeignKey(
        ServiceCounter, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="tokens",
    )
    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    token_number = models.CharField(max_length=20)
    guest_name = models.CharField(max_length=120, blank=True)
    guest_phone = models.CharField(max_length=32, blank=True)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.WAITING)
    joined_at = models.DateTimeField(default=timezone.now)
    called_at = models.DateTimeField(null=True, blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    estimated_wait_minutes = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["joined_at"]
        constraints = [
            models.UniqueConstraint(fields=["queue", "token_number"], name="unique_token_per_queue")
        ]

    def __str__(self):
        return self.token_number

    @property
    def display_name(self):
        return self.customer.get_full_name() or self.customer.username if self.customer else self.guest_name


class QueueEvent(models.Model):
    class EventType(models.TextChoices):
        JOINED = "JOINED", "Joined"
        CALLED = "CALLED", "Called"
        SERVING = "SERVING", "Serving"
        COMPLETED = "COMPLETED", "Completed"
        CANCELLED = "CANCELLED", "Cancelled"
        SKIPPED = "SKIPPED", "Skipped"
        NO_SHOW = "NO_SHOW", "No show"

    token = models.ForeignKey(QueueToken, on_delete=models.CASCADE, related_name="events")
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="queue_events"
    )
    event_type = models.CharField(max_length=12, choices=EventType.choices)
    note = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at"]


class Notification(models.Model):
    class Channel(models.TextChoices):
        EMAIL = "EMAIL", "Email"
        SMS = "SMS", "SMS"

    token = models.ForeignKey(
        QueueToken, on_delete=models.CASCADE, related_name="notifications"
    )
    channel = models.CharField(max_length=8, choices=Channel.choices)
    message = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)
    delivered_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
