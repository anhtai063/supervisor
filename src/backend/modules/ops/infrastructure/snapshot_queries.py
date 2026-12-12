"""SQLite operations on the caller-owned storage and backup connections."""


def history_snapshot(db):
    return [row[0] for row in db.execute("SELECT history_json FROM rounds ORDER BY id")]


def initialize_receipt(db):
    db.execute("PRAGMA synchronous=EXTRA")
    db.execute(
        "CREATE TABLE receipt (protocol INTEGER PRIMARY KEY, snapshot_id TEXT NOT NULL, "
        "database_checksum TEXT NOT NULL, manifest_digest TEXT NOT NULL, schema_version INTEGER NOT NULL)"
    )


def commit_receipt(db, values):
    # The receipt directory entry predates publication. SQLite controls
    # receipt visibility and the DELETE journal commit/sync protocol.
    db.execute("PRAGMA synchronous=EXTRA")
    db.execute("BEGIN IMMEDIATE")
    db.execute("INSERT INTO receipt VALUES (?, ?, ?, ?, ?)", values)
    db.commit()


def read_receipts(db):
    return [tuple(row) for row in db.execute(
        "SELECT protocol, snapshot_id, database_checksum, manifest_digest, schema_version FROM receipt"
    )]
