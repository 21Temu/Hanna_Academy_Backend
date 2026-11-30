from django.contrib import admin
from django.contrib.auth.admin import UserAdmin
from .models import (
    PaymentBankAccount,
    SystemAuditLog,
    SystemSettings,
    User,
)

@admin.register(User)
class CustomUserAdmin(UserAdmin):
    # Add the custom 'role' and 'display_name' fields to the admin panel
    fieldsets = UserAdmin.fieldsets + (
        ('Custom Profile', {'fields': ('role', 'display_name')}),
    )
    list_display = ('username', 'email', 'role', 'is_staff')


@admin.register(SystemSettings)
class SystemSettingsAdmin(admin.ModelAdmin):
    list_display = (
        'students_login_locked',
        'activation_fee',
        'idle_timeout_minutes',
        'updated_at',
        'updated_by',
    )
    readonly_fields = ('updated_at', 'updated_by')

    def has_add_permission(self, request):
        return not SystemSettings.objects.exists()

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(PaymentBankAccount)
class PaymentBankAccountAdmin(admin.ModelAdmin):
    list_display = ('bank_name', 'account_holder', 'is_active', 'created_by')
    list_filter = ('is_active', 'bank_name')
    search_fields = ('bank_name', 'account_holder', 'account_number')


@admin.register(SystemAuditLog)
class SystemAuditLogAdmin(admin.ModelAdmin):
    list_display = ('created_at', 'actor_username', 'actor_role', 'action')
    list_filter = ('action', 'actor_role', 'created_at')
    search_fields = ('actor_username', 'action')
    readonly_fields = (
        'actor',
        'actor_username',
        'actor_role',
        'action',
        'details',
        'created_at',
    )

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False