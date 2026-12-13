"""Offline R7 SQLite rehearsal in a dedicated PostgreSQL schema."""

from contextlib import closing
from hashlib import sha256
import json

from modules.ops.infrastructure.sqlite_schema import VERSION, StorageError, connect, initialize, user_tables, validate_contents


def _layout(db):
    return {
        table: tuple(tuple(row) for row in db.execute(
            "SELECT name, type, pk FROM pragma_table_info(?) ORDER BY cid", (table,)
        ))
        for table in sorted(user_tables(db))
    }


def _canonical_layout():
    import sqlite3

    with closing(sqlite3.connect(":memory:")) as db:
        initialize(db)
        return _layout(db)


def _snapshot(db, layout):
    rows = {}
    for table, columns in layout.items():
        names = ", ".join(f'"{name}"' for name, _, _ in columns)
        keys = sorted((key, name) for name, _, key in columns if key)
        order = ", ".join(f'"{name}"' for _, name in keys)
        rows[table] = [tuple(row) for row in db.execute(
            f'SELECT {names} FROM "{table}" ORDER BY {order}'
        ).fetchall()]
        for row in rows[table]:
            for value, (_, kind, _) in zip(row, columns, strict=True):
                if value is not None and (
                    type(value) is not {"INTEGER": int, "TEXT": str}[kind]
                    or kind == "TEXT" and "\x00" in value
                ):
                    raise StorageError("unsupported SQLite rehearsal value")
    return rows


def _digest(rows):
    data = json.dumps([VERSION, rows], ensure_ascii=True, separators=(",", ":"), sort_keys=True)
    return sha256(data.encode("ascii")).hexdigest()


def _read_mirror(db, schema, layout):
    from psycopg import sql

    return {
        table: db.execute(sql.SQL("SELECT {} FROM {} ORDER BY {}").format(
            sql.SQL(", ").join(sql.Identifier(name) for name, _, _ in columns),
            sql.Identifier(schema, table),
            sql.SQL(", ").join(sql.Identifier(name) for _, name in sorted(
                (key, name) for name, _, key in columns if key
            )),
        )).fetchall()
        for table, columns in layout.items()
    }


def import_copy(source, dsn, schema):
    """Import one immutable snapshot. Identical concurrent attempts share one result."""
    from psycopg import connect as pg_connect, sql

    if not schema.startswith("mp60_rehearsal_") or len(schema.encode("utf-8")) > 63:
        raise StorageError("a dedicated rehearsal schema is required")
    layout = _canonical_layout()
    with closing(connect(source, "ro")) as sqlite:
        sqlite.execute("BEGIN")
        validate_contents(sqlite)
        if _layout(sqlite) != layout:
            raise StorageError("unexpected SQLite rehearsal layout")
        rows = _snapshot(sqlite, layout)
    digest = _digest(rows)
    with pg_connect(dsn) as db:
        db.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
        db.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (schema,))
        if db.execute("SELECT 1 FROM pg_namespace WHERE nspname = %s", (schema,)).fetchone():
            expected = db.execute(sql.SQL("SELECT version, digest FROM {}").format(
                sql.Identifier(schema, "rehearsal_snapshot")
            )).fetchall()
            if expected != [(VERSION, digest)]:
                raise StorageError("rehearsal schema belongs to a different snapshot")
            if _digest(_read_mirror(db, schema, layout)) != digest:
                raise StorageError("rehearsal snapshot integrity mismatch")
            return "already_imported", digest
        db.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        for table, columns in layout.items():
            keys = sorted((key, name) for name, _, key in columns if key)
            definitions = [sql.SQL("{} {}").format(
                sql.Identifier(name), sql.SQL({"INTEGER": "bigint", "TEXT": 'text COLLATE "C"'}[kind])
            ) for name, kind, _ in columns]
            definitions.append(sql.SQL("PRIMARY KEY ({})").format(
                sql.SQL(", ").join(sql.Identifier(name) for _, name in keys)
            ))
            target = sql.Identifier(schema, table)
            db.execute(sql.SQL("CREATE TABLE {} ({})").format(target, sql.SQL(", ").join(definitions)))
            with db.cursor() as cursor:
                cursor.executemany(sql.SQL("INSERT INTO {} VALUES ({})").format(
                    target, sql.SQL(", ").join(sql.Placeholder() for _ in columns)
                ), rows[table])
        if _digest(_read_mirror(db, schema, layout)) != digest:
            raise StorageError("rehearsal snapshot integrity mismatch")
        metadata = sql.Identifier(schema, "rehearsal_snapshot")
        db.execute(sql.SQL("CREATE TABLE {} (version integer PRIMARY KEY, digest text NOT NULL)").format(metadata))
        db.execute(sql.SQL("INSERT INTO {} VALUES (%s, %s)").format(metadata), (VERSION, digest))
    return "imported", digest


def restore_copy(destination, dsn, schema):
    """Restore to a new SQLite file and publish only after canonical validation."""
    from pathlib import Path
    from tempfile import TemporaryDirectory

    from psycopg import connect as pg_connect, sql
    from modules.ops.infrastructure.sqlite_schema import publish_new

    layout = _canonical_layout()
    with pg_connect(dsn) as db:
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        metadata = db.execute(sql.SQL("SELECT version, digest FROM {}").format(
            sql.Identifier(schema, "rehearsal_snapshot")
        )).fetchall()
        rows = _read_mirror(db, schema, layout)
        if metadata != [(VERSION, _digest(rows))]:
            raise StorageError("rehearsal snapshot integrity mismatch")
    with TemporaryDirectory(dir=destination.parent) as work:
        staged = Path(work) / destination.name
        with closing(connect(staged, "rwc")) as db:
            db.execute("BEGIN IMMEDIATE")
            initialize(db)
            db.execute("PRAGMA defer_foreign_keys=ON")
            for table, columns in layout.items():
                db.execute(f'DELETE FROM "{table}"')
                placeholders = ", ".join("?" for _ in columns)
                db.executemany(f'INSERT INTO "{table}" VALUES ({placeholders})', rows[table])
            validate_contents(db)
            if _snapshot(db, layout) != rows:
                raise StorageError("rehearsal restore integrity mismatch")
            db.commit()
        publish_new(staged, destination)
