from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.auth.admin import UserAdmin

from .models import (
    Appointment, Branch, Notification, Organization, Queue, QueueEvent, QueueToken,
    Service, ServiceCounter, UserProfile,
)


class UserProfileInline(admin.StackedInline):
    model = UserProfile
    can_delete = False
    extra = 0


class QueueFlowUserAdmin(UserAdmin):
    inlines = [UserProfileInline]
    list_display = ("username", "email", "is_staff", "is_superuser")

    def has_module_permission(self, request):
        return request.user.is_superuser

    def has_view_permission(self, request, obj=None):
        return request.user.is_superuser

    def has_add_permission(self, request):
        return request.user.is_superuser

    def has_change_permission(self, request, obj=None):
        return request.user.is_superuser

    def has_delete_permission(self, request, obj=None):
        return request.user.is_superuser


class PlatformOnlyAdmin(admin.ModelAdmin):
    def has_module_permission(self, request):
        return request.user.is_superuser

    def has_view_permission(self, request, obj=None):
        return request.user.is_superuser

    def has_add_permission(self, request):
        return request.user.is_superuser

    def has_change_permission(self, request, obj=None):
        return request.user.is_superuser

    def has_delete_permission(self, request, obj=None):
        return request.user.is_superuser


admin.site.unregister(get_user_model())
admin.site.register(get_user_model(), QueueFlowUserAdmin)


@admin.register(QueueToken)
class QueueTokenAdmin(PlatformOnlyAdmin):
    list_display = ("token_number", "queue", "guest_name", "status", "joined_at")
    list_filter = ("status", "queue__service__branch")
    search_fields = ("token_number", "guest_name", "guest_phone")


@admin.register(Appointment)
class AppointmentAdmin(PlatformOnlyAdmin):
    list_display = ("patient_name", "service", "starts_at", "status")
    list_filter = ("status", "service__branch")
    search_fields = ("patient_name", "patient_phone")

for model in [
    Organization, Branch, UserProfile, Service, ServiceCounter, Queue,
    QueueEvent, Notification,
]:
    admin.site.register(model, PlatformOnlyAdmin)
