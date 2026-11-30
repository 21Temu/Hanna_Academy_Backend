from pathlib import Path

from rest_framework import serializers
from .models import (
    PaymentBankAccount,
    PaymentSubmission,
    SystemAuditLog,
    SystemSettings,
    User,
)

class UserSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = (
            'id',
            'username',
            'email',
            'role',
            'display_name',
            'is_blocked',
            'date_joined',
        )
        read_only_fields = fields

class RegisterSerializer(serializers.ModelSerializer):
    password = serializers.CharField(write_only=True)

    class Meta:
        model = User
        fields = ('username', 'password', 'email', 'role', 'display_name')

    def create(self, validated_data):
        user = User.objects.create_user(
            username=validated_data['username'],
            email=validated_data.get('email', ''),
            password=validated_data['password'],
            role=validated_data.get('role', 'student'),
            display_name=validated_data.get('display_name', validated_data['username'])
        )
        return user

class ProfileUpdateSerializer(serializers.ModelSerializer):
    current_password = serializers.CharField(write_only=True, required=False, allow_blank=True)
    new_password = serializers.CharField(write_only=True, required=False, allow_blank=True)

    class Meta:
        model = User
        fields = ('id', 'username', 'email', 'role', 'display_name', 'is_blocked', 'current_password', 'new_password')
        read_only_fields = ('id', 'role', 'is_blocked')

    def update(self, instance, validated_data):
        current_password = validated_data.pop('current_password', None)
        new_password = validated_data.pop('new_password', None)

        # If the user is trying to change their password
        if new_password:
            if not current_password:
                raise serializers.ValidationError({"current_password": "You must provide your current password to change it."})
            
            # Verify the current password is correct
            if not instance.check_password(current_password):
                raise serializers.ValidationError({"current_password": "Incorrect current password."})
            
            # Set the new password securely
            instance.set_password(new_password)

        # Update other fields (display_name, username, email)
        for attr, value in validated_data.items():
            setattr(instance, attr, value)
        
        instance.save()
        return instance


class TeacherManagedUserSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = ('id', 'username', 'email', 'role', 'display_name', 'is_blocked')
        read_only_fields = ('id', 'role', 'is_blocked')


class SystemSettingsSerializer(serializers.ModelSerializer):
    class Meta:
        model = SystemSettings
        fields = (
            'students_login_locked',
            'maintenance_message',
            'idle_timeout_minutes',
            'updated_at',
        )
        read_only_fields = ('updated_at',)

    def validate_idle_timeout_minutes(self, value):
        if not 1 <= value <= 1440:
            raise serializers.ValidationError(
                'Idle timeout must be between 1 and 1440 minutes.'
            )
        return value


class SystemAuditLogSerializer(serializers.ModelSerializer):
    class Meta:
        model = SystemAuditLog
        fields = (
            'id',
            'actor_username',
            'actor_role',
            'action',
            'details',
            'created_at',
        )
        read_only_fields = fields


class GroqAssistantMessageSerializer(serializers.Serializer):
    role = serializers.ChoiceField(choices=('user', 'assistant'))
    content = serializers.CharField(
        allow_blank=False,
        trim_whitespace=True,
        max_length=4000,
    )


class GroqAssistantRequestSerializer(serializers.Serializer):
    tool = serializers.ChoiceField(
        choices=('chat', 'lesson_plan', 'exam_draft'),
        default='chat',
    )
    messages = GroqAssistantMessageSerializer(
        many=True,
        allow_empty=False,
        max_length=12,
    )

    def validate_messages(self, messages):
        if messages[-1]['role'] != 'user':
            raise serializers.ValidationError('The last message must be from the user.')
        if sum(len(message['content']) for message in messages) > 16000:
            raise serializers.ValidationError('The conversation is too long.')
        return messages


class PaymentSettingsSerializer(serializers.ModelSerializer):
    class Meta:
        model = SystemSettings
        fields = (
            'activation_fee',
            'activation_currency',
            'activation_period_count',
            'activation_period_unit',
        )
        read_only_fields = ('activation_currency',)

    def validate_activation_fee(self, value):
        if value <= 0:
            raise serializers.ValidationError('The activation fee must be greater than zero.')
        return value

    def validate(self, attrs):
        count = attrs.get(
            'activation_period_count',
            self.instance.activation_period_count if self.instance else 1,
        )
        unit = attrs.get(
            'activation_period_unit',
            self.instance.activation_period_unit if self.instance else 'MONTHS',
        )
        maximum = 3650 if unit == 'DAYS' else 120
        if not 1 <= count <= maximum:
            raise serializers.ValidationError({
                'activation_period_count': (
                    f'The period must be between 1 and {maximum} '
                    f'{"days" if unit == "DAYS" else "months"}.'
                )
            })
        return attrs


class PaymentBankAccountSerializer(serializers.ModelSerializer):
    class Meta:
        model = PaymentBankAccount
        fields = (
            'id',
            'bank_name',
            'account_holder',
            'account_number',
            'branch_name',
            'instructions',
            'is_active',
            'created_at',
        )
        read_only_fields = ('id', 'created_at')


class PaymentSubmissionCreateSerializer(serializers.ModelSerializer):
    bank_account = serializers.PrimaryKeyRelatedField(
        queryset=PaymentBankAccount.objects.filter(is_active=True)
    )

    class Meta:
        model = PaymentSubmission
        fields = ('bank_account', 'transaction_reference', 'receipt')

    def validate_transaction_reference(self, value):
        value = value.strip()
        if not value:
            raise serializers.ValidationError('Enter the bank transaction reference.')
        return value

    def validate_receipt(self, value):
        if value.size > 5 * 1024 * 1024:
            raise serializers.ValidationError('Receipt files must be 5 MB or smaller.')
        if Path(value.name).suffix.lower() not in {'.pdf', '.jpg', '.jpeg', '.png', '.webp'}:
            raise serializers.ValidationError('Upload a PDF, JPG, PNG, or WebP receipt.')
        if value.content_type not in {
            'application/pdf',
            'image/jpeg',
            'image/png',
            'image/webp',
        }:
            raise serializers.ValidationError('Upload a PDF, JPG, PNG, or WebP receipt.')
        return value


class PaymentSubmissionSerializer(serializers.ModelSerializer):
    student_name = serializers.SerializerMethodField()
    receipt_endpoint = serializers.SerializerMethodField()

    class Meta:
        model = PaymentSubmission
        fields = (
            'id',
            'student_name',
            'amount',
            'currency',
            'period_count',
            'period_unit',
            'bank_name_snapshot',
            'account_number_snapshot',
            'transaction_reference',
            'status',
            'rejection_reason',
            'submitted_at',
            'reviewed_at',
            'valid_from',
            'valid_until',
            'receipt_endpoint',
        )
        read_only_fields = fields

    def get_student_name(self, obj):
        return obj.student.display_name or obj.student.username

    def get_receipt_endpoint(self, obj):
        return f'/auth/payment/submissions/{obj.id}/receipt/'