"""Boodschappen quantities: exact portions instead of whole recipes, neat
rounding, per-person deviations, elders/freezer meals, kookplan, loose
freezer ingredients, manual edits kept on regenerate, price estimate."""
import sqlite3
from datetime import date

import pytest

import app.database as database_module
import app.routers.planner as planner_module
from app import meals
from app import shopping as S
from tests.conftest import make_recipe

WEEK = "2026-11-29"  # a Sunday; the list period is 2026-11-29 .. 2026-12-05


@pytest.fixture(autouse=True)
def frozen_today(monkeypatch):
    monkeypatch.setattr(planner_module, "_today", lambda: date(2026, 11, 30))  # Monday
    monkeypatch.setattr(meals, "today", lambda: date(2026, 11, 30))


@pytest.fixture()
def db(client):
    conn = sqlite3.connect(database_module.DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    yield conn
    conn.close()


def ing(name, amount=None, unit=None):
    return {"name": name, "amount": None if amount is None else str(amount), "unit": unit}


def recipe(client, name, ingredients, portions=None):
    return make_recipe(client, name=name, portions=portions,
                       ingredients=[dict(x, sort_order=i) for i, x in enumerate(ingredients)])["id"]


def plan(client, day, slot, rid, m=1, r=1, freezer_item_id=None):
    body = {"week_start": WEEK, "day": day, "recipe_id": rid, "locked": False,
            "portions_michael": m, "portions_rachel": r}
    if freezer_item_id:
        body["freezer_item_id"] = freezer_item_id
    resp = client.put(f"/plan/{WEEK}/{day}/{slot}", json=body)
    assert resp.status_code == 200, resp.text


def get_list(client):
    resp = client.get("/shopping/list")
    assert resp.status_code == 200, resp.text
    return resp.json()


def regen(client, data):
    resp = client.post(f"/shopping/lists/{data['id']}/regenerate")
    assert resp.status_code == 200, resp.text
    return resp.json()


def by_name(data):
    return {l["naam"]: l for l in data["regels"]}


def catalog_id(client, name):
    cat = client.get("/shopping/catalog").json()["items"]
    return next(c["id"] for c in cat if c["naam"].lower() == name.lower())


def set_ah(client, name, **fields):
    resp = client.put(f"/shopping/catalog/{catalog_id(client, name)}", json=fields)
    assert resp.status_code == 200, resp.text


def freezer_ingredient(db, cid, qty, unit="g", expires="2027-01-01", name="Kipfilet (vriezer)"):
    iid = db.execute("""INSERT INTO freezer_items (kind, name, portions_total, portions_remaining, unit, catalog_id,
                        auto_use, frozen_at, expires_at) VALUES ('ingredient',?,?,?,?,?,1,'2026-11-01',?)""",
                     (name, qty, qty, unit, cid, expires)).lastrowid
    db.commit()
    return iid


def put(client, line_id, **body):
    resp = client.put(f"/shopping/lines/{line_id}", json=body)
    assert resp.status_code == 200, resp.text
    return resp.json()


# ------------------------------------------------------------------ rounding

def test_neat_quantity_steps():
    assert S.neat_quantity(425, "g") == 430
    assert S.neat_quantity(850, "g") == 850
    assert S.neat_quantity(853, "g") == 860
    assert S.neat_quantity(62, "ml") == 65
    assert S.neat_quantity(2.4, "g") == 3
    assert S.neat_quantity(1062.5, "g") == 1075
    assert S.neat_quantity(1000, "g") == 1000
    assert S.neat_quantity(1.1, "el") == 1.5
    assert S.neat_quantity(2.125, "") == 3
    assert S.neat_quantity(1.0625, "blik") == 2
    assert S.neat_quantity(0, "g") == 0
    assert S.neat_quantity(None, None) is None


def test_quarter_extra_portion_is_not_a_double_list(client):
    kip = recipe(client, "Kip teriyaki", [ing("Kipfilet", 800, "g"), ing("Eieren", 2)], portions=4)
    plan(client, "mon", "diner", kip, 2.25, 2)  # 4.25 portions of a recipe for 4
    by = by_name(get_list(client))
    assert by["Kipfilet"]["hoeveelheid"] == "850 g"  # not 1,6 kg
    assert by["Kipfilet"]["berekend"] == "850 g"
    assert by["Eieren"]["hoeveelheid"] == "3"  # 2.125 eggs round up


def test_two_recipes_summed_then_rounded_once(client):
    a = recipe(client, "A", [ing("Kipfilet", 333, "g")], portions=4)
    b = recipe(client, "B", [ing("kipfilet", 101, "g")], portions=2)
    plan(client, "mon", "diner", a, 1, 1)  # 166.5 g
    plan(client, "tue", "diner", b, 1, 1)  # 101 g
    by = by_name(get_list(client))
    assert by["Kipfilet"]["aantal"] == 270  # 267.5 rounded once (170 + 105 would be 275)
    assert sorted(by["Kipfilet"]["recepten"]) == ["A", "B"]


# ------------------------------------------------------------------ who eats what

def test_person_deviation_recipe_is_bought(client, db):
    pasta = recipe(client, "Pasta", [ing("Spaghetti", 400, "g")], portions=4)
    salade = recipe(client, "Salade", [ing("Feta", 200, "g")], portions=2)
    plan(client, "mon", "diner", pasta, 1, 1)
    meals.set_person(db, "2026-11-30", "diner", "rachel", "recept", recipe_id=salade, portions=1)
    db.commit()
    by = by_name(get_list(client))
    assert by["Spaghetti"]["hoeveelheid"] == "100 g"  # only Michael's portion
    assert by["Feta"]["hoeveelheid"] == "100 g"


def test_elders_and_freezer_meals_are_not_bought(client, db):
    pasta = recipe(client, "Pasta", [ing("Spaghetti", 400, "g")], portions=4)
    soep = recipe(client, "Soep", [ing("Prei", 2)], portions=2)
    plan(client, "mon", "diner", pasta, 1, 1)
    plan(client, "tue", "diner", pasta, 1, 1)
    meals.set_person(db, "2026-11-30", "diner", "rachel", "elders", label="Uit eten")
    fid = db.execute("""INSERT INTO freezer_items (kind, name, recipe_id, portions_total, portions_remaining, unit,
                        frozen_at, expires_at) VALUES ('gerecht','Soep',?,4,4,'portie','2026-11-01','2027-01-01')""",
                     (soep,)).lastrowid
    meals.set_person(db, "2026-11-30", "diner", "michael", "vriezer", freezer_item_id=fid, portions=1)
    db.commit()
    plan(client, "wed", "diner", soep, 1, 1, freezer_item_id=fid)  # shared dish from the freezer
    by = by_name(get_list(client))
    assert by["Spaghetti"]["hoeveelheid"] == "200 g"  # only Tuesday
    assert "Prei" not in by


def test_kookplan_larger_than_plan_is_bought(client, db):
    stoof = recipe(client, "Stoof", [ing("Rundvlees", 600, "g")], portions=4)
    plan(client, "mon", "diner", stoof, 1, 1)
    db.execute("""INSERT INTO cook_plan_items (date, kind, recipe_id, recipe_name, recipe_key, portions)
                  VALUES ('2026-11-30','koken',?,'Stoof','r1',8)""", (stoof,))
    db.commit()
    assert by_name(get_list(client))["Rundvlees"]["hoeveelheid"] == "1,2 kg"  # 8 portions cooked


def test_side_dish_once_per_slot_and_skipped_with_freezer_main(client, db):
    main = recipe(client, "Vis", [ing("Zalm", 250, "g")], portions=2)
    side = recipe(client, "Rijst", [ing("Rijst", 150, "g")], portions=2)
    plan(client, "mon", "diner", main, 1.5, 1)
    client.post(f"/plan/{WEEK}/mon/diner/sides", json={"recipe_id": side})
    fid = db.execute("""INSERT INTO freezer_items (kind, name, portions_total, portions_remaining, unit,
                        frozen_at, expires_at) VALUES ('gerecht','Bami',4,4,'portie','2026-11-01','2027-01-01')""").lastrowid
    db.commit()
    plan(client, "tue", "diner", None, 1, 1, freezer_item_id=fid)
    client.post(f"/plan/{WEEK}/tue/diner/sides", json={"recipe_id": side})
    by = by_name(get_list(client))
    assert by["Rijst"]["hoeveelheid"] == "150 g"  # Monday only, once
    assert by["Zalm"]["hoeveelheid"] == "320 g"  # 312.5 g, steps of 10 above 100


# ------------------------------------------------------------------ manual edits

def test_manual_and_at_home_kept_after_regenerate_and_flag_and_reset(client):
    kip = recipe(client, "Kip", [ing("Kipfilet", 800, "g"), ing("Ui", 1)], portions=4)
    plan(client, "mon", "diner", kip, 2.25, 2)  # 850 g
    data = get_list(client)
    line = by_name(data)["Kipfilet"]
    assert line["bewerkbaar"] is True and line["berekend_gewijzigd"] is None
    data = put(client, line["id"], aangepast=1000, in_huis=300)
    line = by_name(data)["Kipfilet"]
    assert (line["aangepast"], line["in_huis"], line["te_kopen"], line["hoeveelheid"]) == (1000, 300, 700, "700 g")
    assert line["berekend"] == "850 g"

    # The plan changes: manual values stay, the new calculation is flagged.
    plan(client, "tue", "diner", kip, 1, 1)  # +2 portions: 6.25 x 200 = 1250 g
    data = regen(client, data)
    line = by_name(data)["Kipfilet"]
    assert (line["aangepast"], line["in_huis"], line["hoeveelheid"]) == (1000, 300, "700 g")
    assert line["berekend_gewijzigd"]["was"] == 850 and line["berekend_gewijzigd"]["nu"] == 1250
    assert line["berekend_gewijzigd"]["tekst"] == "Berekend is nu 1,25 kg (was 850 g)"
    assert by_name(data)["Ui"]["aangepast"] is None

    data = put(client, line["id"], terugzetten=True)
    line = by_name(data)["Kipfilet"]
    assert (line["aangepast"], line["in_huis"], line["berekend_gewijzigd"]) == (None, None, None)
    assert line["hoeveelheid"] == "1,25 kg"


def test_at_home_only_and_fully_at_home(client):
    kip = recipe(client, "Kip", [ing("Kipfilet", 800, "g")], portions=4)
    plan(client, "mon", "diner", kip, 2, 2)
    set_ah(client, "kipfilet", ah_id=531825, ah_hoeveelheid=500, ah_eenheid="g", ah_prijs=6)
    data = get_list(client)
    line = by_name(data)["Kipfilet"]
    assert data["ah"]["meegaan"][0]["verpakkingen"] == 2
    data = put(client, line["id"], in_huis=350)  # 450 g left: one pack
    assert by_name(data)["Kipfilet"]["hoeveelheid"] == "450 g"
    assert data["ah"]["meegaan"][0]["verpakkingen"] == 1
    assert data["ah"]["links"] == ["https://www.ah.nl/mijnlijst/add-multiple?p=531825:1"]
    data = put(client, line["id"], in_huis=900)
    line = by_name(data)["Kipfilet"]
    assert line["gedekt"] is True and line["te_kopen"] == 0
    assert data["ah"]["meegaan"] == [] and data["ah"]["links"] == []
    # null clears only that field
    data = put(client, line["id"], in_huis=None)
    assert by_name(data)["Kipfilet"]["hoeveelheid"] == "800 g"


def test_manual_edit_validation(client):
    kip = recipe(client, "Kip", [ing("Kipfilet", 800, "g"), ing("Zout", "snufje")], portions=4)
    plan(client, "mon", "diner", kip, 2, 2)
    data = get_list(client)
    kip_line = by_name(data)["Kipfilet"]
    assert client.put(f"/shopping/lines/{kip_line['id']}", json={"aangepast": -1}).status_code == 400
    zout = by_name(data)["Zout"]
    assert zout["bewerkbaar"] is False
    assert client.put(f"/shopping/lines/{zout['id']}", json={"aangepast": 2}).status_code == 400
    data = client.post(f"/shopping/lists/{data['id']}/lines", json={"tekst": "wc-papier"}).json()
    wc = by_name(data)["wc-papier"]
    assert client.put(f"/shopping/lines/{wc['id']}", json={"in_huis": 1}).status_code == 400
    # old fields still work together with the new ones
    data = put(client, kip_line["id"], afgevinkt=True)
    assert by_name(data)["Kipfilet"]["afgevinkt"] is True


# ------------------------------------------------------------------ freezer stock

def test_freezer_ingredient_subtracted_and_gone_when_plan_changes(client, db):
    kip = recipe(client, "Kip", [ing("Kipfilet", 800, "g")], portions=4)
    plan(client, "mon", "diner", kip, 2.25, 2)  # 850 g
    cid = catalog_id(client, "kipfilet")
    freezer_ingredient(db, cid, 400)
    set_ah(client, "kipfilet", ah_id=531825, ah_hoeveelheid=500, ah_eenheid="g", ah_prijs=6)
    data = get_list(client)
    line = by_name(data)["Kipfilet"]
    assert line["hoeveelheid"] == "450 g"
    assert line["uit_vriezer"] == 400 and line["uit_vriezer_tekst"] == "400 g uit de vriezer"
    assert data["ah"]["meegaan"][0]["verpakkingen"] == 1
    # nothing was booked out of the stock
    assert db.execute("SELECT portions_remaining FROM freezer_items").fetchone()[0] == 400

    # the plan changes: less needed, the freezer covers all of it
    plan(client, "mon", "diner", kip, 1, 1)  # 400 g
    data = regen(client, data)
    line = by_name(data)["Kipfilet"]
    assert line["gedekt"] is True and line["uit_vriezer"] == 400
    assert data["ah"]["meegaan"] == [] and data["ah"]["links"] == []
    exp = client.get("/export", params={"week": WEEK}).json()["boodschappen"]
    assert [r["naam"] for r in exp["gedekt"]] == ["Kipfilet"]
    assert exp["afdelingen"] == []

    # recipe removed from the plan: line and freezer use are gone
    db.execute("DELETE FROM plan_slots")
    db.commit()
    data = regen(client, data)
    assert "Kipfilet" not in by_name(data)


def test_freezer_stock_used_by_this_week_first_for_next_week_list(client, db):
    kip = recipe(client, "Kip", [ing("Kipfilet", 800, "g")], portions=4)
    plan(client, "tue", "diner", kip, 2, 2)  # this week: 800 g
    client.put("/plan/2026-12-06/mon/diner", json={"recipe_id": kip, "portions_michael": 2, "portions_rachel": 2})
    cid = catalog_id(client, "kipfilet")
    freezer_ingredient(db, cid, 1000)
    this = by_name(get_list(client))["Kipfilet"]
    assert this["gedekt"] is True and this["uit_vriezer"] == 800
    nxt = client.get("/shopping/list", params={"van": "2026-12-06", "tot": "2026-12-12"}).json()
    line = by_name(nxt)["Kipfilet"]
    assert line["uit_vriezer"] == 200 and line["hoeveelheid"] == "600 g"


# ------------------------------------------------------------------ price estimate and export

def test_price_estimate_with_lines_without_price(client):
    a = recipe(client, "A", [ing("Kipfilet", 1000, "g"), ing("Eieren", 7), ing("Courgette", 1),
                             ing("Olijfolie", 3, "el"), ing("Feta", 200, "g")], portions=2)
    plan(client, "mon", "diner", a, 1, 1)
    set_ah(client, "kipfilet", ah_id=1, ah_hoeveelheid=800, ah_eenheid="g", ah_prijs=9.99)
    set_ah(client, "eieren", ah_id=2, ah_hoeveelheid=6, ah_eenheid="stuks", ah_prijs=2.5)
    set_ah(client, "feta", ah_id=3, ah_hoeveelheid=200, ah_eenheid="g")  # linked, no price
    set_ah(client, "olijfolie", ah_id=4, ah_hoeveelheid=500, ah_eenheid="ml", ah_prijs=7)  # usually at home
    data = get_list(client)
    data = client.post(f"/shopping/lists/{data['id']}/lines", json={"tekst": "wc-papier"}).json()
    p = data["prijsschatting"]
    assert p["totaal"] == 24.98  # 2 x 9.99 + 2 x 2.50; olive oil not needed so not counted
    assert p["regels_zonder_prijs"] == 3  # courgette, feta, wc-papier
    assert p["benadering"] is True
    assert p["tekst"] == "Geschatte prijs: € 24,98 · 3 regels zonder prijs"
    # ticked lines still count (they are bought too)
    kip = by_name(data)["Kipfilet"]
    data = put(client, kip["id"], afgevinkt=True)
    assert data["prijsschatting"]["totaal"] == 24.98
    # olive oil counts once it is needed
    data = put(client, by_name(data)["Olijfolie"]["id"], nodig=True)
    assert data["prijsschatting"]["totaal"] == 31.98


def test_export_keeps_old_keys_and_adds_new(client):
    a = recipe(client, "A", [ing("Kipfilet", 800, "g"), ing("Zout", "snufje")], portions=4)
    plan(client, "mon", "diner", a, 2.25, 2)
    set_ah(client, "kipfilet", ah_id=531825, ah_naam="AH Kipfilet", ah_hoeveelheid=800, ah_eenheid="g", ah_prijs=9.99)
    exp = client.get("/export", params={"week": WEEK}).json()
    b = exp["boodschappen"]
    assert {"van", "tot", "opgeslagen", "gemaakt_op", "uitleg", "afdelingen", "meestal_in_huis", "ah"} <= set(b)
    assert {"links", "meegaan", "niet_gekoppeld", "geschatte_totaalprijs"} <= set(b["ah"])
    kip = b["afdelingen"][0]["regels"][0]
    assert {"naam", "hoeveelheid", "aantal", "eenheid", "soort", "recepten", "afgevinkt", "meestal_in_huis",
            "nodig", "ah_gekoppeld", "ah_id", "ah_naam", "ah_verpakkingen"} <= set(kip)
    assert kip["hoeveelheid"] == "850 g" and kip["ah_verpakkingen"] == 2
    assert b["prijsschatting"]["totaal"] == 19.98 and b["prijsschatting"]["regels_zonder_prijs"] == 0
    assert b["gedekt"] == []
    assert {"week", "catalogus"} <= set(exp)
