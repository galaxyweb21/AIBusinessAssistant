"""Migration helper: add an index only when it is not already there.

MySQL cannot roll back schema changes, so a migration that stopped part-way leaves its first index behind and the
next run fails with "Duplicate key name". These operations make index migrations safe to run again.
"""
from django.db.migrations.operations import AddConstraint, AddIndex


def _exists(schema_editor, model, name):
    connection = schema_editor.connection
    with connection.cursor() as cursor:
        return name in connection.introspection.get_constraints(cursor, model._meta.db_table)


class AddIndexIfMissing(AddIndex):
    def database_forwards(self, app_label, schema_editor, from_state, to_state):
        model = to_state.apps.get_model(app_label, self.model_name)
        if self.allow_migrate_model(schema_editor.connection.alias, model) and not _exists(schema_editor, model, self.index.name):
            schema_editor.add_index(model, self.index)

    def database_backwards(self, app_label, schema_editor, from_state, to_state):
        model = from_state.apps.get_model(app_label, self.model_name)
        if self.allow_migrate_model(schema_editor.connection.alias, model) and _exists(schema_editor, model, self.index.name):
            schema_editor.remove_index(model, self.index)


class AddConstraintIfMissing(AddConstraint):
    """Same idea for constraints: skip when a constraint with that name already exists (re-run after a partial MySQL run)."""

    def database_forwards(self, app_label, schema_editor, from_state, to_state):
        model = to_state.apps.get_model(app_label, self.model_name)
        if self.allow_migrate_model(schema_editor.connection.alias, model) and not _exists(schema_editor, model, self.constraint.name):
            schema_editor.add_constraint(model, self.constraint)
