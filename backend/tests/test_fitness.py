import sqlite3
from datetime import date

import app.database as database_module
import app.routers.fitness as fitness_module
import app.routers.points as points_module
import app.routers.weight as weight_module

TODAY = date(2026, 12, 2)  # a Wednesday; week 2026-11-29 .. 2026-12-05


def freeze(monkeypatch, d=TODAY):
    monkeypatch.setattr(fitness_module, "_today", lambda: d)
    monkeypatch.setattr(points_module, "_today", lambda: d)
    monkeypatch.setattr(weight_module, "_today", lambda: d)


def schema(person="rachel", name="Schema december", **extra):
    return {
        "persoon": person, "naam": name, "startdatum": "2026-12-01",
        "workouts": [
            {"code": "A", "naam": "Hele lichaam A", "onderdelen": [
                {"soort": "cardio", "naam": "Fiets", "minuten": 10, "rol": "warming-up"},
                {"soort": "kracht", "naam": "Leg press", "uitleg": "Voeten op heupbreedte", "video": "https://x.nl/lp",
                 "sets": 3, "herhalingen": "10-12", "gewicht": 40, "rust": 90,
                 "alternatieven": [{"naam": "Goblet squat", "uitleg": "...", "video": "https://x.nl/gs", "gewicht": 8}]},
                {"soort": "kracht", "naam": "Push-up", "sets": 1, "herhalingen": 10},
            ]},
            {"code": "B", "naam": "Hele lichaam B", "onderdelen": [
                {"soort": "kracht", "naam": "Lat pulldown", "sets": 2, "herhalingen": "8-12", "gewicht": 30},
            ]},
            {"code": "C", "onderdelen": [
                {"soort": "kracht", "naam": "Bankdrukken", "sets": 2, "herhalingen": 8, "gewicht": 20},
                {"soort": "cardio", "naam": "Crosstrainer", "minuten": 15, "rol": "afsluiter", "afstand": 2.5},
            ]},
        ],
        **extra,
    }


def imp(client, kind, payload):
    return client.post(f"/import/json/{kind}", json=payload).json()


def summary(client, person="rachel"):
    return next(p for p in client.get("/fitness/overzicht").json()["personen"] if p["persoon"] == person)


def start(client, person="rachel", **extra):
    resp = client.post("/fitness/sessies", json={"persoon": person, **extra})
    assert resp.status_code == 201, resp.text
    return resp.json()


def kracht(session, name):
    return next(p for p in session["onderdelen"] if p["gepland"] == name)


def tick(client, session, n=None, **values):
    """Tick the first n strength sets (all when n is None), optionally changing values."""
    sets = [st for p in session["onderdelen"] if p["soort"] == "kracht" for st in p["sets"]]
    for st in sets[:n] if n is not None else sets:
        resp = client.put(f"/fitness/sets/{st['id']}", json={"afgevinkt": True, **values})
        assert resp.status_code == 200, resp.text


def finish(client, session, force=False):
    resp = client.post(f"/fitness/sessies/{session['id']}/afronden", json={"toch_opslaan": force})
    assert resp.status_code == 200, resp.text
    return resp.json()


def do_workout(client, person="rachel", n=None, **values):
    s = start(client, person)
    tick(client, s, n, **values)
    return s, finish(client, s, force=True)


def sport_entries(client, person="rachel"):
    data = client.get("/points/overview?tijdlijn=alles").json()
    return [i for i in data["tijdlijn"] if i["soort"] == "activiteit" and i["persoon"] == person
            and i["activiteit"] == "Sportschool"]


# ---------------------------------------------------------------- migration & import

def test_migration_backup_and_seeded_preferences(client, tmp_path):
    prefs = client.get("/fitness/voorkeuren").json()
    assert [p["tekst"] for p in prefs["fijn"]] == ["Michael: vindt dumbbells fijn"]
    assert prefs["liever_niet"][0]["tekst"].startswith("Michael: liever de Smith machine")
    assert prefs["fijn"][0]["wie"] == "michael"


def test_backup_made_before_fitness_migration(tmp_path, monkeypatch):
    db = tmp_path / "old.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE recipes (id INTEGER PRIMARY KEY, name TEXT NOT NULL)")
    conn.execute("INSERT INTO recipes (name) VALUES ('Bestaand')")
    conn.commit()
    conn.close()
    monkeypatch.setattr(database_module, "DB_PATH", db)
    database_module.init_db()
    backups = list((tmp_path / "backups").glob("*voor-fitness*.db"))
    assert len(backups) == 1
    conn = sqlite3.connect(db)
    assert conn.execute("SELECT name FROM recipes").fetchone()[0] == "Bestaand"
    assert conn.execute("SELECT COUNT(*) FROM fit_preferences").fetchone()[0] == 2
    conn.close()
    database_module.init_db()  # second start: nothing pending, no new backup
    assert len(list((tmp_path / "backups").glob("*.db"))) == 1


def test_import_schema_full(client, monkeypatch):
    freeze(monkeypatch)
    res = imp(client, "schema", schema())
    assert res["ok"], res
    s = client.get("/fitness/schema/rachel").json()["schema"]
    assert s["naam"] == "Schema december" and s["startdatum"] == "2026-12-01" and s["actief"]
    assert [w["code"] for w in s["workouts"]] == ["A", "B", "C"]
    lp = s["workouts"][0]["onderdelen"][1]
    assert lp["herhalingen"] == "10-12" and lp["gewicht"] == 40 and lp["rust"] == 90
    assert lp["alternatieven"][0]["naam"] == "Goblet squat" and lp["alternatieven"][0]["gewicht"] == 8
    pu = s["workouts"][0]["onderdelen"][2]
    assert pu["gewicht"] is None and pu["rust"] == 90 and pu["herhalingen"] == "10"
    assert s["workouts"][2]["onderdelen"][1] == {
        "id": s["workouts"][2]["onderdelen"][1]["id"], "soort": "cardio", "naam": "Crosstrainer",
        "minuten": 15, "rol": "afsluiter", "afstand": 2.5}
    assert client.get("/fitness/schema/michael").json()["schema"] is None


def test_import_schema_all_or_nothing(client):
    bad = schema()
    bad["workouts"][1]["onderdelen"][0]["herhalingen"] = "12-8"
    bad["workouts"][2]["onderdelen"][1]["rol"] = "midden"
    bad["workouts"][0]["onderdelen"][1]["alternatieven"] *= 3
    res = imp(client, "schema", bad)
    assert not res["ok"] and len(res["fouten"]) == 3
    assert client.get("/fitness/schema/rachel").json()["schema"] is None


def test_new_schema_deactivates_old_and_keeps_log(client, monkeypatch):
    freeze(monkeypatch)
    imp(client, "schema", schema())
    _, done = do_workout(client)
    res = imp(client, "schema", schema(name="Schema januari"))
    assert res["ok"] and any("inactief" in t for t in res["overgeslagen"])
    assert summary(client)["schema"]["naam"] == "Schema januari"
    assert summary(client)["volgende"]["code"] == "A"  # new schema starts at A
    hist = client.get("/fitness/geschiedenis/rachel").json()["workouts"]
    assert len(hist) == 1 and hist[0]["schema"] == "Schema december"
    assert client.get(f"/fitness/sessies/{done['sessie']['id']}").json()["onderdelen"]


def test_reimport_same_schema(client, monkeypatch):
    freeze(monkeypatch)
    imp(client, "schema", schema())
    res = imp(client, "schema", schema())  # retry before training: replaced
    assert res["ok"] and res["bijgewerkt"]
    do_workout(client)
    res = imp(client, "schema", schema())  # after training: must use bijwerken
    assert not res["ok"] and "bijwerken" in res["fouten"][0]


# ---------------------------------------------------------------- rotation & done rule

def test_rotation_next_workout(client, monkeypatch):
    freeze(monkeypatch)
    imp(client, "schema", schema())
    assert summary(client)["volgende"]["code"] == "A"
    do_workout(client)
    assert summary(client)["volgende"]["code"] == "B"
    do_workout(client)
    assert summary(client)["volgende"]["code"] == "C"
    do_workout(client)
    assert summary(client)["volgende"]["code"] == "A"  # wraps around


def test_not_finished_does_not_move_queue(client, monkeypatch):
    freeze(monkeypatch)
    imp(client, "schema", schema())
    _, res = do_workout(client, n=1)  # 1 of 4 sets
    assert res["sessie"]["status"] == "niet_afgemaakt"
    assert summary(client)["volgende"]["code"] == "A"


def test_choosing_other_workout_moves_queue_after_it(client, monkeypatch):
    freeze(monkeypatch)
    imp(client, "schema", schema())
    c = next(w for w in summary(client)["schema"]["workouts"] if w["code"] == "C")
    s = start(client, workout_id=c["id"])
    assert s["workout"]["code"] == "C"
    tick(client, s)
    finish(client, s)
    assert summary(client)["volgende"]["code"] == "A"


def test_done_from_half_of_sets(client, monkeypatch):
    freeze(monkeypatch)
    imp(client, "schema", schema())
    s = start(client)  # workout A: 3 + 1 = 4 strength sets
    assert s["sets_totaal"] == 4 and s["gedaan_vanaf"] == 2
    tick(client, s, 1)
    ask = finish(client, s)
    assert ask["bevestigen"] and ask["sets_afgevinkt"] == 1 and ask["nodig"] == 2
    assert client.get(f"/fitness/sessies/{s['id']}").json()["status"] == "bezig"  # nothing changed
    tick(client, s, 2)
    res = finish(client, s)
    assert not res["bevestigen"] and res["sessie"]["status"] == "gedaan"


def test_only_one_open_workout_and_resume(client, monkeypatch):
    freeze(monkeypatch)
    imp(client, "schema", schema())
    s = start(client)
    again = start(client)
    assert again["id"] == s["id"] and again["al_bezig"]
    assert summary(client)["lopend"]["code"] == "A"
    home = client.get("/home").json()
    rachel = next(p for p in home["fitness"]["personen"] if p["persoon"] == "rachel")
    assert rachel["workout"]["lopend"] == {"id": s["id"], "code": "A"}
    assert rachel["workout"]["volgende"]["code"] == "A"


def test_no_schema(client):
    assert summary(client, "michael")["schema"] is None
    resp = client.post("/fitness/sessies", json={"persoon": "michael"})
    assert resp.status_code == 422


def test_closed_workout_cannot_be_edited(client, monkeypatch):
    freeze(monkeypatch)
    imp(client, "schema", schema())
    s, _ = do_workout(client)
    st = kracht(s, "Leg press")["sets"][0]
    assert client.put(f"/fitness/sets/{st['id']}", json={"gewicht": 50}).status_code == 409
    # the thumb can still be given afterwards
    resp = client.put(f"/fitness/onderdelen/{kracht(s, 'Leg press')['id']}", json={"duim": "omhoog"})
    assert resp.status_code == 200 and resp.json()["duim"] == "omhoog"


def test_weight_rounds_to_half_kg(client, monkeypatch):
    freeze(monkeypatch)
    imp(client, "schema", schema())
    s = start(client)
    st = kracht(s, "Leg press")["sets"][0]
    assert client.put(f"/fitness/sets/{st['id']}", json={"gewicht": 42.3}).json()["gewicht"] == 42.5
    assert client.put(f"/fitness/sets/{st['id']}", json={"gewicht": -1}).status_code == 422


# ---------------------------------------------------------------- points

def test_points_entry_once_per_day(client, monkeypatch):
    freeze(monkeypatch)
    imp(client, "schema", schema())
    _, res = do_workout(client)
    assert res["punten"]["toegevoegd"]
    entries = sport_entries(client)
    assert len(entries) == 1
    assert entries[0]["datum"] == "2026-12-02" and entries[0]["notitie"] == "Workout A, Schema december"
    _, res2 = do_workout(client)  # second workout same day
    assert not res2["punten"]["toegevoegd"]
    assert len(sport_entries(client)) == 1


def test_points_skipped_when_entered_by_hand(client, monkeypatch):
    freeze(monkeypatch)
    imp(client, "schema", schema())
    imp(client, "punten", {"punten": [{"soort": "Sportschool", "persoon": "rachel", "datum": "2026-12-02"}]})
    _, res = do_workout(client)
    assert not res["punten"]["toegevoegd"] and res["sessie"]["punten_invoer_id"] is None
    assert len(sport_entries(client)) == 1


def test_not_finished_gives_no_points(client, monkeypatch):
    freeze(monkeypatch)
    imp(client, "schema", schema())
    do_workout(client, n=0)
    assert sport_entries(client) == []


def test_points_count_for_weekbonus(client, monkeypatch):
    freeze(monkeypatch)
    for p in ("michael", "rachel"):
        imp(client, "schema", schema(person=p))
    for d in (date(2026, 11, 30), date(2026, 12, 2)):
        freeze(monkeypatch, d)
        do_workout(client, "michael")
        do_workout(client, "rachel")
    ov = client.get("/points/overview?week=2026-11-29").json()
    assert ov["week"]["weekbonus_behaald"]


def test_delete_workout_removes_only_its_own_points(client, monkeypatch):
    freeze(monkeypatch)
    imp(client, "schema", schema())
    _, first = do_workout(client)
    _, second = do_workout(client)
    assert first["sessie"]["punten_invoer_id"] and not second["sessie"]["punten_invoer_id"]
    # deleting the one without points keeps the entry
    assert client.delete(f"/fitness/sessies/{second['sessie']['id']}").status_code == 204
    assert len(sport_entries(client)) == 1
    # deleting the one with points removes it
    client.delete(f"/fitness/sessies/{first['sessie']['id']}")
    assert sport_entries(client) == []
    assert client.get("/fitness/geschiedenis/rachel").json()["workouts"] == []


def test_delete_workout_hands_points_to_other_done_workout(client, monkeypatch):
    freeze(monkeypatch)
    imp(client, "schema", schema())
    _, first = do_workout(client)
    _, second = do_workout(client)
    client.delete(f"/fitness/sessies/{first['sessie']['id']}")
    assert len(sport_entries(client)) == 1
    assert client.get(f"/fitness/sessies/{second['sessie']['id']}").json()["punten_invoer_id"]


def test_delete_never_touches_manual_entry(client, monkeypatch):
    freeze(monkeypatch)
    imp(client, "schema", schema())
    imp(client, "punten", {"punten": [{"soort": "Sportschool", "persoon": "rachel", "datum": "2026-12-02"}]})
    _, res = do_workout(client)
    client.delete(f"/fitness/sessies/{res['sessie']['id']}")
    assert len(sport_entries(client)) == 1


# ---------------------------------------------------------------- previous values

def test_prefill_from_start_then_previous(client, monkeypatch):
    freeze(monkeypatch)
    imp(client, "schema", schema())
    s = start(client)
    lp = kracht(s, "Leg press")
    assert [(x["gewicht"], x["herhalingen"]) for x in lp["sets"]] == [(40, 12)] * 3  # start weight, top of range
    sets = lp["sets"]
    client.put(f"/fitness/sets/{sets[0]['id']}", json={"gewicht": 45, "herhalingen": 12, "afgevinkt": True})
    client.put(f"/fitness/sets/{sets[1]['id']}", json={"gewicht": 45, "herhalingen": 10, "afgevinkt": True})
    client.put(f"/fitness/sets/{sets[2]['id']}", json={"gewicht": 50, "herhalingen": 8})  # not ticked: ignored
    tick(client, {"onderdelen": [kracht(s, "Push-up")]})
    finish(client, s, force=True)
    # B and C in between do not matter: previous values are per exercise
    do_workout(client)
    do_workout(client)
    s2 = start(client)
    assert s2["workout"]["code"] == "A"
    assert [(x["gewicht"], x["herhalingen"]) for x in kracht(s2, "Leg press")["sets"]] == [(45, 12), (45, 10), (45, 10)]
    assert [(x["gewicht"], x["herhalingen"]) for x in kracht(s2, "Push-up")["sets"]] == [(None, 10)]


def test_prefill_alternative_has_own_history(client, monkeypatch):
    freeze(monkeypatch)
    imp(client, "schema", schema())
    s = start(client)
    lp = kracht(s, "Leg press")
    goblet = next(k for k in lp["keuzes"] if k["naam"] == "Goblet squat")
    sw = client.post(f"/fitness/onderdelen/{lp['id']}/wissel", json={"alternatief_id": goblet["alternatief_id"]}).json()
    lp = kracht(sw, "Leg press")
    assert lp["naam"] == "Goblet squat" and lp["gewisseld"] and lp["uitleg"] == "..."
    assert [x["gewicht"] for x in lp["sets"]] == [8, 8, 8]  # alternative's own start weight
    for st in lp["sets"]:
        client.put(f"/fitness/sets/{st['id']}", json={"gewicht": 10, "herhalingen": 11, "afgevinkt": True})
    finish(client, s, force=True)
    do_workout(client)
    do_workout(client)
    s2 = start(client)
    lp2 = kracht(s2, "Leg press")
    assert lp2["naam"] == "Leg press" and [x["gewicht"] for x in lp2["sets"]] == [40, 40, 40]  # leg press untouched
    sw2 = client.post(f"/fitness/onderdelen/{lp2['id']}/wissel", json={"alternatief_id": goblet["alternatief_id"]}).json()
    assert [(x["gewicht"], x["herhalingen"]) for x in kracht(sw2, "Leg press")["sets"]] == [(10, 11)] * 3
    back = client.post(f"/fitness/onderdelen/{lp2['id']}/wissel", json={"alternatief_id": None}).json()
    assert [x["gewicht"] for x in kracht(back, "Leg press")["sets"]] == [40, 40, 40]


def test_prefill_survives_new_schema_with_same_exercise(client, monkeypatch):
    freeze(monkeypatch)
    imp(client, "schema", schema())
    do_workout(client, gewicht=47.5, herhalingen=11)
    imp(client, "schema", schema(name="Schema januari"))
    s = start(client)
    assert kracht(s, "Leg press")["sets"][0]["gewicht"] == 47.5


def test_previous_values_are_per_person(client, monkeypatch):
    freeze(monkeypatch)
    imp(client, "schema", schema("rachel"))
    imp(client, "schema", schema("michael"))
    do_workout(client, "michael", gewicht=100, herhalingen=10)
    s = start(client, "rachel")
    assert kracht(s, "Leg press")["sets"][0]["gewicht"] == 40


# ---------------------------------------------------------------- update import

def test_update_keeps_log_and_changes_fields(client, monkeypatch):
    freeze(monkeypatch)
    imp(client, "schema", schema())
    first, _ = do_workout(client, gewicht=45, herhalingen=12)
    res = imp(client, "schema", {
        "persoon": "rachel", "bijwerken": True,
        "workouts": [
            {"code": "A", "onderdelen": [
                {"naam": "leg press", "gewicht": 50, "herhalingen": "8-10"},
                {"naam": "Push-up", "vervangen_door": {"soort": "kracht", "naam": "Dumbbell press", "sets": 3,
                                                        "herhalingen": "8-12", "gewicht": 10}},
                {"naam": "Fiets", "minuten": 8},
                {"nieuw": True, "soort": "kracht", "naam": "Plank", "sets": 2, "herhalingen": 30, "positie": 2},
            ]},
            {"code": "C", "onderdelen": [{"naam": "Crosstrainer", "verwijderen": True}]},
        ],
    })
    assert res["ok"], res
    s = client.get("/fitness/schema/rachel").json()["schema"]
    a = s["workouts"][0]["onderdelen"]
    assert [p["naam"] for p in a] == ["Fiets", "Plank", "Leg press", "Dumbbell press"]
    assert a[0]["minuten"] == 8
    assert a[2]["gewicht"] == 50 and a[2]["herhalingen"] == "8-10"
    assert a[2]["alternatieven"][0]["naam"] == "Goblet squat"  # untouched
    assert [p["naam"] for p in s["workouts"][2]["onderdelen"]] == ["Bankdrukken"]
    # log intact
    hist = client.get("/fitness/geschiedenis/rachel").json()
    assert len(hist["workouts"]) == 1
    old = client.get(f"/fitness/sessies/{first['id']}").json()
    assert [p["naam"] for p in old["onderdelen"]] == ["Fiets", "Leg press", "Push-up"]
    assert kracht(old, "Leg press")["sets"][0]["gewicht"] == 45
    # the start weight was changed after the last time: start from the new numbers
    do_workout(client)
    do_workout(client)
    s2 = start(client)
    assert [(x["gewicht"], x["herhalingen"]) for x in kracht(s2, "Leg press")["sets"]] == [(50, 10)] * 3


def test_update_without_weight_change_keeps_previous_values(client, monkeypatch):
    freeze(monkeypatch)
    imp(client, "schema", schema())
    do_workout(client, gewicht=45, herhalingen=12)
    res = imp(client, "schema", {"persoon": "rachel", "bijwerken": True, "workouts": [
        {"code": "A", "onderdelen": [{"naam": "Leg press", "uitleg": "Nieuwe uitleg", "rust": 120}]}]})
    assert res["ok"], res
    do_workout(client)
    do_workout(client)
    s = start(client)
    lp = kracht(s, "Leg press")
    assert lp["sets"][0]["gewicht"] == 45 and lp["rust"] == 120 and lp["uitleg"] == "Nieuwe uitleg"


def test_update_errors_change_nothing(client, monkeypatch):
    freeze(monkeypatch)
    imp(client, "schema", schema())
    res = imp(client, "schema", {"persoon": "rachel", "bijwerken": True, "workouts": [
        {"code": "A", "onderdelen": [{"naam": "Leg press", "gewicht": 60}, {"naam": "Squat", "gewicht": 50}]},
        {"code": "Z", "onderdelen": []}]})
    assert not res["ok"] and len(res["fouten"]) == 2
    s = client.get("/fitness/schema/rachel").json()["schema"]
    assert s["workouts"][0]["onderdelen"][1]["gewicht"] == 40


def test_update_needs_active_schema_and_right_name(client, monkeypatch):
    freeze(monkeypatch)
    res = imp(client, "schema", {"persoon": "michael", "bijwerken": True, "workouts": []})
    assert not res["ok"]
    imp(client, "schema", schema())
    res = imp(client, "schema", {"persoon": "rachel", "naam": "Ander schema", "bijwerken": True,
                                 "workouts": [{"code": "A", "onderdelen": [{"naam": "Leg press", "gewicht": 1}]}]})
    assert not res["ok"]


def test_update_during_open_workout_keeps_its_copy(client, monkeypatch):
    freeze(monkeypatch)
    imp(client, "schema", schema())
    s = start(client)
    imp(client, "schema", {"persoon": "rachel", "bijwerken": True, "workouts": [
        {"code": "A", "onderdelen": [{"naam": "Push-up", "verwijderen": True}]}]})
    live = client.get(f"/fitness/sessies/{s['id']}").json()
    assert [p["naam"] for p in live["onderdelen"]] == ["Fiets", "Leg press", "Push-up"]
    tick(client, live)
    assert finish(client, live)["sessie"]["status"] == "gedaan"


# ---------------------------------------------------------------- history & exercise detail

def test_history_and_exercise_detail(client, monkeypatch):
    freeze(monkeypatch)
    imp(client, "schema", schema())
    s = start(client)
    sets = kracht(s, "Leg press")["sets"]
    for st, (w, r) in zip(sets, [(40, 12), (45, 10), (45, 11)]):
        client.put(f"/fitness/sets/{st['id']}", json={"gewicht": w, "herhalingen": r, "afgevinkt": True})
    finish(client, s)
    hist = client.get("/fitness/geschiedenis/rachel").json()
    assert hist["workouts"][0]["sets_afgevinkt"] == 3 and hist["workouts"][0]["sets_totaal"] == 4
    assert hist["workouts"][0]["status"] == "gedaan" and hist["workouts"][0]["duur_min"] is not None
    assert "Leg press" in hist["oefeningen"]
    det = client.get("/fitness/oefening/rachel", params={"naam": "Leg press"}).json()
    assert det["keren"][0]["sets"] == [{"gewicht": 40, "herhalingen": 12}, {"gewicht": 45, "herhalingen": 10},
                                       {"gewicht": 45, "herhalingen": 11}]
    assert det["beste_set"]["gewicht"] == 45 and det["beste_set"]["herhalingen"] == 11


def test_cardio_logging(client, monkeypatch):
    freeze(monkeypatch)
    imp(client, "schema", schema())
    s = start(client)
    fiets = s["onderdelen"][0]
    assert fiets["soort"] == "cardio" and fiets["minuten"] == 10 and fiets["rol"] == "warming-up"
    r = client.put(f"/fitness/onderdelen/{fiets['id']}", json={"minuten": 12, "afstand": "4,2", "afgevinkt": True})
    assert r.json() == {"id": fiets["id"], "minuten": 12, "afstand": 4.2, "afgevinkt": True, "duim": None}


# ---------------------------------------------------------------- preferences

def test_preferences_crud_and_import(client):
    r = client.post("/fitness/voorkeuren", json={"soort": "fijn", "tekst": "Rachel: kabelstation", "wie": "rachel"})
    assert r.status_code == 201
    pid = r.json()["id"]
    client.put(f"/fitness/voorkeuren/{pid}", json={"soort": "liever_niet"})
    assert client.get("/fitness/voorkeuren").json()["liever_niet"][-1]["tekst"] == "Rachel: kabelstation"
    res = imp(client, "oefenvoorkeuren", {"voorkeuren": [
        {"soort": "fijn", "tekst": "michael: vindt dumbbells fijn", "wie": "michael"},
        {"soort": "liever_niet", "tekst": "Rachel: geen burpees", "wie": "rachel"},
        {"soort": "fijn", "tekst": "Rachel: geen burpees", "wie": "rachel"},
    ]})
    assert res["ok"] and len(res["aangemaakt"]) == 1 and len(res["bestaand"]) == 2
    res = imp(client, "oefenvoorkeuren", {"voorkeuren": [{"soort": "fijn", "tekst": "x", "wie": "beiden"}]})
    assert not res["ok"]
    client.delete(f"/fitness/voorkeuren/{pid}")
    assert all(p["id"] != pid for p in client.get("/fitness/voorkeuren").json()["liever_niet"])


# ---------------------------------------------------------------- export

def test_export_fitness(client, monkeypatch):
    freeze(monkeypatch)
    imp(client, "schema", schema())
    s = start(client)
    lp = kracht(s, "Leg press")
    goblet = lp["keuzes"][1]["alternatief_id"]
    client.post(f"/fitness/onderdelen/{lp['id']}/wissel", json={"alternatief_id": goblet})
    s = client.get(f"/fitness/sessies/{s['id']}").json()
    tick(client, s)
    client.put(f"/fitness/onderdelen/{s['onderdelen'][0]['id']}", json={"afgevinkt": True, "afstand": 3})
    finish(client, s)
    client.put(f"/fitness/onderdelen/{lp['id']}", json={"duim": "omlaag"})
    old = date(2026, 10, 1)  # older than 5 weeks: left out
    freeze(monkeypatch, old)
    do_workout(client)
    freeze(monkeypatch)
    ex = client.get("/export?week=2026-11-29").json()
    assert "punten" in ex and "boodschappen" in ex  # existing parts unchanged
    f = ex["fitness"]
    r = f["personen"]["rachel"]
    assert r["actief_schema"]["naam"] == "Schema december"
    assert r["volgende_workout"] == {"code": "C", "naam": None}
    assert len(r["workouts"]) == 1
    w = r["workouts"][0]
    assert w["workout"] == "A" and w["status"] == "gedaan" and w["telt_voor_punten"]
    gs = next(p for p in w["onderdelen"] if p["soort"] == "kracht" and p["gepland"] == "Leg press")
    assert gs["gedaan_als"] == "Goblet squat" and gs["gewisseld"] and gs["duim"] == "omlaag"
    assert gs["sets"][0] == {"set": 1, "gewicht": 8, "herhalingen": 12, "afgevinkt": True}
    cardio = w["onderdelen"][0]
    assert cardio["soort"] == "cardio" and cardio["afgevinkt"] and cardio["afstand"] == 3
    assert f["personen"]["michael"]["actief_schema"] is None
    assert f["oefenvoorkeuren"]["fijn"][0]["wie"] == "michael"
    assert f["van"] == "2026-11-01" and f["tot"] == "2026-12-05"
