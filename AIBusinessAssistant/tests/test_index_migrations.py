"""The index migrations can be run again after a partial run (MySQL cannot roll back schema changes)."""
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase


class RerunnableIndexMigrationTests(TransactionTestCase):
    def names(self, table):
        with connection.cursor() as c:
            return set(connection.introspection.get_constraints(c, table))

    def test_migration_succeeds_when_the_index_is_already_there(self):
        executor = MigrationExecutor(connection)
        executor.migrate([("dashboard", "0001_initial")])
        executor = MigrationExecutor(connection)
        with connection.cursor() as c:
            c.execute('CREATE INDEX "aichat_biz_user_idx" ON "dashboard_aichathistory" ("business_id", "user_id", "created_at")')
        executor.migrate([("dashboard", "0002_aichathistory_aichat_biz_user_idx_and_more")])
        names = self.names("dashboard_aichathistory") | self.names("dashboard_businessalert")
        self.assertIn("aichat_biz_user_idx", names)
        self.assertIn("alert_biz_read_idx", names)

    def test_going_back_and_forward_again_is_clean(self):
        executor = MigrationExecutor(connection)
        executor.migrate([("dashboard", "0001_initial")])
        self.assertNotIn("alert_biz_read_idx", self.names("dashboard_businessalert"))
        MigrationExecutor(connection).migrate([("dashboard", "0002_aichathistory_aichat_biz_user_idx_and_more")])
        self.assertIn("alert_biz_read_idx", self.names("dashboard_businessalert"))
