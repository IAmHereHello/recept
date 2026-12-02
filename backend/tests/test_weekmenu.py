import sqlite3

import app.database as database_module
from tests.conftest import make_recipe


def _db():
    conn = sqlite3.connect(database_module.DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


# ---------------------------------------------------------------- migration

def test_weekmenu_migration_keeps_old_plan_and_backs_up(tmp_path, monkeypatch):
    db_path = tmp_path / "receptapp.db"
    monkeypatch.setattr(database_module, "DB_PATH", db_path)
    database_module.init_db()

    # Turn it back into a pre-weekmenu database with some real data.
    conn = sqlite3.connect(db_path)
    for t in ["plan_slots", "plan_slot_sides", "preferences", "recipe_tags"]:
        conn.execute(f"DROP TABLE {t}")
    for c in ["kcal_per_portion", "protein_per_portion", "source_url"]:
        conn.execute(f"ALTER TABLE recipes DROP COLUMN {c}")
    conn.execute("INSERT INTO recipes (id, name) VALUES (1, 'Chili'), (2, 'Brood')")
    conn.execute("INSERT INTO meal_plan (week_start, day, recipe_id, locked) VALUES ('2026-01-05', 'wed', 1, 1)")
    conn.execute("INSERT INTO meal_plan (week_start, day, recipe_id, locked) VALUES ('2026-01-05', 'sun', 1, 0)")
    conn.execute("INSERT INTO meal_plan_sides (week_start, day, recipe_id) VALUES ('2026-01-05', 'wed', 2)")
    conn.execute("INSERT INTO cook_sessions (id, recipe_id, cooked_at, finished_at) VALUES (1, 1, '2026-01-07T18:00:00', '2026-01-07T18:00:00')")
    conn.execute("INSERT INTO ratings (cook_session_id, user, stars) VALUES (1, 'rachel', 4)")
    conn.commit()
    conn.close()

    database_module.init_db()

    backups = list((tmp_path / "backups").glob("receptapp-*voor-weekmenu*.db"))
    assert len(backups) == 1
    old = sqlite3.connect(backups[0])
    assert old.execute("SELECT COUNT(*) FROM meal_plan").fetchone()[0] == 2
    old.close()

    conn = sqlite3.connect(db_path)
    slots = conn.execute("SELECT date, slot, recipe_id, locked, portions_michael, portions_rachel FROM plan_slots ORDER BY date").fetchall()
    # wed of the Monday-week 2026-01-05 is 2026-01-07; its sun is 2026-01-11.
    assert slots == [("2026-01-07", "diner", 1, 1, 1.0, 1.0), ("2026-01-11", "diner", 1, 0, 1.0, 1.0)]
    assert conn.execute("SELECT date, slot, recipe_id FROM plan_slot_sides").fetchall() == [("2026-01-07", "diner", 2)]
    assert conn.execute("SELECT COUNT(*) FROM meal_plan").fetchone()[0] == 2  # old table untouched
    assert conn.execute("SELECT stars FROM ratings").fetchall() == [(4,)]
    niet_eten = [r[0] for r in conn.execute("SELECT text FROM preferences WHERE kind='niet_eten'")]
    assert "Geen spruitjes" in niet_eten and len(niet_eten) == 5
    conn.close()

    # Running again is a no-op: no second backup, no duplicated rows.
    database_module.init_db()
    assert len(list((tmp_path / "backups").glob("*.db"))) == 1
    conn = sqlite3.connect(db_path)
    assert conn.execute("SELECT COUNT(*) FROM plan_slots").fetchone()[0] == 2
    assert conn.execute("SELECT COUNT(*) FROM preferences").fetchone()[0] == 5
    conn.close()


def test_fresh_database_gets_no_backup(tmp_path, monkeypatch):
    monkeypatch.setattr(database_module, "DB_PATH", tmp_path / "new.db")
    database_module.init_db()
    assert not (tmp_path / "backups").exists()


# ---------------------------------------------------------------- recipe fields

def test_recipe_nutrition_source_and_tags_roundtrip(client):
    r = make_recipe(client, kcal_per_portion=520, protein_per_portion=34.5, portions=4,
                    source_url="https://example.com/x", tags=["Diner", "meal prep", "diner"])
    assert r["kcal_per_portion"] == 520
    assert r["protein_per_portion"] == 34.5
    assert r["source_url"] == "https://example.com/x"
    assert r["tags"] == ["diner", "meal-prep"]

    # An update without "tags" (e.g. an older client) leaves the tags alone.
    body = {k: r[k] for k in ["name", "kcal_per_portion", "protein_per_portion", "source_url", "portions"]}
    updated = client.put(f"/recipes/{r['id']}", json=body).json()
    assert updated["tags"] == ["diner", "meal-prep"]

    assert [x["id"] for x in client.get("/recipes/", params={"tag": "meal-prep"}).json()] == [r["id"]]
    assert client.get("/recipes/", params={"tag": "ontbijt"}).json() == []
    assert client.get("/recipes/tags").json()[:6] == ["ontbijt", "lunch", "diner", "snack", "meeneembaar-magnetron", "meal-prep"]


def test_old_recipe_without_new_fields_is_fine(client):
    r = make_recipe(client)
    assert r["kcal_per_portion"] is None and r["protein_per_portion"] is None and r["tags"] == []


# ---------------------------------------------------------------- planner slots

def test_slots_with_portions_per_person(client):
    oats = make_recipe(client, name="Overnight oats", tags=["ontbijt"])
    resp = client.put("/plan/2026-11-29/sun/ontbijt", json={"recipe_id": oats["id"], "portions_michael": 1, "portions_rachel": 0.75})
    assert resp.status_code == 200
    week = client.get("/plan/2026-12-02").json()  # any day of that week
    assert week["sun"]["date"] == "2026-11-29"
    slot = week["sun"]["ontbijt"]
    assert slot["recipe_name"] == "Overnight oats"
    assert slot["portions_michael"] == 1 and slot["portions_rachel"] == 0.75
    assert week["sun"]["diner"] is None

    assert client.put("/plan/2026-11-29/sun/brunch", json={"recipe_id": oats["id"]}).status_code == 404


def test_baking_allowed_as_snack_but_not_as_dinner(client):
    cake = make_recipe(client, name="Bananenbrood", is_baking=True)
    assert client.put("/plan/2026-11-29/mon/snack", json={"recipe_id": cake["id"]}).status_code == 200
    assert client.put("/plan/2026-11-29/mon/diner", json={"recipe_id": cake["id"]}).status_code == 400


def test_breakfast_only_recipe_not_suggested_for_dinner(client):
    make_recipe(client, name="Overnight oats", tags=["ontbijt"])
    dinner = make_recipe(client, name="Curry", tags=["diner", "meal-prep"])
    untagged = make_recipe(client, name="Stamppot")
    suggestions = client.post("/plan/suggest/2026-11-29").json()
    ids = {s["id"] for s in suggestions.values() if s}
    assert ids == {dinner["id"], untagged["id"]}


def test_grocery_counts_meal_prep_batches(client, monkeypatch):
    import app.routers.planner as planner_module
    from datetime import date
    monkeypatch.setattr(planner_module, "_today", lambda: date(2026, 11, 29))
    prep = make_recipe(client, name="Prep-curry", portions=4,
                       ingredients=[{"name": "Kip", "amount": "500", "unit": "g"}])
    for day in ["mon", "tue", "wed", "thu"]:
        client.put(f"/plan/2026-11-29/{day}/lunch", json={"recipe_id": prep["id"], "portions_michael": 1, "portions_rachel": 0})
    items = client.post("/plan/grocery", json={"week_start": "2026-11-29"}).json()["items"]
    assert items == [{"name": "Kip", "quantity": "500 g", "recipes": ["Prep-curry"]}]

    # A fifth portion needs a second batch.
    client.put("/plan/2026-11-29/fri/lunch", json={"recipe_id": prep["id"], "portions_michael": 1, "portions_rachel": 0})
    items = client.post("/plan/grocery", json={"week_start": "2026-11-29"}).json()["items"]
    assert items[0]["quantity"] == "1 kg"


# ---------------------------------------------------------------- import: recipes

RECIPE = {
    "titel": "Kip teriyaki met rijst",
    "porties": 4,
    "kcal_per_portie": 610,
    "eiwit_per_portie": 42,
    "tijd_min": 35,
    "tags": ["diner", "meal-prep", "meeneembaar-magnetron"],
    "bron_url": "https://example.com/teriyaki",
    "ingredienten": [
        {"naam": "kipdijfilet", "hoeveelheid": 600, "eenheid": "g"},
        {"naam": "zilvervliesrijst", "hoeveelheid": "300", "eenheid": "g"},
        {"naam": "sojasaus", "hoeveelheid": 4, "eenheid": "el"},
    ],
    "stappen": ["Kook de rijst.", {"tekst": "Marineer de kip.", "wachttijd_min": 15}],
}


def test_import_recipe_creates_everything(client):
    res = client.post("/import/json/recept", json=RECIPE).json()
    assert res["ok"] is True, res
    rid = res["items"][0]["id"]
    assert res["items"][0]["status"] == "aangemaakt"
    r = client.get(f"/recipes/{rid}").json()
    assert r["name"] == "Kip teriyaki met rijst"
    assert r["portions"] == 4 and r["kcal_per_portion"] == 610 and r["protein_per_portion"] == 42
    assert r["cook_time"] == 35
    assert r["tags"] == ["diner", "meal-prep", "meeneembaar-magnetron"]
    assert r["source_url"] == "https://example.com/teriyaki"
    assert [(i["name"], i["amount"], i["unit"]) for i in r["ingredients"]][0] == ("kipdijfilet", "600", "g")
    assert [s["description"] for s in r["steps"]] == ["Kook de rijst.", "Marineer de kip."]
    assert r["steps"][1]["wait_time_minutes"] == 15


def test_import_same_title_reuses_existing(client):
    first = client.post("/import/json/recept", json=RECIPE).json()
    again = client.post("/import/json/recept", json={**RECIPE, "titel": "  kip TERIYAKI met rijst "}).json()
    assert again["ok"] is True
    assert again["items"][0]["status"] == "bestaand"
    assert again["items"][0]["id"] == first["items"][0]["id"]
    assert len(client.get("/recipes/").json()) == 1


def test_import_fill_empty_fields_of_existing_only(client):
    old = make_recipe(client, name="Kip teriyaki met rijst", cook_time=50)
    res = client.post("/import/json/recept", json={**RECIPE, "aanvullen_als_bestaat": True}).json()
    assert res["ok"] and res["bijgewerkt"]
    r = client.get(f"/recipes/{old['id']}").json()
    assert r["kcal_per_portion"] == 610  # was empty -> filled
    assert r["cook_time"] == 50  # already set -> untouched
    assert "meal-prep" in r["tags"]


def test_import_error_creates_nothing(client):
    bad = {"recepten": [RECIPE, {"titel": "Zonder ingrediëntnaam", "ingredienten": [{"hoeveelheid": 2}], "kcal_per_portie": "veel"}]}
    res = client.post("/import/json/recept", json=bad).json()
    assert res["ok"] is False
    assert len(res["fouten"]) == 2
    assert client.get("/recipes/").json() == []


def test_import_unknown_field_warns(client):
    res = client.post("/import/json/recept", json={**RECIPE, "calorieen": 5}).json()
    assert res["ok"] is True
    assert any("calorieen" in w for w in res["waarschuwingen"])


# ---------------------------------------------------------------- import: week

def test_import_week_with_new_recipes_and_portions(client):
    oats = make_recipe(client, name="Overnight oats", tags=["ontbijt"])
    side = make_recipe(client, name="Komkommersalade", is_side_dish=True)
    week = {
        "week_start": "2026-11-29",
        "recepten": [RECIPE],
        "dagen": [
            {"datum": "2026-11-29",
             "ontbijt": {"recept": "Overnight oats", "michael": 1, "rachel": 0.75},
             "diner": {"recept": "Kip teriyaki met rijst", "michael": 1.5, "rachel": 1, "bijgerechten": ["Komkommersalade"]}},
            {"dag": "maandag", "lunch": {"recept": "kip teriyaki met rijst", "michael": 1, "rachel": 1}},
        ],
    }
    res = client.post("/import/json/planning", json=week).json()
    assert res["ok"] is True, res
    assert len(res["aangemaakt"]) == 4  # 1 recipe + 3 slots
    plan = client.get("/plan/2026-11-29").json()
    assert plan["sun"]["ontbijt"]["recipe_id"] == oats["id"]
    assert plan["sun"]["ontbijt"]["portions_rachel"] == 0.75
    assert plan["sun"]["diner"]["recipe_name"] == "Kip teriyaki met rijst"
    assert plan["sun"]["diner"]["sides"] == [{"recipe_id": side["id"], "recipe_name": "Komkommersalade"}]
    assert plan["mon"]["lunch"]["recipe_name"] == "Kip teriyaki met rijst"


def test_import_week_skips_locked_and_rejects_unknown(client):
    a = make_recipe(client, name="Chili")
    b = make_recipe(client, name="Pasta")
    client.put("/plan/2026-11-29/tue/diner", json={"recipe_id": a["id"], "locked": True})

    bad = {"week_start": "2026-11-29", "dagen": [{"datum": "2026-12-01", "diner": "Bestaat niet"}]}
    res = client.post("/import/json/planning", json=bad).json()
    assert res["ok"] is False and "Bestaat niet" in res["fouten"][0]

    outside = {"week_start": "2026-11-29", "dagen": [{"datum": "2026-12-06", "diner": "Pasta"}]}
    assert client.post("/import/json/planning", json=outside).json()["ok"] is False

    good = {"week_start": "2026-11-29", "dagen": [
        {"datum": "2026-12-01", "diner": "Pasta"},
        {"datum": "2026-12-02", "diner": "Pasta"},
    ]}
    res = client.post("/import/json/planning", json=good).json()
    assert res["ok"] is True
    assert len(res["overgeslagen"]) == 1
    plan = client.get("/plan/2026-11-29").json()
    assert plan["tue"]["diner"]["recipe_id"] == a["id"]  # locked, untouched
    assert plan["wed"]["diner"]["recipe_id"] == b["id"]


def test_import_week_side_dish_cannot_be_dinner(client):
    make_recipe(client, name="Focaccia", is_side_dish=True)
    res = client.post("/import/json/planning", json={"dagen": [{"datum": "2026-11-30", "diner": "Focaccia"}]}).json()
    assert res["ok"] is False


# ---------------------------------------------------------------- import: ratings

def test_import_ratings_creates_session_and_updates_existing(client):
    r = make_recipe(client, name="Chili")
    res = client.post("/import/json/beoordelingen", json={"beoordelingen": [
        {"recept": "chili", "datum": "2026-11-24", "michael": 4, "rachel": 3.5},
    ]}).json()
    assert res["ok"] is True, res
    sessions = client.get(f"/sessions/recipe/{r['id']}").json()
    assert len(sessions) == 1
    assert {x["user"]: x["stars"] for x in sessions[0]["ratings"]} == {"michael": 4, "rachel": 3.5}
    # Nobody gets a review pop-up for it any more.
    assert client.get("/sessions/pending/michael").json() == []
    assert client.get("/sessions/pending/rachel").json() == []

    res = client.post("/import/json/beoordelingen", json={"beoordelingen": [
        {"recept": "Chili", "datum": "2026-11-24", "rachel": 4.5},
    ]}).json()
    assert res["ok"] and res["bijgewerkt"]
    sessions = client.get(f"/sessions/recipe/{r['id']}").json()
    assert len(sessions) == 1
    assert {x["user"]: x["stars"] for x in sessions[0]["ratings"]} == {"michael": 4, "rachel": 4.5}


def test_import_ratings_validates(client):
    make_recipe(client, name="Chili")
    res = client.post("/import/json/beoordelingen", json={"beoordelingen": [
        {"recept": "Chili", "datum": "2026-11-24", "michael": 4.3},
        {"recept": "Onbekend", "datum": "2026-11-24", "michael": 4},
        {"recept": "Chili", "datum": "gisteren", "rachel": 3},
    ]}).json()
    assert res["ok"] is False and len(res["fouten"]) == 3


# ---------------------------------------------------------------- preferences

def test_preferences_crud_and_import(client):
    prefs = client.get("/preferences/").json()
    assert len(prefs["niet_eten"]) == 5 and prefs["geleerd"] == []

    created = client.post("/preferences/", json={"kind": "geleerd", "text": "Rachel: vindt koriander te overheersend", "who": "rachel"}).json()
    assert created["noted_on"]
    res = client.post("/import/json/voorkeuren", json={"voorkeuren": [
        {"soort": "geleerd", "tekst": "rachel: vindt koriander te overheersend", "wie": "rachel"},
        {"soort": "geleerd", "tekst": "Michael: wil meer peulvruchten", "wie": "michael", "datum": "2026-11-28"},
    ]}).json()
    assert res["ok"] and len(res["bestaand"]) == 1 and len(res["aangemaakt"]) == 1

    client.delete(f"/preferences/{created['id']}")
    assert len(client.get("/preferences/").json()["geleerd"]) == 1


# ---------------------------------------------------------------- export

def test_export_has_ratings_per_person_and_last_week(client):
    chili = make_recipe(client, name="Chili", kcal_per_portion=500, protein_per_portion=30, tags=["diner"])
    client.put("/plan/2026-11-22/tue/diner", json={"recipe_id": chili["id"], "portions_michael": 1.5, "portions_rachel": 1})
    client.post("/import/json/beoordelingen", json={"beoordelingen": [
        {"recept": "Chili", "datum": "2026-11-24", "michael": 4, "rachel": 3},
    ]})

    data = client.get("/export", params={"week": "2026-11-30"}).json()
    assert data["week"]["week_start"] == "2026-11-29"
    assert data["vorige_week"]["week_start"] == "2026-11-22"
    tue = data["vorige_week"]["dagen"][2]
    assert tue["dag"] == "dinsdag"
    assert tue["diner"]["recept"] == "Chili"
    assert tue["diner"]["kcal_michael"] == 750 and tue["diner"]["kcal_rachel"] == 500
    assert data["vorige_week"]["gegeten_en_beoordeeld"] == [
        {"datum": "2026-11-24", "recept": "Chili", "recept_id": chili["id"], "michael": 4, "rachel": 3}
    ]
    rec = data["recepten"][0]
    assert rec["beoordeling"]["michael"] == 4 and rec["beoordeling"]["rachel"] == 3
    assert rec["tags"] == ["diner"] and rec["kcal_per_portie"] == 500
    assert len(data["voorkeuren"]["niet_eten"]) == 5


def test_import_keeps_step_tags_and_warns_on_unknown(client):
    raw = {**RECIPE, "titel": "Tags", "ingredienten": [{"naam": "Rode ui", "hoeveelheid": 1, "eenheid": "stuks"}],
           "stappen": ["Fruit de @[rode ui] en @[suiker|10 g]."]}
    res = client.post("/import/json/recept", json=raw).json()
    assert res["ok"] is True, res
    r = client.get(f"/recipes/{res['items'][0]['id']}").json()
    assert r["steps"][0]["description"] == "Fruit de @[rode ui] en @[suiker|10 g]."
    warnings = " ".join(res.get("waarschuwingen", []))
    assert "suiker" in warnings and "rode ui" not in warnings
