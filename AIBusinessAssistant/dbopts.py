"""Database connection options that depend on the engine."""

STRICT_SQL = "SET sql_mode=CONCAT(@@sql_mode, ',STRICT_TRANS_TABLES')"


def apply_mysql_strict_mode(databases, enabled=True):
    """MySQL/MariaDB: reject over-long or invalid values instead of silently trimming them. Other engines: untouched."""
    for config in databases.values():
        if enabled and str(config.get("ENGINE", "")).endswith("mysql"):
            config.setdefault("OPTIONS", {}).setdefault("init_command", STRICT_SQL)
    return databases
