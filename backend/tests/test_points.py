import sqlite3
from datetime import date

import app.database as database_module
import app.routers.points as points_module
import app.routers.weight as weight_module

TODAY = date(2026, 11, 28)  # a Saturday; week 2026-11-22 .. 2026-11-28


def freeze(monkeypatch, d=TODAY):
    monkeypatch.setattr(points_module, "_today", lambda: d)
    monkeypatch.setattr(weight_module, "_today", lambda: d)


def acts(client):
    return {a["naam"]: a for a in client.get("/points/overview").json()["instellingen"]["activiteiten"]}


def add(client, person, activity, day, **extra):
    aid = acts(client)[activity]["id"]
    resp = client.post("/points/entries", json={"person": person, "activity_id": aid, "date": day, **extra})
    assert resp.status_code == 201, resp.text
    return resp.json()


def weigh(client, person, day, kg=80, overwrite=False):
    resp = client.post(f"/weight/measurements/{person}",
                       json={"measured_on": day, "weight_kg": kg, "overwrite": overwrite})
    assert resp.status_code == 201, resp.text
    return resp.json()


def ov(client, week=None):
    url = "/points/overview?tijdlijn=alles" + (f"&week={week}" if week else "")
    return client.get(url).json()


def kinds(data, soort):
    return [i for i in data["tijdlijn"] if i["soort"] == soort]


def imp(client, items):
    return client.post("/import/json/punten", json={"punten": items}).json()


# ---------------------------------------------------------------- migration

def test_defaults_seeded(client):
    data = ov(client)
    a = acts(client)
    assert a["Sportschool"]["punten"] == 10 and a["Sportschool"]["sport"]
    assert a["Fietsen (min. 30 min)"]["punten"] == 5
    assert a["Bruiloft-taak afgerond"]["omschrijving_verplicht"] and not a["Bruiloft-taak afgerond"]["sport"]
    assert data["instellingen"]["regels"] == {
        "weigh_points": 5, "weekmenu_points_per_day": 2, "weekbonus_points": 15, "weekbonus_min_sport": 2,
        "streak_weeks": 4, "streak_points": 25, "streak_min_sport": 1}
    assert [m["punten"] for m in data["mijlpalen"]] == [250, 500, 1000, 2000]
    assert data["teamtotaal"] == 0


def test_existing_db_backed_up_before_points_tables(tmp_path, monkeypatch):
    db = tmp_path / "old.db"
    monkeypatch.setattr(database_module, "DB_PATH", db)
    database_module.init_db()  # fresh: no backup
    conn = sqlite3.connect(db)
    conn.execute("INSERT INTO recipes (name) VALUES ('Oud recept')")
    for t in ("point_entries", "point_activities", "point_rules", "point_milestones"):
        conn.execute(f"DROP TABLE {t}")
    conn.commit()
    conn.close()

    database_module.init_db()
    backups = list((tmp_path / "backups").glob("receptapp-*-voor-puntensysteem.db"))
    assert len(backups) == 1
    b = sqlite3.connect(backups[0])
    assert b.execute("SELECT name FROM recipes").fetchall() == [("Oud recept",)]
    b.close()
    conn = sqlite3.connect(db)
    assert conn.execute("SELECT name FROM recipes").fetchall() == [("Oud recept",)]
    assert conn.execute("SELECT COUNT(*) FROM point_activities").fetchone()[0] == 6
    conn.close()
    database_module.init_db()
    assert len(list((tmp_path / "backups").glob("*.db"))) == 1


# ---------------------------------------------------------------- entries

def test_week_boundaries_sunday_to_saturday(client, monkeypatch):
    freeze(monkeypatch, date(2026, 11, 29))  # Sunday: a new week
    add(client, "michael", "Judo", "2026-11-28")  # Saturday -> previous week
    add(client, "michael", "Judo", "2026-11-29")  # Sunday -> this week
    data = ov(client)
    assert data["week"]["start"] == "2026-11-29" and data["week"]["eind"] == "2026-12-05"
    assert data["personen"]["michael"]["week"] == 10
    assert data["personen"]["michael"]["vorige_week"] == 10
    assert data["teamtotaal"] == 20


def test_points_frozen_at_entry_time(client, monkeypatch):
    freeze(monkeypatch)
    add(client, "rachel", "Sportschool", "2026-11-27")
    a = acts(client)["Sportschool"]
    client.put(f"/points/activities/{a['id']}", json={"name": "Sportschool", "points": 20, "is_sport": True})
    add(client, "rachel", "Sportschool", "2026-11-28")
    assert sorted(i["punten"] for i in kinds(ov(client), "activiteit")) == [10, 20]


def test_future_date_and_inactive_activity_and_description(client, monkeypatch):
    freeze(monkeypatch)
    a = acts(client)
    r = client.post("/points/entries", json={"person": "michael", "activity_id": a["Judo"]["id"], "date": "2026-11-29"})
    assert r.status_code == 422
    r = client.post("/points/entries", json={"person": "michael", "activity_id": a["Bruiloft-taak afgerond"]["id"]})
    assert r.status_code == 422 and "omschrijving" in r.json()["detail"]
    r = add(client, "michael", "Bruiloft-taak afgerond", None, description="Trouwringen besteld")
    assert r["invoer"]["omschrijving"] == "Trouwringen besteld" and r["invoer"]["datum"] == "2026-11-28"
    client.put(f"/points/activities/{a['Judo']['id']}", json={"name": "Judo", "points": 10, "is_sport": True, "active": False})
    r = client.post("/points/entries", json={"person": "michael", "activity_id": a["Judo"]["id"]})
    assert r.status_code == 422


def test_activity_with_entries_cannot_be_hard_deleted(client, monkeypatch):
    freeze(monkeypatch)
    add(client, "michael", "Judo", "2026-11-28")
    a = acts(client)
    assert client.delete(f"/points/activities/{a['Judo']['id']}").status_code == 409
    assert client.delete(f"/points/activities/{a['Wandelen (min. 30 min)']['id']}").status_code == 204
    r = client.post("/points/activities", json={"name": "Zwemmen", "points": 10, "is_sport": True})
    assert r.status_code == 201
    assert client.post("/points/activities", json={"name": "zwemmen", "points": 1}).status_code == 409


def test_delete_entry(client, monkeypatch):
    freeze(monkeypatch)
    e = add(client, "michael", "Judo", "2026-11-28")["invoer"]
    assert client.delete(f"/points/entries/{e['id']}").status_code == 204
    assert ov(client)["teamtotaal"] == 0
    assert client.delete(f"/points/entries/{e['id']}").status_code == 404


# ---------------------------------------------------------------- automatic points

def test_weighing_points_once_per_week_and_removed_with_weighing(client, monkeypatch):
    freeze(monkeypatch)
    m = weigh(client, "michael", "2026-11-25")
    assert ov(client)["personen"]["michael"]["week"] == 5
    weigh(client, "michael", "2026-11-28", kg=79, overwrite=True)  # overwrite: no extra points
    data = ov(client)
    assert data["personen"]["michael"]["totaal"] == 5
    assert len(kinds(data, "wegen")) == 1 and not kinds(data, "wegen")[0]["verwijderbaar"]
    client.delete(f"/weight/measurements/{m['id']}")
    assert ov(client)["teamtotaal"] == 0


def test_weekbonus_needs_two_sport_entries_each_and_is_revoked(client, monkeypatch):
    freeze(monkeypatch)
    add(client, "michael", "Judo", "2026-11-23")
    add(client, "michael", "Fietsen (min. 30 min)", "2026-11-24")
    add(client, "rachel", "Sportschool", "2026-11-25")
    add(client, "rachel", "Bruiloft-taak afgerond", "2026-11-25", description="Taart geproefd")  # not sport
    data = ov(client)
    assert not data["week"]["weekbonus_behaald"] and not kinds(data, "weekbonus")
    last = add(client, "rachel", "Wandelen (min. 30 min)", "2026-11-26")["invoer"]
    data = ov(client)
    assert data["week"]["weekbonus_behaald"]
    wb = kinds(data, "weekbonus")
    assert len(wb) == 1 and wb[0]["punten"] == 15 and wb[0]["persoon"] == "team" and wb[0]["datum"] == "2026-11-26"
    assert data["personen"]["team"]["week"] == 15
    assert data["week"]["punten"]["samen"] == 10 + 5 + 10 + 5 + 5 + 15
    client.delete(f"/points/entries/{last['id']}")
    assert not kinds(ov(client), "weekbonus")


def _qualify(client, sunday):
    """Both weigh and both do one sport in the week starting at this Sunday."""
    weigh(client, "michael", sunday)
    weigh(client, "rachel", sunday)
    add(client, "michael", "Judo", sunday)
    return add(client, "rachel", "Sportschool", sunday)["invoer"]


def test_streak_bonus_after_four_weeks_and_reset(client, monkeypatch):
    freeze(monkeypatch)
    for ws in ("2026-11-01", "2026-11-08", "2026-11-15"):
        _qualify(client, ws)
    data = ov(client)
    # Running week (22nd) not qualified yet: does not break the streak.
    assert data["streak"]["huidig_weken"] == 3 and not data["streak"]["huidige_week_telt_al_mee"]
    assert data["streak"]["weken_tot_volgende_bonus"] == 1
    assert not kinds(data, "streakbonus")
    _qualify(client, "2026-11-22")
    data = ov(client)
    assert data["streak"]["huidig_weken"] == 4 and data["streak"]["huidige_week_telt_al_mee"]
    sb = kinds(data, "streakbonus")
    assert len(sb) == 1 and sb[0]["punten"] == 25 and sb[0]["week_start"] == "2026-11-22"

    # A week later with nothing done in the finished week 22nd? No: move on two weeks.
    freeze(monkeypatch, date(2026, 12, 13))  # week of Dec 6 was missed
    data = ov(client)
    assert data["streak"]["huidig_weken"] == 0
    assert len(kinds(data, "streakbonus")) == 1  # earned bonus stays


def test_retroactive_entry_and_delete_recalculate_streak(client, monkeypatch):
    freeze(monkeypatch)
    _qualify(client, "2026-11-01")
    weigh(client, "michael", "2026-11-08")
    weigh(client, "rachel", "2026-11-08")
    add(client, "michael", "Judo", "2026-11-09")  # Rachel has no sport in week 8th -> gap
    _qualify(client, "2026-11-15")
    last = _qualify(client, "2026-11-22")
    data = ov(client)
    assert data["streak"]["huidig_weken"] == 2 and not kinds(data, "streakbonus")

    # Rachel forgot to log her walk of Nov 10: add it retroactively.
    fix = add(client, "rachel", "Wandelen (min. 30 min)", "2026-11-10")["invoer"]
    data = ov(client)
    assert data["streak"]["huidig_weken"] == 4
    assert [s["week_start"] for s in kinds(data, "streakbonus")] == ["2026-11-22"]

    # Delete it again: back to a broken streak, bonus gone.
    client.delete(f"/points/entries/{fix['id']}")
    data = ov(client)
    assert data["streak"]["huidig_weken"] == 2 and not kinds(data, "streakbonus")
    # Deleting this week's last sport: running week no longer counts, streak 1, not reset.
    client.delete(f"/points/entries/{last['id']}")
    data = ov(client)
    assert data["streak"]["huidig_weken"] == 1 and not data["streak"]["huidige_week_telt_al_mee"]


def test_rule_change_applies_from_this_week_only(client, monkeypatch):
    freeze(monkeypatch)
    weigh(client, "michael", "2026-11-15")
    rules = ov(client)["instellingen"]["regels"] | {"weigh_points": 8}
    r = client.put("/points/rules", json=rules)
    assert r.status_code == 200 and r.json()["geldig_vanaf"] == "2026-11-22"
    weigh(client, "michael", "2026-11-25")
    weigh(client, "rachel", "2026-11-01")  # retroactive, old week: old amount
    data = ov(client)
    assert sorted(i["punten"] for i in kinds(data, "wegen")) == [5, 5, 8]
    assert data["instellingen"]["regels"]["weigh_points"] == 8


# ---------------------------------------------------------------- import

def test_weekmenu_import_replaces_instead_of_adding(client, monkeypatch):
    freeze(monkeypatch)
    r = imp(client, [
        {"soort": "weekmenu", "persoon": "michael", "week_start": "2026-11-29", "dagen_volgens_plan": 6},
        {"soort": "weekmenu", "persoon": "rachel", "week_start": "2026-11-29", "dagen_volgens_plan": 5},
    ])
    assert r["ok"], r
    assert ov(client)["teamtotaal"] == 22
    r = imp(client, [{"soort": "weekmenu", "persoon": "michael", "week_start": "2026-11-29", "dagen_volgens_plan": 4}])
    assert r["ok"] and r["bijgewerkt"] and not r["aangemaakt"]
    data = ov(client, "2026-11-29")
    assert data["personen"]["michael"]["week"] == 8 and data["personen"]["rachel"]["week"] == 10
    assert len(kinds(data, "weekmenu")) == 2


def test_weekmenu_import_validation_all_or_nothing(client, monkeypatch):
    freeze(monkeypatch)
    r = imp(client, [
        {"soort": "weekmenu", "persoon": "michael", "week_start": "2026-11-22", "dagen_volgens_plan": 3},
        {"soort": "weekmenu", "persoon": "rachel", "week_start": "2026-11-22", "dagen_volgens_plan": 8},
        {"soort": "weekmenu", "persoon": "piet", "week_start": "2026-11-22", "dagen_volgens_plan": 1},
        {"soort": "Judo", "persoon": "michael", "datum": "2026-11-30"},
        {"soort": "Bruiloft-taak afgerond", "persoon": "michael", "datum": "2026-11-27"},
        {"soort": "Schaken", "persoon": "michael", "datum": "2026-11-27"},
    ])
    assert not r["ok"] and len(r["fouten"]) == 5
    assert ov(client)["teamtotaal"] == 0
    r = imp(client, [
        {"soort": "weekmenu", "persoon": "michael", "week_start": "2026-11-22", "dagen_volgens_plan": 3},
        {"soort": "weekmenu", "persoon": "michael", "week_start": "2026-11-24", "dagen_volgens_plan": 3},
    ])
    assert not r["ok"]  # same person + week twice in one import


def test_activity_import_matches_names_and_is_safe_to_retry(client, monkeypatch):
    freeze(monkeypatch)
    items = [
        {"soort": "fietsen", "persoon": "Rachel", "datum": "2026-11-26", "notitie": "naar werk"},
        {"soort": "Wandelen", "persoon": "michael", "datum": "2026-11-27"},
        {"soort": "Wandelen", "persoon": "michael", "datum": "2026-11-27"},
        {"soort": "Bruiloft-taak afgerond", "persoon": "rachel", "datum": "2026-11-27", "omschrijving": "DJ gebeld"},
        {"soort": "weekmenu", "persoon": "rachel", "week_start": "2026-11-22", "dagen_volgens_plan": 7},
    ]
    r = imp(client, items)
    assert r["ok"], r
    assert ov(client)["teamtotaal"] == 5 + 5 + 5 + 5 + 14
    r = imp(client, items)  # Claude retries the same import
    assert r["ok"] and len(r["bestaand"]) == 4
    data = ov(client)
    assert data["teamtotaal"] == 34
    fiets = next(i for i in kinds(data, "activiteit") if i["activiteit"].startswith("Fietsen"))
    assert fiets["bron"] == "import" and fiets["notitie"] == "naar werk" and fiets["verwijderbaar"]


def test_unknown_import_kind_lists_punten(client):
    r = client.post("/import/json/onzin", json={})
    assert r.status_code == 404 and "punten" in r.json()["detail"]


# ---------------------------------------------------------------- milestones

def test_milestone_unlocks_once_and_stays_unlocked(client, monkeypatch):
    freeze(monkeypatch)
    client.post("/points/milestones", json={"points": 20, "reward": "Samen uit eten"})
    e1 = add(client, "michael", "Judo", "2026-11-27")
    assert e1["nieuw_ontgrendeld"] == []
    e2 = add(client, "rachel", "Judo", "2026-11-27")
    assert [m["punten"] for m in e2["nieuw_ontgrendeld"]] == [20]
    data = ov(client)
    m = next(m for m in data["mijlpalen"] if m["punten"] == 20)
    assert m["ontgrendeld"] and not m["gezien_michael"]
    assert data["volgende_mijlpaal"]["punten"] == 250 and data["volgende_mijlpaal"]["nog_nodig"] == 230

    client.delete(f"/points/entries/{e2['invoer']['id']}")
    data = ov(client)
    assert data["teamtotaal"] == 10
    m = next(m for m in data["mijlpalen"] if m["punten"] == 20)
    assert m["ontgrendeld"] and [r["beloning"] for r in data["ontgrendelde_beloningen"]] == ["Samen uit eten"]
    assert data["volgende_mijlpaal"]["voortgang_procent"] == 0  # total under the last unlocked one

    # Reaching it again does not unlock it a second time.
    again = add(client, "rachel", "Judo", "2026-11-27")
    assert again["nieuw_ontgrendeld"] == []

    # Dismiss the celebration for Michael only; mark the reward done.
    client.post(f"/points/milestones/{m['id']}/seen", json={"person": "michael"})
    r = client.post(f"/points/milestones/{m['id']}/done", json={"done": True, "date": "2026-11-28"}).json()
    assert r["gedaan"] and r["gedaan_op"] == "2026-11-28" and r["gezien_michael"] and not r["gezien_rachel"]
    # Points of an unlocked milestone cannot change; the reward can.
    assert client.put(f"/points/milestones/{m['id']}", json={"points": 30, "reward": "x"}).status_code == 422
    assert client.put(f"/points/milestones/{m['id']}", json={"points": 20, "reward": "Bioscoop"}).status_code == 200


def test_locked_milestone_cannot_be_marked_done(client):
    m = ov(client)["mijlpalen"][0]
    assert client.post(f"/points/milestones/{m['id']}/done", json={"done": True}).status_code == 422


# ---------------------------------------------------------------- read-out

def test_export_contains_points_section(client, monkeypatch):
    freeze(monkeypatch)
    add(client, "michael", "Judo", "2026-11-24")
    weigh(client, "rachel", "2026-11-20")  # previous week
    exp = client.get("/export?week=2026-11-22").json()
    p = exp["punten"]
    assert p["teamtotaal"] == 15
    assert p["personen"]["michael"]["week"] == 10 and p["personen"]["rachel"]["vorige_week"] == 5
    assert {k["soort"] for k in p["per_soort"]} == {"Judo", "wegen"}
    assert p["volgende_mijlpaal"]["nog_nodig"] == 235
    assert "activiteiten" in p["instellingen"] and "regels" in p["instellingen"]
    assert {i["week_start"] for i in p["tijdlijn"]} <= {"2026-11-22", "2026-11-15"}
    direct = client.get("/points/overview?week=2026-11-22").json()
    assert direct["teamtotaal"] == 15 and direct["week"]["start"] == "2026-11-22"
