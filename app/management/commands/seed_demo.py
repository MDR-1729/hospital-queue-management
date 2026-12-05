from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from app.models import (
    Branch,
    Organization,
    Service,
    ServiceCounter,
    UserProfile,
)


User = get_user_model()


class Command(BaseCommand):
    help = "Create empty QueueFlow demo data for Riverside Community Hospital."

    def add_arguments(self, parser):
        parser.add_argument(
            "--password",
            required=True,
            help="Password for the demo-admin account.",
        )

    def handle(self, *args, **options):
        password = options["password"]
        if len(password) < 8:
            raise CommandError("The demo password must be at least 8 characters.")

        hospital, _ = Organization.objects.get_or_create(
            slug="riverside-community-hospital",
            defaults={"name": "Riverside Community Hospital"},
        )
        hospital_branch = self._get_branch(
            hospital,
            "Riverside Campus",
            address="25 River Road",
        )

        self._get_services(
            hospital_branch,
            [
                ("Reception", 5),
                ("Outpatient consultation", 15),
                ("Diagnostics", 10),
                ("Pharmacy", 8),
                ("Billing", 8),
            ],
            previous_names={
                "Outpatient services": "Outpatient consultation",
                "Billing services": "Billing",
            },
        )

        self._get_demo_admin(password)

        self.stdout.write(self.style.SUCCESS(
            "Riverside Community Hospital is ready with empty queues and appointment slots. "
            "Sign in as demo-admin with the password supplied to this command."
        ))

    @staticmethod
    def _get_branch(organization, name, address="", previous_name=None):
        branch = Branch.objects.filter(
            organization=organization,
            name=name,
        ).first()
        if branch:
            return branch

        if previous_name:
            branch = Branch.objects.filter(
                organization=organization,
                name=previous_name,
            ).first()
            if branch:
                branch.name = name
                branch.address = address
                branch.save(update_fields=["name", "address"])
                return branch

        return Branch.objects.create(
            organization=organization,
            name=name,
            address=address,
        )

    @staticmethod
    def _get_services(branch, service_specs, previous_names=None):
        previous_names = previous_names or {}

        for name, duration in service_specs:
            service = Service.objects.filter(branch=branch, name=name).first()
            if service is None:
                old_name = next(
                    (
                        old_name
                        for old_name, new_name in previous_names.items()
                        if new_name == name
                    ),
                    None,
                )
                if old_name:
                    service = Service.objects.filter(
                        branch=branch,
                        name=old_name,
                    ).first()
                    if service:
                        service.name = name
                        service.save(update_fields=["name"])

            if service is None:
                service = Service.objects.create(
                    branch=branch,
                    name=name,
                    average_service_minutes=duration,
                )

            ServiceCounter.objects.get_or_create(
                service=service,
                name="Counter 1",
            )

    @staticmethod
    def _get_demo_admin(password):
        user, created = User.objects.get_or_create(
            username="demo-admin",
            defaults={
                "first_name": "QueueFlow",
                "last_name": "Admin",
                "email": "admin@example.test",
            },
        )
        if created:
            user.set_password(password)
            user.save(update_fields=["password"])

        UserProfile.objects.update_or_create(
            user=user,
            defaults={
                "role": UserProfile.Role.SUPER_ADMIN,
                "organization": None,
                "branch": None,
            },
        )
        return user

