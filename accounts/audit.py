"""One small helper so every view records activity the same way (user, what, which record, IP)."""
from django.contrib.contenttypes.models import ContentType

from accounts.models import AuditLog
from accounts.utils import get_client_ip


def record(request, action, description, obj=None):
    """Add an entry to the activity log. Call it inside the same transaction as the change it describes."""
    return AuditLog.objects.create(
        user=request.user if getattr(request, "user", None) and request.user.is_authenticated else None,
        action=action[:100],
        description=description[:2000],
        content_type=ContentType.objects.get_for_model(obj) if obj is not None and obj.pk else None,
        object_id=obj.pk if obj is not None and obj.pk else None,
        ip_address=get_client_ip(request),
    )
