"""Is it safe to switch RBAC_MODE to "enforce"?  Shows what each role may open and, from the activity log,
who has actually been (or would have been) blocked recently."""
from collections import Counter
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone

from accounts.models import AuditLog
from accounts.rbac import ALL_ROLES, DENIAL_ACTIONS, POLICY


class Command(BaseCommand):
    help = "Report who would be blocked if RBAC_MODE=enforce (uses the activity log)."

    def add_arguments(self, parser):
        parser.add_argument("--days", type=int, default=30)

    def handle(self, *args, **options):
        days = options["days"]
        self.stdout.write(self.style.MIGRATE_HEADING("Pages each role can NOT open (when enforcing)"))
        for role in sorted(ALL_ROLES):
            denied = sorted(name for name, roles in POLICY.items() if role not in roles)
            self.stdout.write(f"\n{role}: {len(denied)} gated pages blocked")
            if denied:
                self.stdout.write("  " + ", ".join(denied))
        since = timezone.now() - timedelta(days=days)
        rows = AuditLog.objects.filter(action__in=DENIAL_ACTIONS, created_at__gte=since)
        self.stdout.write(self.style.MIGRATE_HEADING(f"\nAccess denials recorded in the last {days} days"))
        if not rows.exists():
            self.stdout.write("  None recorded. If the app has been in normal use with RBAC_MODE=audit, nobody "
                              "legitimate relies on a blocked page and enforcing is low risk.")
            return
        counts = Counter(rows.values_list("description", flat=True))
        for description, n in counts.most_common(50):
            self.stdout.write(f"  {n:>4} x {description}")
        self.stdout.write("\nReview each line: if the person genuinely needs that page, give them the right role "
                          "(or change the policy) BEFORE enforcing.")
