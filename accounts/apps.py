from django.apps import AppConfig


class AccountsConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'accounts'

    def ready(self):
        from accounts import backup_scheduler, signals  # noqa: F401  (registers the audit receivers)
        from accounts import db_checks  # noqa: F401  (registers the database health checks)
        backup_scheduler.start()
        from accounts import jobs
        jobs.start()
