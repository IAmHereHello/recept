import sqlite3
from datetime import date

import app.database as database_module
import app.routers.weight as weight_module
from app.routers.weight import compute_stats, week_start


def freeze(monkeypatch, d):
    monkeypatch.setattr(weight_module, "_today", lambda: d)


def person(client, name):
    data = client.get("/weight/overview").json()
    return next(p for p in data["people"] if p["person"] == name)


def test_week_runs_sunday_to_saturday():
    assert week_start(date(2026, 11, 28)) == date(2026, 11, 22)  # Saturday -> previous Sunday
    assert week_start(date(2026, 11, 22)) == date(2026, 11, 22)  # Sunday is its own start
    assert week_start(date(2026, 11, 29)) == date(2026, 11, 29)


def test_overview_has_both_profiles_seeded(client):
    data = client.get("/weight/overview").json()
    assert [p["person"] for p in data["people"]] == ["michael", "rachel"]
    assert data["people"][0]["measurements"] == []
    assert data["people"][0]["weighed_this_week"] is False


def test_add_measurement_defaults_to_today_and_rounds(client, monkeypatch):
    freeze(monkeypatch, date(2026, 11, 28))
    resp = client.post("/weight/measurements/michael", json={"weight_kg": 92.46})
    assert resp.status_code == 201, resp.text
    assert resp.json()["measured_on"] == "2026-11-28"
    assert resp.json()["weight_kg"] == 92.5
    p = person(client, "michael")
    assert p["weighed_this_week"] is True
    assert person(client, "rachel")["weighed_this_week"] is False


def test_rejects_unrealistic_and_future(client, monkeypatch):
    freeze(monkeypatch, date(2026, 11, 28))
    assert client.post("/weight/measurements/michael", json={"weight_kg": 29.9}).status_code == 422
    assert client.post("/weight/measurements/michael", json={"weight_kg": 300.1}).status_code == 422
    assert client.post("/weight/measurements/michael",
                       json={"weight_kg": 80, "measured_on": "2026-11-29"}).status_code == 422
    assert client.post("/weight/measurements/nobody", json={"weight_kg": 80}).status_code == 422


def test_second_measurement_same_week_needs_overwrite(client, monkeypatch):
    freeze(monkeypatch, date(2026, 11, 28))
    first = client.post("/weight/measurements/rachel", json={"weight_kg": 70, "measured_on": "2026-11-22"}).json()
    resp = client.post("/weight/measurements/rachel", json={"weight_kg": 69.5})
    assert resp.status_code == 409
    assert resp.json()["detail"]["existing"]["weight_kg"] == 70
    resp = client.post("/weight/measurements/rachel", json={"weight_kg": 69.5, "overwrite": True})
    assert resp.status_code == 201
    assert resp.json()["id"] == first["id"]
    ms = person(client, "rachel")["measurements"]
    assert len(ms) == 1 and ms[0]["weight_kg"] == 69.5 and ms[0]["measured_on"] == "2026-11-28"


def test_previous_week_is_separate(client, monkeypatch):
    freeze(monkeypatch, date(2026, 11, 28))
    client.post("/weight/measurements/michael", json={"weight_kg": 93, "measured_on": "2026-11-21"})
    assert client.post("/weight/measurements/michael", json={"weight_kg": 92}).status_code == 201
    assert len(person(client, "michael")["measurements"]) == 2


def test_update_and_delete_measurement(client, monkeypatch):
    freeze(monkeypatch, date(2026, 11, 28))
    a = client.post("/weight/measurements/michael", json={"weight_kg": 93, "measured_on": "2026-11-21"}).json()
    b = client.post("/weight/measurements/michael", json={"weight_kg": 92}).json()
    resp = client.put(f"/weight/measurements/{a['id']}", json={"weight_kg": 93.4})
    assert resp.status_code == 200 and resp.json()["weight_kg"] == 93.4
    assert resp.json()["measured_on"] == "2026-11-21"
    # moving a into b's week conflicts unless overwrite
    resp = client.put(f"/weight/measurements/{a['id']}", json={"weight_kg": 93.4, "measured_on": "2026-11-27"})
    assert resp.status_code == 409
    resp = client.put(f"/weight/measurements/{a['id']}",
                      json={"weight_kg": 93.4, "measured_on": "2026-11-27", "overwrite": True})
    assert resp.status_code == 200
    ms = person(client, "michael")["measurements"]
    assert [m["id"] for m in ms] == [a["id"]]
    assert client.delete(f"/weight/measurements/{a['id']}").status_code == 204
    assert client.delete(f"/weight/measurements/{b['id']}").status_code == 404
    assert person(client, "michael")["measurements"] == []


def test_profile_update_and_kcal_target(client):
    resp = client.put("/weight/profiles/rachel", json={
        "height_cm": 170, "birth_year": 1999, "sex": "vrouw",
        "activity_level": "licht_actief", "goal_weight_kg": 62.25,
    })
    assert resp.status_code == 200, resp.text
    prof = resp.json()["profile"]
    assert prof["goal_weight_kg"] == 62.2 or prof["goal_weight_kg"] == 62.3
    assert prof["kcal_target"] is None

    resp = client.put("/weight/profiles/rachel/kcal-target", json={"kcal_target": 1750, "note": "Tempo ok"})
    assert resp.status_code == 200
    assert resp.json()["kcal_target"] == 1750
    assert resp.json()["kcal_target_note"] == "Tempo ok"
    stamp = resp.json()["kcal_target_updated_at"]
    assert stamp

    # saving the profile form again with the same kcal value keeps Claude's note/timestamp
    client.put("/weight/profiles/rachel", json={
        "height_cm": 171, "birth_year": 1999, "sex": "vrouw",
        "activity_level": "licht_actief", "goal_weight_kg": 62, "kcal_target": 1750,
    })
    prof = person(client, "rachel")["profile"]
    assert prof["height_cm"] == 171
    assert prof["kcal_target_note"] == "Tempo ok"
    assert prof["kcal_target_updated_at"] == stamp

    assert client.put("/weight/profiles/rachel/kcal-target", json={"kcal_target": 100}).status_code == 422
    assert client.put("/weight/profiles/rachel", json={"activity_level": "heel_druk"}).status_code == 422


def test_stats():
    ms = [
        {"measured_on": "2026-09-26", "weight_kg": 95.0},
        {"measured_on": "2026-10-31", "weight_kg": 93.0},
        {"measured_on": "2026-11-07", "weight_kg": 92.6},
        {"measured_on": "2026-11-14", "weight_kg": 92.0},
        {"measured_on": "2026-11-21", "weight_kg": 91.8},
        {"measured_on": "2026-11-28", "weight_kg": 91.0},
    ]
    s = compute_stats(ms, 85.0)
    assert s["start_weight_kg"] == 95.0 and s["current_weight_kg"] == 91.0
    assert s["to_go_kg"] == 6.0
    assert s["total_change_kg"] == -4.0
    # last 4 weeks: 2026-10-31 (93.0) -> 2026-11-28 (91.0) = -2.0 kg / 4 weeks
    assert s["pace_kg_per_week_4w"] == -0.5
    # 8-week trend excludes 2026-09-26
    assert s["trend_line"]["from_date"] == "2026-10-31"
    assert s["trend_kg_per_week_8w"] < 0


def test_stats_single_measurement():
    s = compute_stats([{"measured_on": "2026-11-28", "weight_kg": 80.0}], None)
    assert s["pace_kg_per_week_4w"] is None and s["trend_line"] is None and s["to_go_kg"] is None


def test_existing_db_is_backed_up_before_weight_tables(tmp_path, monkeypatch):
    db = tmp_path / "old.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE recipes (id INTEGER PRIMARY KEY, name TEXT NOT NULL)")
    conn.execute("INSERT INTO recipes (name) VALUES ('Oud recept')")
    conn.commit()
    conn.close()
    monkeypatch.setattr(database_module, "DB_PATH", db)

    database_module.init_db()
    backups = list((tmp_path / "backups").glob("receptapp-*voor-gewichtstracker*.db"))
    assert len(backups) == 1
    b = sqlite3.connect(backups[0])
    assert b.execute("SELECT name FROM recipes").fetchall() == [("Oud recept",)]
    assert b.execute("SELECT name FROM sqlite_master WHERE name='weight_measurements'").fetchone() is None
    b.close()
    conn = sqlite3.connect(db)
    assert conn.execute("SELECT name FROM recipes").fetchall() == [("Oud recept",)]
    conn.close()

    # second start: tables exist, no new backup
    database_module.init_db()
    assert len(list((tmp_path / "backups").glob("*.db"))) == 1


def test_fresh_db_makes_no_backup(tmp_path, monkeypatch):
    monkeypatch.setattr(database_module, "DB_PATH", tmp_path / "new.db")
    database_module.init_db()
    assert not (tmp_path / "backups").exists()
