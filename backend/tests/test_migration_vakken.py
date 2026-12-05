"""Migration to per-person slots + freezer stock, run on a copy of a database
made by the code before this change (tests/fixtures/old_main_pr14.db: recipes,
week 6-12 Dec 2026 planned, a freezer batch linked to a slot, reminders,
kookplan, shopping list)."""
import shutil
import sqlite3
from pathlib import Path

import app.database as database_module

FIXTURE = Path(__file__).parent / "fixtures" / "old_main_pr14.db"
KEEP = ["plan_slots", "plan_slot_sides", "freezer_reminders", "cook_plan_items", "cook_plan_parts",
        "recipes", "ingredients", "ratings", "cook_sessions", "shopping_lines", "rating_requests"]


def _dump(path, table, cols=None):
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    rows = [dict(r) for r in con.execute(f"SELECT * FROM {table} ORDER BY id")]
    con.close()
    if cols:
        rows = [{k: r[k] for k in cols} for r in rows]
    return rows


def _migrated(tmp_path, monkeypatch):
    db = tmp_path / "receptapp.db"
    shutil.copy(FIXTURE, db)
    monkeypatch.setattr(database_module, "DB_PATH", db)
    return db


def test_migration_keeps_all_data(tmp_path, monkeypatch):
    db = _migrated(tmp_path, monkeypatch)
    before = {t: _dump(db, t) for t in KEEP}
    old_freezer = _dump(db, "freezer_items")
    database_module.init_db()
    for t in KEEP:
        after = _dump(db, t, cols=list(before[t][0]) if before[t] else None)
        assert after == before[t], t
    new_freezer = _dump(db, "freezer_items")
    assert [r["id"] for r in new_freezer] == [r["id"] for r in old_freezer]
    for o, n in zip(old_freezer, new_freezer):
        for k in ("recipe_id", "portions_total", "portions_remaining", "frozen_at", "expires_at"):
            assert o[k] == n[k]
        assert n["kind"] == "gerecht" and n["unit"] == "portie" and n["name"] == "Chili sin carne"
    # the planned week still points at the same freezer batch
    con = sqlite3.connect(db)
    assert con.execute("SELECT COUNT(*) FROM plan_slots WHERE freezer_item_id IS NOT NULL").fetchone()[0] == 1
    assert con.execute("PRAGMA foreign_key_check").fetchall() == []
    fk = con.execute("PRAGMA foreign_key_list(plan_slots)").fetchall()
    assert any(r[2] == "freezer_items" for r in fk)
    con.close()


def test_migration_backup_restores_old_db(tmp_path, monkeypatch):
    db = _migrated(tmp_path, monkeypatch)
    database_module.init_db()
    backups = list((tmp_path / "backups").glob("*voor-vakken-vriezervoorraad*.db"))
    assert len(backups) == 1
    con = sqlite3.connect(backups[0])
    tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    con.close()
    assert "plan_slot_persons" not in tables and "freezer_items" in tables


def test_migration_is_idempotent_and_app_works(tmp_path, monkeypatch):
    _migrated(tmp_path, monkeypatch)
    database_module.init_db()
    database_module.init_db()
    from fastapi.testclient import TestClient
    import main
    with TestClient(main.app) as c:
        assert c.get("/plan/2026-12-06").status_code == 200
        assert c.get("/export?week=2026-12-06").status_code == 200
        assert c.get("/vriezerplan").status_code == 200
        assert c.get("/shopping/list?van=2026-12-06&tot=2026-12-12").status_code == 200


def test_migration_failure_rolls_back(tmp_path, monkeypatch):
    db = _migrated(tmp_path, monkeypatch)

    def boom(conn):
        conn.execute("CREATE TABLE plan_slot_persons (id INTEGER)")
        raise RuntimeError("stop")
    monkeypatch.setattr(database_module, "_migrate_vakken_vriezer", boom)
    try:
        database_module.init_db()
    except RuntimeError:
        pass
    con = sqlite3.connect(db)
    tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "plan_slot_persons" not in tables
    assert con.execute("SELECT COUNT(*) FROM freezer_items").fetchone()[0] == 1
    con.close()


def test_current_week_and_reminders_intact_after_first_sync(tmp_path, monkeypatch):
    """Week 6-12 Dec: after migration and the first planner sync, plan slots
    and the hand-made reminders are unchanged (only the link columns are filled)."""
    db = _migrated(tmp_path, monkeypatch)
    cols = ["id", "kind", "recipe_name", "date", "time", "status", "plan_date", "plan_slot", "deleted"]
    slots_before = _dump(db, "plan_slots")
    rem_before = _dump(db, "freezer_reminders", cols)
    from fastapi.testclient import TestClient
    import main
    with TestClient(main.app) as c:
        assert c.get("/vriezerplan").status_code == 200
        assert c.get("/plan/2026-12-06").status_code == 200
        koppel = c.get("/vriezerplan/koppelingen").json()
    assert _dump(db, "plan_slots") == slots_before
    rem_after = [r for r in _dump(db, "freezer_reminders", cols) if r["id"] in {x["id"] for x in rem_before}]
    assert rem_after == rem_before
    assert koppel["eerste_koppeling"]["gekoppeld"] + koppel["eerste_koppeling"]["niet_gekoppeld"] >= 1
