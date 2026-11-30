from .models import SystemAuditLog


def record_system_log(actor, action, details=None):
    SystemAuditLog.objects.create(
        actor=actor,
        actor_username=actor.username if actor else '',
        actor_role=actor.role if actor else '',
        action=action,
        details=details or {},
    )
