from datetime import timedelta

from django.utils import timezone
from rest_framework.exceptions import AuthenticationFailed
from rest_framework_simplejwt.authentication import JWTAuthentication
from rest_framework_simplejwt.serializers import TokenRefreshSerializer
from rest_framework_simplejwt.tokens import RefreshToken

from .audit import record_system_log
from .models import SystemSettings, UserSession


def _session_for_token(token):
    session_id = token['sid'] if 'sid' in token else None
    user_id = token['user_id'] if 'user_id' in token else None
    if not session_id or not user_id:
        raise AuthenticationFailed('Session expired. Please log in again.')
    try:
        return UserSession.objects.get(session_id=session_id, user_id=user_id)
    except UserSession.DoesNotExist as exc:
        raise AuthenticationFailed('Session expired. Please log in again.') from exc


def _ensure_session_is_active(session):
    now = timezone.now()
    timeout = SystemSettings.get_solo().idle_timeout_minutes
    if session.last_activity <= now - timedelta(minutes=timeout):
        session.delete()
        record_system_log(session.user, 'session_expired')
        raise AuthenticationFailed(
            'Your session expired due to inactivity. Please log in again.'
        )
    return now


class IdleTimeoutJWTAuthentication(JWTAuthentication):
    def authenticate(self, request):
        authenticated = super().authenticate(request)
        if authenticated is None:
            return None

        user, token = authenticated
        session = _session_for_token(token)
        now = _ensure_session_is_active(session)
        session.last_activity = now
        session.save(update_fields=['last_activity'])
        return user, token


class IdleTimeoutTokenRefreshSerializer(TokenRefreshSerializer):
    def validate(self, attrs):
        token = RefreshToken(attrs['refresh'])
        session = _session_for_token(token)
        now = _ensure_session_is_active(session)

        data = super().validate(attrs)
        session.last_activity = now
        session.save(update_fields=['last_activity'])
        return data
