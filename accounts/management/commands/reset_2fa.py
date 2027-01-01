"""Remove a user's authenticator (lost phone and no recovery codes): ``manage.py reset_2fa <username>``."""
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from accounts.models import AuditLog, TwoFactor


class Command(BaseCommand):
    help = "Turn off two-factor sign-in for a user so they can sign in with their password and enrol again."

    def add_arguments(self, parser):
        parser.add_argument("username")

    def handle(self, *args, **opts):
        User = get_user_model()
        try:
            user = User.objects.get(**{User.USERNAME_FIELD: opts["username"]})
        except User.DoesNotExist:
            raise CommandError("No such user.")
        deleted, _ = TwoFactor.objects.filter(user=user).delete()
        AuditLog.objects.create(user=user, action="2FA Reset", description=f"Two-factor sign-in removed for {user.get_username()} from the command line")
        self.stdout.write(self.style.SUCCESS("Two-factor sign-in removed." if deleted else "That user had no two-factor sign-in."))
