"""The JSON import API (POST /import/json/{soort}, what the Importeren pages
and the Claude skills call): every soort, the planning list format with
per-person entries, and the vriezervoorraad import."""
import sqlite3

import pytest

import app.database as database_module
from app import meals
from tests.conftest import make_recipe

KEYS = {"ok", "samenvatting", "aangemaakt", "bestaand", "bijgewerkt", "overgeslagen", "waarschuwingen", "fouten",
        "items"}
WEEK = "2026-11-29"


def imp(client, soort, payload):
    r = client.post(f"/import/json/{soort}", json=payload)
    assert r.status_code == 200, r.text
    return r.json()


def ok(client, soort, payload):
    res = imp(client, soort, payload)
    assert res["ok"], res
    return res


def db():
    conn = sqlite3.connect(database_module.DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def snapshot():
    conn = db()
    dump = list(conn.iterdump())
    conn.close()
    return dump


def q(sql, *args):
    conn = db()
    rows = [dict(r) for r in conn.execute(sql, args)]
    conn.close()
    return rows


# ---------------------------------------------------------------- every soort

def _schema(**extra):
    return {"persoon": "rachel", "naam": "Schema december", "startdatum": "2026-12-01", "workouts": [
        {"code": "A", "naam": "Hele lichaam A", "onderdelen": [
            {"soort": "cardio", "naam": "Fiets", "minuten": 10, "rol": "warming-up"},
            {"soort": "kracht", "naam": "Leg press", "sets": 3, "herhalingen": "10-12", "gewicht": 40}]}], **extra}


KOOK = {"datum": "2026-11-29", "soort": "koken", "recept": "Chili", "porties": 4, "verdeling": [
    {"bestemming": "vandaag", "vak": "diner", "michael": 1.5, "rachel": 1}]}

CASES = {
    "recept": ({"recepten": [{"titel": "Nieuw recept", "porties": 2}]},
               {"recepten": [{"titel": "Nieuw recept"}, {"titel": "Fout", "porties": "veel"}]}),
    "planning": ({"week_start": WEEK, "dagen": [{"dag": "maandag", "diner": {"recept": "Chili"}}]},
                 {"week_start": WEEK, "dagen": [{"dag": "maandag", "diner": {"recept": "Chili"}},
                                                {"dag": "dinsdag", "diner": {"recept": "Bestaat niet"}}]}),
    "beoordelingen": ({"beoordelingen": [{"recept": "Chili", "datum": "2026-11-24", "michael": 4}]},
                      {"beoordelingen": [{"recept": "Chili", "datum": "2026-11-24", "michael": 4},
                                         {"recept": "Chili", "datum": "2026-11-25", "michael": 7}]}),
    "voorkeuren": ({"voorkeuren": [{"soort": "geleerd", "tekst": "Iets nieuws", "wie": "rachel"}]},
                   {"voorkeuren": [{"soort": "geleerd", "tekst": "Iets nieuws"}, {"soort": "raar", "tekst": "x"}]}),
    "punten": ({"punten": [{"soort": "Sportschool", "persoon": "rachel", "datum": "2026-11-27"}]},
               {"punten": [{"soort": "Sportschool", "persoon": "rachel", "datum": "2026-11-27"},
                           {"soort": "Sportschool", "persoon": "niemand", "datum": "2026-11-27"}]}),
    "catalogus": ({"ingredienten": [{"naam": "kipfilet", "ah_id": 1, "ah_hoeveelheid": 800, "ah_eenheid": "g"}]},
                  {"ingredienten": [{"naam": "kipfilet"}, {"naam": "y", "ah_eenheid": "emmer"}]}),
    "schema": (_schema(), _schema(persoon="niemand")),
    "oefenvoorkeuren": ({"voorkeuren": [{"soort": "fijn", "tekst": "Kabelstation", "wie": "rachel"}]},
                        {"voorkeuren": [{"soort": "fijn", "tekst": "Kabelstation", "wie": "rachel"},
                                        {"soort": "fijn", "tekst": "x", "wie": "beiden"}]}),
    "kookplan": ({"kookplan": [KOOK]}, {"kookplan": [KOOK, dict(KOOK, recept="Bestaat niet")]}),
    "vriezerplan": ({"herinneringen": [{"soort": "invriezen", "recept": "Chili", "datum": "2026-12-20"}]},
                    {"herinneringen": [{"soort": "invriezen", "recept": "Chili", "datum": "2026-12-20"},
                                       {"soort": "ontdooien", "recept": "Chili", "datum": "morgen"}]}),
    "vriezervoorraad": ({"vriezervoorraad": [{"naam": "Bami", "porties": 4}]},
                        {"vriezervoorraad": [{"naam": "Bami", "porties": 4}, {"naam": "Kip", "eenheid": "kg",
                                                                               "hoeveelheid": 1}]}),
}


def test_every_import_soort_is_covered():
    from app.routers.weekmenu import IMPORT_SOORTEN
    assert set(CASES) == set(IMPORT_SOORTEN)


@pytest.mark.parametrize("soort", sorted(CASES))
def test_import_api_valid_and_invalid(client, soort):
    make_recipe(client, name="Chili")
    valid, invalid = CASES[soort]

    before = snapshot()
    res = imp(client, soort, invalid)
    assert KEYS <= set(res)
    assert res["ok"] is False and res["fouten"], res
    assert res["aangemaakt"] == res["bijgewerkt"] == res["items"] == []
    assert res["samenvatting"].startswith("Niets geïmporteerd")
    assert snapshot() == before

    res = imp(client, soort, valid)
    assert KEYS <= set(res)
    assert res["ok"] is True and res["fouten"] == [], res
    assert res["samenvatting"].startswith("Gelukt")
    assert res["aangemaakt"] or res["bijgewerkt"]


def test_unknown_soort_lists_vriezervoorraad(client):
    r = client.post("/import/json/onzin", json={})
    assert r.status_code == 404 and "vriezervoorraad" in r.json()["detail"] and "punten" in r.json()["detail"]


# ---------------------------------------------------------------- planning: per-person entries

@pytest.fixture()
def kitchen(client):
    ids = {n: make_recipe(client, name=n)["id"] for n in ("Pasta", "Salade", "Bami goreng", "Havermout")}
    ok(client, "vriezervoorraad", {"vriezervoorraad": [
        {"naam": "Bami", "recept": "Bami goreng", "porties": 4, "kcal_per_portie": 550, "geschat": True,
         "ingevroren": "2026-11-20"},
        {"naam": "Soep", "porties": 2, "ingevroren": "2026-11-01"},
        {"naam": "Soep", "porties": 1, "ingevroren": "2026-11-10"},
    ]})
    ids["vriezer"] = {r["name"] + r["frozen_at"]: r["id"] for r in q("SELECT id, name, frozen_at FROM freezer_items")}
    return ids


def persons(iso, slot):
    return {r["person"]: r for r in q("SELECT * FROM plan_slot_persons WHERE date = ? AND slot = ?", iso, slot)}


def shared(iso, slot):
    rows = q("SELECT * FROM plan_slots WHERE date = ? AND slot = ?", iso, slot)
    return rows[0] if rows else None


def test_planning_list_with_shared_dish_and_deviations(client, kitchen):
    res = ok(client, "planning", {"week_start": WEEK, "dagen": [{"dag": "maandag", "diner": [
        {"recept": "Pasta", "michael": 1.5, "rachel": 0},
        {"recept": "Salade", "wie": "rachel", "porties": 1},
    ], "lunch": [
        {"vriezer": "Bami", "michael": 1, "rachel": 1},
    ], "ontbijt": {"elders": "Ontbijt op het werk", "wie": "michael", "kcal": 450}}]})
    assert res["waarschuwingen"] == []
    s = shared("2026-11-30", "diner")
    assert (s["recipe_id"], s["portions_michael"], s["portions_rachel"]) == (kitchen["Pasta"], 1.5, 0)
    p = persons("2026-11-30", "diner")
    assert set(p) == {"rachel"} and p["rachel"]["kind"] == "recept" and p["rachel"]["recipe_id"] == kitchen["Salade"]
    lunch = shared("2026-11-30", "lunch")
    assert lunch["freezer_item_id"] == kitchen["vriezer"]["Bami2026-11-20"]
    assert lunch["recipe_id"] == kitchen["Bami goreng"]  # freezer dish keeps its recipe link
    ontbijt = persons("2026-11-30", "ontbijt")["michael"]
    assert (ontbijt["kind"], ontbijt["label"], ontbijt["kcal"]) == ("elders", "Ontbijt op het werk", 450)
    assert shared("2026-11-30", "ontbijt") is None

    items = {i["vak"]: i for i in res["items"]}
    assert items["diner"]["recept"] == "Pasta" and items["diner"]["rachel"] == 0
    assert items["diner"]["personen"]["rachel"] == {"soort": "recept", "recept_id": kitchen["Salade"],
                                                     "recept": "Salade", "porties": 1}
    assert items["lunch"]["vriezer_id"] == kitchen["vriezer"]["Bami2026-11-20"]
    assert items["ontbijt"]["personen"]["michael"] == {"soort": "elders", "label": "Ontbijt op het werk", "kcal": 450}
    assert any("Rachel: Salade" in t for t in res["aangemaakt"])

    # The day as meals.py sees it.
    dishes = meals.slot_dishes(db(), "2026-11-30", "diner")
    assert [(d["name"], d["michael"], d["rachel"]) for d in dishes] == [("Pasta", 1.5, 0), ("Salade", 0, 1)]


def test_planning_shared_portion_of_deviating_person_becomes_zero_with_warning(client, kitchen):
    res = ok(client, "planning", {"week_start": WEEK, "dagen": [{"dag": "maandag", "diner": [
        {"recept": "Pasta", "michael": 1.5, "rachel": 1}, {"vriezer_id": kitchen["vriezer"]["Soep2026-11-01"],
                                                           "wie": "rachel", "porties": 1}]}]})
    assert shared("2026-11-30", "diner")["portions_rachel"] == 0
    assert persons("2026-11-30", "diner")["rachel"]["freezer_item_id"] == kitchen["vriezer"]["Soep2026-11-01"]
    assert any("Rachel heeft een eigen gerecht" in w for w in res["waarschuwingen"])


def test_planning_validates_everything_and_writes_nothing(client, kitchen):
    before = snapshot()
    res = imp(client, "planning", {"week_start": WEEK, "dagen": [
        {"dag": "maandag", "diner": [{"recept": "Pasta"}, {"recept": "Salade"}]},          # two shared dishes
        {"dag": "dinsdag", "diner": {"vriezer": "Soep", "wie": "rachel"}},                # ambiguous name
        {"dag": "woensdag", "diner": {"vriezer": "Lasagne", "michael": 1}},               # no such stock
        {"dag": "donderdag", "diner": {"vriezer_id": 999, "michael": 1}},                 # no such id
        {"dag": "vrijdag", "diner": [{"recept": "Pasta"}, {"elders": "Uit", "wie": "iedereen"}]},
        {"dag": "zaterdag", "diner": [{"recept": "Pasta", "wie": "rachel"}, {"recept": "Salade", "wie": "rachel"}]},
        {"dag": "zondag", "diner": {"recept": "Pasta"}},                                  # valid, but not written
    ]})
    assert not res["ok"]
    text = " | ".join(res["fouten"])
    assert "maar één gedeeld gerecht" in text
    assert "meerdere vriezeritems heten 'Soep'" in text
    assert "'Lasagne'" in text and "vriezer_id 999" in text
    assert "'wie' moet" in text and "twee keer" in text
    assert snapshot() == before


def test_planning_reimport_replaces_person_rows_and_wie_only_keeps_shared(client, kitchen):
    ok(client, "planning", {"week_start": WEEK, "dagen": [{"dag": "maandag", "diner": [
        {"recept": "Pasta", "michael": 1.5, "rachel": 0}, {"recept": "Salade", "wie": "rachel"}]}]})
    # Only Michael changes: Rachel's salad and the shared pasta stay.
    ok(client, "planning", {"week_start": WEEK, "dagen": [{"dag": "maandag", "diner": {
        "elders": "Etentje", "wie": "michael", "kcal": 1000}}]})
    p = persons("2026-11-30", "diner")
    assert set(p) == {"michael", "rachel"} and p["michael"]["kind"] == "elders"
    assert shared("2026-11-30", "diner")["recipe_id"] == kitchen["Pasta"]
    # A new shared dish replaces all deviations (old object format too).
    res = ok(client, "planning", {"week_start": WEEK, "dagen": [{"dag": "maandag", "diner": {"recept": "Pasta"}}]})
    assert persons("2026-11-30", "diner") == {}
    assert res["items"] == [{"datum": "2026-11-30", "vak": "diner", "recept_id": kitchen["Pasta"], "recept": "Pasta",
                             "michael": 1, "rachel": 1}]


def test_planning_elders_without_wie_is_both(client, kitchen):
    ok(client, "planning", {"week_start": WEEK, "dagen": [{"dag": "zaterdag", "diner": {"elders": "Bruiloft"}}]})
    p = persons("2026-12-05", "diner")
    assert {k: v["label"] for k, v in p.items()} == {"michael": "Bruiloft", "rachel": "Bruiloft"}


def test_planning_locked_slot_skipped_and_leegmaken_clears_person_rows(client, kitchen):
    ok(client, "planning", {"week_start": WEEK, "dagen": [
        {"dag": "maandag", "diner": [{"recept": "Pasta", "rachel": 0}, {"recept": "Salade", "wie": "rachel"}]},
        {"dag": "dinsdag", "diner": [{"recept": "Pasta", "rachel": 0}, {"elders": "Uit", "wie": "rachel"}]},
    ]})
    conn = db()
    conn.execute("UPDATE plan_slots SET locked = 1 WHERE date = '2026-12-01'")
    conn.commit()
    conn.close()
    res = ok(client, "planning", {"week_start": WEEK, "leegmaken": True, "dagen": [
        {"dag": "dinsdag", "diner": [{"recept": "Havermout"}, {"elders": "Anders", "wie": "michael"}]},
        {"dag": "woensdag", "lunch": {"recept": "Salade"}}]})
    assert persons("2026-11-30", "diner") == {} and shared("2026-11-30", "diner") is None
    assert persons("2026-12-01", "diner")["rachel"]["label"] == "Uit"  # locked: untouched
    assert "michael" not in persons("2026-12-01", "diner")
    assert any("vastgezet" in t for t in res["overgeslagen"])


def test_planning_old_format_unchanged(client, kitchen):
    res = ok(client, "planning", {"week_start": WEEK, "dagen": [
        {"dag": "maandag", "diner": {"recept": "Pasta", "michael": 1.5, "rachel": 1, "bijgerechten": ["Salade"]}},
        {"dag": "dinsdag", "lunch": "Salade"}]})
    assert res["aangemaakt"] == ["Dag 1 (2026-11-30) diner: Pasta (Michael 1,5, Rachel 1)",
                                 "Dag 2 (2026-12-01) lunch: Salade (Michael 1, Rachel 1)"]
    assert res["items"][0] == {"datum": "2026-11-30", "vak": "diner", "recept_id": kitchen["Pasta"],
                               "recept": "Pasta", "michael": 1.5, "rachel": 1}


# ---------------------------------------------------------------- vriezervoorraad

def test_freezer_stock_create_update_delete(client, monkeypatch):
    monkeypatch.setattr(meals, "today", lambda: __import__("datetime").date(2026, 11, 25))
    make_recipe(client, name="Bami goreng", freezer_months=2, kcal_per_portion=600, protein_per_portion=31)
    res = ok(client, "vriezervoorraad", {"vriezervoorraad": [
        {"naam": "Bami", "soort": "gerecht", "porties": 4, "kcal_per_portie": 550, "eiwit_per_portie": 30,
         "geschat": True, "ingevroren": "2026-11-20", "houdbaar_tot": "2027-02-20", "recept": "Bami goreng"},
        {"naam": "Bami goreng", "recept": "Bami goreng", "porties": 2, "ingevroren": "2026-11-21"},
        {"naam": "Kipfilet", "soort": "ingredient", "hoeveelheid": 400, "eenheid": "g"},
        {"naam": "Soep", "porties": 1},
    ]})
    assert len(res["aangemaakt"]) == 4
    items = {i["name"]: i for i in q("SELECT * FROM freezer_items")}
    bami = items["Bami"]
    assert (bami["kind"], bami["portions_remaining"], bami["unit"], bami["kcal_per_portion"], bami["estimated"],
            bami["expires_at"]) == ("gerecht", 4, "portie", 550, 1, "2027-02-20")
    assert items["Bami goreng"]["expires_at"] == "2027-01-21"            # recipe: 2 months
    assert items["Bami goreng"]["kcal_per_portion"] == 600               # from the recipe
    assert (items["Soep"]["frozen_at"], items["Soep"]["expires_at"]) == ("2026-11-25", "2027-02-25")  # 3 months
    kip = items["Kipfilet"]
    assert (kip["kind"], kip["unit"], kip["portions_remaining"]) == ("ingredient", "g", 400)
    cat = q("SELECT name FROM ingredient_catalog WHERE id = ?", kip["catalog_id"])
    assert cat[0]["name"].lower() == "kipfilet"

    # Same naam + soort + ingevroren: update. verwijderen: remove.
    res = ok(client, "vriezervoorraad", {"vriezervoorraad": [
        {"naam": "bami", "porties": 2.5, "ingevroren": "2026-11-20", "kcal_per_portie": 560},
        {"naam": "Soep", "ingevroren": "2026-11-25", "verwijderen": True},
        {"naam": "Bestaat niet", "verwijderen": True},
    ]})
    assert len(res["bijgewerkt"]) == 2 and len(res["overgeslagen"]) == 1
    items = {i["name"]: i for i in q("SELECT * FROM freezer_items")}
    assert items["Bami"]["portions_remaining"] == 2.5 and items["Bami"]["portions_total"] == 4
    assert items["Bami"]["kcal_per_portion"] == 560 and items["Bami"]["id"] == bami["id"]
    # Fields not in the update stay as they were.
    assert (items["Bami"]["estimated"], items["Bami"]["expires_at"], items["Bami"]["recipe_id"]) == \
        (1, "2027-02-20", bami["recipe_id"])
    assert "Soep" not in items


def test_freezer_stock_all_or_nothing(client):
    before = snapshot()
    res = imp(client, "vriezervoorraad", {"vriezervoorraad": [
        {"naam": "Bami", "porties": 4},
        {"soort": "gerecht", "porties": 2},
        {"naam": "X", "soort": "soep", "porties": 1},
        {"naam": "Y", "porties": 0},
        {"naam": "Z", "porties": 1, "recept": "Onbekend"},
        {"naam": "W", "porties": 1, "ingevroren": "gisteren"},
    ]})
    assert not res["ok"] and len(res["fouten"]) == 5
    assert snapshot() == before


def test_freezer_stock_shows_in_planning_and_export(client):
    ok(client, "vriezervoorraad", {"vriezervoorraad": [{"naam": "Lasagne", "porties": 3, "kcal_per_portie": 700}]})
    ok(client, "planning", {"week_start": "2026-12-06", "dagen": [
        {"dag": "maandag", "diner": [{"vriezer": "lasagne", "michael": 1, "rachel": 1}]}]})
    stock = client.get("/export?week=2026-12-06").json()["vriezervoorraad"]
    assert stock[0]["naam"] == "Lasagne" and stock[0]["gereserveerd"] == 2 and stock[0]["vrij"] == 1


# ---------------------------------------------------------------- other imports with two dishes in a slot

def test_ratings_kookplan_vriezerplan_with_two_dishes_in_a_slot(client, kitchen):
    ok(client, "planning", {"week_start": WEEK, "dagen": [{"dag": "zondag", "diner": [
        {"recept": "Pasta", "michael": 1.5, "rachel": 0}, {"recept": "Salade", "wie": "rachel"}]}]})
    res = ok(client, "beoordelingen", {"beoordelingen": [
        {"recept": "Pasta", "datum": "2026-11-29", "michael": 4},
        {"recept": "Salade", "datum": "2026-11-29", "rachel": 3.5}]})
    assert len(res["aangemaakt"]) == 2
    res = ok(client, "kookplan", {"kookplan": [
        {"datum": "2026-11-29", "soort": "koken", "recept": "Pasta", "porties": 3, "verdeling": [
            {"bestemming": "vandaag", "vak": "diner", "michael": 1.5, "rachel": 0},
            {"bestemming": "vriezer", "datum": "2026-12-02", "vak": "diner", "michael": 1.5, "rachel": 0}]},
        {"datum": "2026-11-29", "soort": "koken", "recept": "Salade", "porties": 1, "verdeling": [
            {"bestemming": "vandaag", "vak": "diner", "michael": 0, "rachel": 1}]}]})
    assert len(res["aangemaakt"]) == 2
    ok(client, "vriezerplan", {"herinneringen": [
        {"soort": "uithalen", "recept": "Bami goreng", "porties": 1, "datum": "2026-12-01",
         "voor": {"datum": "2026-12-02", "vak": "diner"}}]})
    # Export: both dishes in the slot, the kookplan and the ratings.
    full = client.get(f"/export?week={WEEK}").json()
    diner = full["week"]["dagen"][0]["diner"]
    assert [g["naam"] for g in diner["gerechten"]] == ["Pasta", "Salade"]
    assert {(e["recept"], e["michael"], e["rachel"]) for e in full["week"]["gegeten_en_beoordeeld"]} == \
        {("Pasta", 4, None), ("Salade", None, 3.5)}
