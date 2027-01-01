"""Database health checks (run by `manage.py migrate` and `manage.py check --database default`).

MySQL tables that are not InnoDB cannot roll back a failed sale, refund or stock change, and are the tables that
end up "marked as crashed" after an unclean shutdown. Warn about them; never change anything automatically.
"""
from django.apps import apps
from django.core.checks import Tags, Warning, register
from django.db import connections


def non_innodb_tables(connection):
    """Names of this project's tables that use an engine other than InnoDB (MySQL/MariaDB only)."""
    if connection.vendor != "mysql":
        return []
    ours = {m._meta.db_table for m in apps.get_models()}
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT table_name, engine FROM information_schema.tables "
            "WHERE table_schema = DATABASE() AND table_type = 'BASE TABLE'"
        )
        rows = cursor.fetchall()
    return sorted(name for name, engine in rows if name in ours and (engine or "").upper() != "INNODB")


@register(Tags.database)
def check_innodb(app_configs, databases=None, **kwargs):
    problems = []
    for alias in databases or []:
        connection = connections[alias]
        if connection.vendor != "mysql":
            continue
        try:
            tables = non_innodb_tables(connection)
        except Exception:  # noqa: BLE001 - a health check must never stop the app from starting
            continue
        if tables:
            shown = ", ".join(tables[:8]) + (f" and {len(tables) - 8} more" if len(tables) > 8 else "")
            problems.append(Warning(
                f"{len(tables)} table(s) in database '{alias}' are not InnoDB: {shown}.",
                hint="Back up first, then run ALTER TABLE <name> ENGINE=InnoDB; for each. Non-InnoDB tables cannot roll back "
                     "a failed sale or stock change and are the ones that get 'marked as crashed' after a power cut.",
                id="accounts.W001",
            ))
    return problems
