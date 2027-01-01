"""Migration idempotency tests for the lightweight DB bootstrap migrator."""
from __future__ import annotations

import sqlite3

from app.db import database as db_module
from app.db.database import connection


def test_title_column_exists_after_init(isolated_settings) -> None:
    with connection() as conn:
        cols = {row[1] for row in conn.execute("PRAGMA table_info(videos)").fetchall()}
    assert "title" in cols


def test_run_migrations_is_idempotent(isolated_settings) -> None:
    # Force a second pass.
    db_module._reset_init_cache_for_tests()
    with connection() as conn:
        before = {row[1] for row in conn.execute("PRAGMA table_info(videos)").fetchall()}

    db_module._reset_init_cache_for_tests()
    with connection() as conn:
        after = {row[1] for row in conn.execute("PRAGMA table_info(videos)").fetchall()}

    assert before == after  # no duplicate columns added
    assert "title" in after


def test_run_migrations_skips_existing_column(isolated_settings) -> None:
    """If `title` already exists, _run_migrations must not raise."""
    # First init creates the column.
    with connection() as conn:
        pass
    # Manually invoke the migrator a second time on the same connection.
    import sqlite3
    settings = isolated_settings
    conn = sqlite3.connect(settings.db_path)
    try:
        db_module._run_migrations(conn)  # should be a no-op
        cols = {row[1] for row in conn.execute("PRAGMA table_info(videos)").fetchall()}
        assert "title" in cols
    finally:
        conn.close()



def test_export_claim_migration_preserves_an_interrupted_legacy_clip():
    conn = sqlite3.connect(":memory:")
    try:
        conn.execute("CREATE TABLE videos(id TEXT PRIMARY KEY, title TEXT)")
        conn.execute("CREATE TABLE clips(id TEXT PRIMARY KEY, status TEXT)")
        conn.execute("INSERT INTO clips(id, status) VALUES ('old', 'exporting')")
        db_module._run_migrations(conn)
        db_module._run_migrations(conn)
        assert conn.execute("SELECT id,status,export_started_ns FROM clips").fetchall() == [
            ("old", "exporting", None)
        ]
    finally:
        conn.close()
