"""Database-level foreign keys.

Tables created while MySQL used MyISAM (the old XAMPP default) never got their foreign keys: MyISAM ignores them, and
converting to InnoDB does not add them back. Without them the database cannot refuse a row that points at nothing.
This module finds every link Django expects, checks which exist, counts rows that point at nothing ("orphans") and
adds only the links that are safe to add. It never deletes or changes data."""
import hashlib

from django.apps import apps
from django.db import DatabaseError, connection as default_connection


def quote(name):
    return "`" + name.replace("`", "``") + "`"


def fk_fields(only_app=None):
    """(model, field) for each ordinary foreign key Django expects a database constraint for."""
    out = []
    for model in apps.get_models(include_auto_created=True):
        meta = model._meta
        if meta.proxy or not meta.managed or meta.swapped:
            continue
        if only_app and meta.app_label != only_app:
            continue
        for field in meta.local_fields:
            remote = getattr(field, "remote_field", None)
            if remote is None or not getattr(field, "many_to_one", False) and not getattr(field, "one_to_one", False):
                continue
            if not field.db_constraint or remote.model._meta.swapped:
                continue
            out.append((model, field))
    return out


def existing_fk_columns(connection, table):
    """Columns of ``table`` that already have a foreign key."""
    with connection.cursor() as cursor:
        constraints = connection.introspection.get_constraints(cursor, table)
    return {cols for c in constraints.values() if c.get("foreign_key") for cols in c["columns"]}


def count_orphans(connection, model, field):
    """How many rows point at a parent that does not exist, plus a few example ids."""
    child, col = model._meta.db_table, field.column
    parent_meta = field.remote_field.model._meta
    parent = parent_meta.db_table
    parent_col = field.target_field.column
    q = connection.ops.quote_name
    pk = q(model._meta.pk.column)
    where = f"c.{q(col)} IS NOT NULL AND p.{q(parent_col)} IS NULL"
    base = f"FROM {q(child)} c LEFT JOIN {q(parent)} p ON c.{q(col)} = p.{q(parent_col)} WHERE {where}"
    with connection.cursor() as cursor:
        cursor.execute("SELECT COUNT(*) " + base)
        n = cursor.fetchone()[0]
        sample = []
        if n:
            cursor.execute(f"SELECT c.{pk} " + base + " LIMIT 5")
            sample = [row[0] for row in cursor.fetchall()]
    return n, sample


def constraint_name(table, column):
    digest = hashlib.md5(f"{table}.{column}".encode()).hexdigest()[:8]  # nosec B324 - a short stable name suffix, not security
    return f"fk_{table}_{column}"[:50] + "_" + digest


def plan(connection=None, only_app=None, existing=existing_fk_columns):
    """One entry per expected foreign key: present, missing (safe to add) or orphans (rows to fix first)."""
    connection = connection or default_connection
    cache, rows = {}, []
    for model, field in fk_fields(only_app):
        table = model._meta.db_table
        if table not in cache:
            try:
                cache[table] = existing(connection, table)
            except DatabaseError:
                cache[table] = None
        row = {"model": model._meta.label, "field": field.name, "table": table, "column": field.column,
               "parent": field.remote_field.model._meta.db_table, "parent_column": field.target_field.column,
               "orphans": 0, "sample": [], "state": "present", "error": ""}
        if cache[table] is None:
            row.update(state="error", error="could not read this table's constraints")
        elif field.column not in cache[table]:
            try:
                row["orphans"], row["sample"] = count_orphans(connection, model, field)
                row["state"] = "orphans" if row["orphans"] else "missing"
            except DatabaseError as exc:
                row.update(state="error", error=str(exc))
        rows.append(row)
    return rows


def add_constraint(connection, row):
    q = quote
    sql = (f"ALTER TABLE {q(row['table'])} ADD CONSTRAINT {q(constraint_name(row['table'], row['column']))} "
           f"FOREIGN KEY ({q(row['column'])}) REFERENCES {q(row['parent'])} ({q(row['parent_column'])})")
    with connection.cursor() as cursor:
        cursor.execute(sql)


# ------------------------------------------------------------------ fixing orphans (always with a backup first)
def orphan_ids(connection, model, field, limit=1000):
    """Primary keys of the rows whose link points at nothing."""
    child, col = model._meta.db_table, field.column
    parent = field.remote_field.model._meta.db_table
    q = connection.ops.quote_name
    pk = q(model._meta.pk.column)
    # Identifiers come from Django's own model metadata (quoted); the limit is an int.
    sql = (f"SELECT c.{pk} FROM {q(child)} c LEFT JOIN {q(parent)} p ON c.{q(col)} = p.{q(field.target_field.column)} "
           f"WHERE c.{q(col)} IS NOT NULL AND p.{q(field.target_field.column)} IS NULL ORDER BY c.{pk} LIMIT {int(limit)}")  # nosec B608
    with connection.cursor() as cursor:
        cursor.execute(sql)
        return [r[0] for r in cursor.fetchall()]


def describe(model, pk):
    """The row as plain column values (a few of them), without touching its missing parent."""
    row = model._default_manager.filter(pk=pk).values().first() or {}
    return {k: (str(v)[:40] if v is not None else None) for k, v in list(row.items())[:8]}


def cascade(model, pks):
    """What deleting these rows would also remove: {"app.Model": count} (the rows themselves are not included)."""
    from django.db.models.deletion import Collector
    collector = Collector(using="default")
    collector.collect(list(model._default_manager.filter(pk__in=pks)))
    out = {}
    for m, instances in collector.data.items():
        if m is not model:
            out[m._meta.label] = len(instances)
    return out


def backup_rows(model, pks, path):
    """Write the rows (and what deleting them would cascade to) to a JSON file that ``loaddata`` can restore."""
    from django.core import serializers
    from django.db.models.deletion import Collector
    collector = Collector(using="default")
    collector.collect(list(model._default_manager.filter(pk__in=pks)))
    objects = [obj for instances in collector.data.values() for obj in instances]
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(serializers.serialize("json", objects, indent=1))
    return len(objects)
