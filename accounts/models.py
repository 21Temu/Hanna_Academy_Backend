from django.conf import settings
from django.contrib.auth.models import AbstractUser
from django.core.files.storage import FileSystemStorage
from django.db import models
from django.db.models import Q
from django.utils.deconstruct import deconstructible
from decimal import Decimal


@deconstructible
class PrivateReceiptStorage(FileSystemStorage):
    def __init__(self):
        super().__init__(location=settings.PRIVATE_MEDIA_ROOT)


private_receipt_storage = PrivateReceiptStorage()

class User(AbstractUser):
    ROLE_CHOICES = (
        ('student', 'Student'),
        ('teacher', 'Teacher'),
    )
    role = models.CharField(max_length=10, choices=ROLE_CHOICES, default='student')
    display_name = models.CharField(max_length=100, blank=True)
    is_blocked = models.BooleanField(default=False) # NEW
    payment_valid_until = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f"{self.username} ({self.role})"


class SystemSettings(models.Model):
    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    students_login_locked = models.BooleanField(default=False)
    maintenance_message = models.CharField(
        max_length=500,
        default='The system is under maintenance. Please try again later.',
    )
    idle_timeout_minutes = models.PositiveSmallIntegerField(default=30)
    activation_fee = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal('100.00'),
    )
    activation_currency = models.CharField(max_length=8, default='ETB')
    activation_period_count = models.PositiveSmallIntegerField(default=1)
    activation_period_unit = models.CharField(
        max_length=8,
        choices=(('DAYS', 'Days'), ('MONTHS', 'Calendar months')),
        default='MONTHS',
    )
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(
        'accounts.User',
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='system_settings_updates',
    )

    @classmethod
    def get_solo(cls):
        settings, _ = cls.objects.get_or_create(pk=1)
        return settings

    def __str__(self):
        return 'System settings'


class PaymentBankAccount(models.Model):
    bank_name = models.CharField(max_length=100)
    account_holder = models.CharField(max_length=150)
    account_number = models.CharField(max_length=100)
    branch_name = models.CharField(max_length=100, blank=True)
    instructions = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='payment_bank_accounts',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['bank_name', 'account_holder']

    def __str__(self):
        return f'{self.bank_name} - {self.account_holder}'


class PaymentSubmission(models.Model):
    class Status(models.TextChoices):
        PENDING = 'PENDING', 'Pending review'
        APPROVED = 'APPROVED', 'Approved'
        REJECTED = 'REJECTED', 'Rejected'

    class PeriodUnit(models.TextChoices):
        DAYS = 'DAYS', 'Days'
        MONTHS = 'MONTHS', 'Calendar months'

    student = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='payment_submissions',
    )
    bank_account = models.ForeignKey(
        PaymentBankAccount,
        on_delete=models.PROTECT,
        related_name='payment_submissions',
    )
    bank_name_snapshot = models.CharField(max_length=100)
    account_number_snapshot = models.CharField(max_length=100)
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    currency = models.CharField(max_length=8)
    period_count = models.PositiveSmallIntegerField(default=1)
    period_unit = models.CharField(
        max_length=8,
        choices=PeriodUnit.choices,
        default=PeriodUnit.MONTHS,
    )
    transaction_reference = models.CharField(max_length=100)
    receipt = models.FileField(
        storage=private_receipt_storage,
        upload_to='payment_receipts/%Y/%m/',
    )
    status = models.CharField(
        max_length=10,
        choices=Status.choices,
        default=Status.PENDING,
    )
    rejection_reason = models.TextField(blank=True)
    submitted_at = models.DateTimeField(auto_now_add=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)
    valid_from = models.DateTimeField(null=True, blank=True)
    valid_until = models.DateTimeField(null=True, blank=True)
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='reviewed_payment_submissions',
    )

    class Meta:
        ordering = ['-submitted_at']
        constraints = [
            models.UniqueConstraint(
                fields=['student'],
                condition=Q(status='PENDING'),
                name='one_pending_payment_per_student',
            ),
        ]

    def __str__(self):
        return f'{self.student.username} - {self.status}'


class UserSession(models.Model):
    session_id = models.CharField(max_length=32, primary_key=True)
    user = models.ForeignKey(
        'accounts.User',
        on_delete=models.CASCADE,
        related_name='active_sessions',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    last_activity = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.user.username} session"


class SystemAuditLog(models.Model):
    actor = models.ForeignKey(
        'accounts.User',
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='system_audit_events',
    )
    actor_username = models.CharField(max_length=150, blank=True)
    actor_role = models.CharField(max_length=10, blank=True)
    action = models.CharField(max_length=80)
    details = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.action} at {self.created_at}"