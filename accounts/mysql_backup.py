"""Backup and restore for MySQL / MariaDB (XAMPP, WAMP, hosted).

Two ways to make the dump, both producing a plain ``.sql`` file that ``mysql`` can read back:

1. ``mysqldump`` (or ``mariadb-dump``) when it can be found: on PATH, in ``MYSQLDUMP_PATH``, or in the usual
   XAMPP / WAMP / MySQL / MariaDB folders on Windows. The password is passed in a temporary options file, never on
   the command line.
2. Otherwise a built-in dump written by this module (``SHOW CREATE TABLE`` + ``INSERT`` statements), so a backup works
   on a machine that only has the application installed. Every statement is preceded by a ``-- stmt`` marker line,
   which lets the built-in restore run the file without the ``mysql`` program.
"""
import datetime
import glob
import os
import shutil
import subprocess
import tempfile
from decimal import Decimal
from pathlib import Path

MARKER = "-- stmt"
HEADER = "-- AIBusinessAssistant MySQL dump (built in)"
ROWS_PER_INSERT = 200

_WINDOWS_DIRS = [
    r"C:\xampp\mysql\bin", r"D:\xampp\mysql\bin", r"C:\wamp64\bin\mysql\*\bin", r"C:\wamp\bin\mysql\*\bin",
    r"C:\laragon\bin\mysql\*\bin", r"C:\Program Files\MariaDB *\bin", r"C:\Program Files\MySQL\MySQL Server *\bin",
]


class MySQLBackupError(Exception):
    pass


def find_tool(names, env_var):
    """Full path of a MySQL command line program, or None."""
    given = os.getenv(env_var, "").strip().strip('"')
    if given and Path(given).is_file():
        return given
    for name in names:
        found = shutil.which(name)
        if found:
            return found
    for pattern in _WINDOWS_DIRS:
        for folder in sorted(glob.glob(pattern), reverse=True):
            for name in names:
                for candidate in (Path(folder) / name, Path(folder) / (name + ".exe")):
                    if candidate.is_file():
                        return str(candidate)
    return None


def _options_file(cfg):
    """A temporary [client] file holding the login, readable only by us. Returns its path."""
    def q(value):
        return '"' + str(value).replace("\\", "\\\\").replace('"', '\\"') + '"'
    lines = ["[client]", f"user={q(cfg.get('USER') or '')}", f"password={q(cfg.get('PASSWORD') or '')}",
             f"host={q(cfg.get('HOST') or 'localhost')}", f"port={int(cfg.get('PORT') or 3306)}"]
    handle, path = tempfile.mkstemp(suffix=".cnf")
    with os.fdopen(handle, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return path


def dump_with_tool(cfg, dest, tool):
    cnf = _options_file(cfg)
    try:
        cmd = [tool, f"--defaults-extra-file={cnf}", "--single-transaction", "--routines", "--triggers",
               "--default-character-set=utf8mb4", "--result-file", str(dest), str(cfg["NAME"])]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=3600)
    finally:
        Path(cnf).unlink(missing_ok=True)
    if proc.returncode != 0:
        raise MySQLBackupError(f"mysqldump failed: {proc.stderr.strip()[:400]}")


# ---- built-in dump -----------------------------------------------------------
_ESCAPES = {"\\": "\\\\", "'": "\\'", "\0": "\\0", "\n": "\\n", "\r": "\\r", "\x1a": "\\Z"}


def sql_value(value):
    """One Python value as MySQL literal text (one line, no raw newlines)."""
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, (int, Decimal)):
        return str(value)
    if isinstance(value, float):
        return repr(value)
    if isinstance(value, (bytes, bytearray, memoryview)):
        data = bytes(value)
        return "X'" + data.hex() + "'" if data else "''"
    if isinstance(value, datetime.datetime):
        return "'" + value.strftime("%Y-%m-%d %H:%M:%S.%f") + "'"
    if isinstance(value, (datetime.date, datetime.time, datetime.timedelta)):
        return "'" + str(value) + "'"
    return "'" + "".join(_ESCAPES.get(ch, ch) for ch in str(value)) + "'"


def _q(name):
    return "`" + str(name).replace("`", "``") + "`"


def dump_python(connection, dest):
    """Write every base table (structure + rows) to ``dest`` using only the open Django connection."""
    with open(dest, "w", encoding="utf-8", newline="\n") as out, connection.cursor() as cur:
        def stmt(text):
            out.write(MARKER + "\n" + text + ";\n")

        out.write(HEADER + "\n-- Created " + datetime.datetime.now().isoformat(timespec="seconds") + "\n")
        stmt("SET NAMES utf8mb4")
        stmt("SET FOREIGN_KEY_CHECKS=0")
        stmt("SET SQL_MODE='NO_AUTO_VALUE_ON_ZERO'")
        stmt("SET UNIQUE_CHECKS=0")
        cur.execute("SELECT TABLE_NAME FROM information_schema.TABLES WHERE TABLE_SCHEMA = DATABASE() "
                    "AND TABLE_TYPE = 'BASE TABLE' ORDER BY TABLE_NAME")
        tables = [row[0] for row in cur.fetchall()]
        for table in tables:
            cur.execute(f"SHOW CREATE TABLE {_q(table)}")
            create = cur.fetchone()[1]
            stmt(f"DROP TABLE IF EXISTS {_q(table)}")
            stmt(create)
            cur.execute(f"SELECT * FROM {_q(table)}")
            columns = ", ".join(_q(c[0]) for c in cur.description)
            while True:
                rows = cur.fetchmany(ROWS_PER_INSERT)
                if not rows:
                    break
                values = ",".join("(" + ",".join(sql_value(v) for v in row) + ")" for row in rows)
                stmt(f"INSERT INTO {_q(table)} ({columns}) VALUES {values}")
        stmt("SET FOREIGN_KEY_CHECKS=1")
        stmt("SET UNIQUE_CHECKS=1")
        out.write("-- end of dump\n")


def write_backup(connection, cfg, dest):
    """Dump with mysqldump when available; if it is missing or fails, use the built-in dump."""
    tool = find_tool(["mysqldump", "mariadb-dump"], "MYSQLDUMP_PATH")
    if tool:
        try:
            dump_with_tool(cfg, dest, tool)
            return "mysqldump"
        except (MySQLBackupError, OSError, subprocess.SubprocessError):
            Path(dest).unlink(missing_ok=True)
    dump_python(connection, dest)
    return "built-in"


# ---- restore -------------------------------------------------------------------
def looks_like_dump(path):
    """True when the file is a SQL dump of this application (it creates the django_migrations table)."""
    return "django_migrations" in Path(path).read_text(encoding="utf-8", errors="replace")


def restore_with_tool(cfg, sql_file, tool):
    cnf = _options_file(cfg)
    try:
        with open(sql_file, "rb") as fh:
            proc = subprocess.run([tool, f"--defaults-extra-file={cnf}", "--default-character-set=utf8mb4", str(cfg["NAME"])],
                                  stdin=fh, capture_output=True, text=True, timeout=7200)
    finally:
        Path(cnf).unlink(missing_ok=True)
    if proc.returncode != 0:
        raise MySQLBackupError(f"mysql failed: {proc.stderr.strip()[:400]}")


def restore_python(connection, sql_file):
    """Runs a dump made by ``dump_python`` (it needs the ``-- stmt`` markers)."""
    text = Path(sql_file).read_text(encoding="utf-8")
    if MARKER not in text:
        raise MySQLBackupError("This dump was not made by the built-in backup, so the mysql program is needed to restore it.")
    parts = text.split("\n" + MARKER + "\n")
    with connection.cursor() as cur:
        for part in parts[1:]:
            statement = part.rstrip()
            if statement.endswith("-- end of dump"):
                statement = statement[: -len("-- end of dump")].rstrip()
            if statement.endswith(";"):
                statement = statement[:-1]
            if statement:
                cur.execute(statement)


def restore(connection, cfg, sql_file):
    tool = find_tool(["mysql", "mariadb"], "MYSQL_PATH")
    if tool:
        restore_with_tool(cfg, sql_file, tool)
        return "mysql"
    restore_python(connection, sql_file)
    return "built-in"
