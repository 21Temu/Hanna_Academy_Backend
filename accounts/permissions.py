from rest_framework.permissions import BasePermission
from django.utils import timezone

class IsTeacher(BasePermission):
    def has_permission(self, request, view):
        return request.user.is_authenticated and request.user.role == 'teacher'

class IsStudent(BasePermission):
    def has_permission(self, request, view):
        return request.user.is_authenticated and request.user.role == 'student'


class IsPaymentActivated(BasePermission):
    message = 'Submit your account activation payment and wait for teacher approval.'

    def has_permission(self, request, view):
        user = request.user
        if not user.is_authenticated:
            return False
        if user.role != 'student':
            return True
        return bool(user.payment_valid_until and user.payment_valid_until > timezone.now())