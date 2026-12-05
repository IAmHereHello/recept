"""Boodschappen: summing, units, batches, rounding pieces, AH package counts,
linked names, the stored list, the catalog import and the export parts."""
from datetime import date
from urllib.parse import parse_qs, urlparse

import pytest

import app.routers.planner as planner_module
from app import shopping as S
from tests.conftest import make_recipe

WEEK = "2026-11-29"  # a Sunday
DAYS = ["sun", "mon", "tue", "wed", "thu", "fri", "sat"]


@pytest.fixture(autouse=True)
def frozen_today(monkeypatch):
    monkeypatch.setattr(planner_module, "_today", lambda: date(2026, 11, 30))  # Monday


def ing(name, amount=None, unit=None, i=0):
    return {"name": name, "amount": None if amount is None else str(amount), "unit": unit, "sort_order": i}


def recipe(client, name, ingredients, portions=None, **kw):
    return make_recipe(client, name=name, portions=portions,
                       ingredients=[dict(x, sort_order=i) for i, x in enumerate(ingredients)], **kw)


def plan(client, day, slot, rid, m=1, r=1, week=WEEK):
    resp = client.put(f"/plan/{week}/{day}/{slot}", json={
        "week_start": week, "day": day, "recipe_id": rid, "locked": False,
        "portions_michael": m, "portions_rachel": r})
    assert resp.status_code == 200, resp.text


def get_list(client, **params):
    resp = client.get("/shopping/list", params=params)
    assert resp.status_code == 200, resp.text
    return resp.json()


def lines_by_name(data):
    out = {}
    for l in data["regels"]:
        out.setdefault(l["naam"], []).append(l)
    return out


# ------------------------------------------------------------------ pure calculation

def _ident(name):
    return S.norm_name(name)


def test_sums_same_unit_and_converts_kg_g_l_ml():
    lines = S.build_lines([
        ("A", 1, [ing("Gehakt", 500, "g"), ing("Melk", "0,5", "l"), ing("Olie", 2, "el")]),
        ("B", 1, [ing("gehakt ", 1, "kg"), ing("melk", 250, "ml"), ing("olie", 1, "el")]),
    ], _ident)
    got = {(l["catalog_id"], l["unit"]): l["quantity"] for l in lines}
    assert got == {("gehakt", "g"): 1500, ("melk", "ml"): 750, ("olie", "el"): 3}
    assert S.fmt_quantity(1500, "g") == "1,5 kg"
    assert S.fmt_quantity(750, "ml") == "750 ml"


def test_different_units_stay_separate_lines():
    lines = S.build_lines([
        ("A", 1, [ing("Boter", 50, "g")]),
        ("B", 1, [ing("boter", 2, "el")]),
        ("C", 1, [ing("Tomaten", 1, "blik"), ing("tomaten", 3)]),
    ], _ident)
    got = sorted((l["catalog_id"], l["unit"], l["quantity"]) for l in lines)
    assert got == [("boter", "el", 2), ("boter", "g", 50), ("tomaten", "", 3), ("tomaten", "blik", 1)]


def test_pieces_round_up_but_grams_do_not():
    lines = S.build_lines([
        ("A", 1, [ing("Ui", "1/2"), ing("Kaas", "12,5", "g")]),
        ("B", 1, [ing("ui", "1,25", "stuks")]),
    ], _ident)
    got = {l["catalog_id"]: l["quantity"] for l in lines}
    assert got == {"ui": 2, "kaas": 12.5}


def test_amount_without_number_has_no_quantity_and_range_uses_upper_end():
    lines = S.build_lines([
        ("A", 1, [ing("Zout", "snufje"), ing("Peper", None, None), ing("Ei", "2-3")]),
    ], _ident)
    got = {l["catalog_id"]: (l["unit"], l["quantity"]) for l in lines}
    assert got == {"zout": (None, None), "peper": (None, None), "ei": ("", 3)}


def test_no_number_line_dropped_when_same_item_has_a_number():
    lines = S.build_lines([
        ("A", 1, [ing("Zout", "snufje")]),
        ("B", 1, [ing("zout", 1, "tl")]),
    ], _ident)
    assert len(lines) == 1
    assert lines[0]["unit"] == "tl" and lines[0]["recipes"] == ["B", "A"]


def test_batches_multiply_ingredients():
    lines = S.build_lines([("Curry", 2, [ing("Kip", 500, "g"), ing("Paprika", 1)])], _ident)
    assert {l["catalog_id"]: l["quantity"] for l in lines} == {"kip": 1000, "paprika": 2}


def test_packages_needed_rounds_up_and_converts():
    assert S.packages_needed([{"unit": "g", "quantity": 1000}], 800, "g") == {"aantal": 2, "exact": True}
    assert S.packages_needed([{"unit": "g", "quantity": 800}], 800, "g") == {"aantal": 1, "exact": True}
    assert S.packages_needed([{"unit": "g", "quantity": 1500}], 1, "kg") == {"aantal": 2, "exact": True}
    assert S.packages_needed([{"unit": "ml", "quantity": 750}], 0.5, "l") == {"aantal": 2, "exact": True}
    assert S.packages_needed([{"unit": "", "quantity": 7}], 6, "stuks") == {"aantal": 2, "exact": True}
    assert S.packages_needed([{"unit": "", "quantity": 3}], 1, "stuks") == {"aantal": 3, "exact": True}


def test_packages_needed_unknown_fit_counts_as_one():
    # el does not convert to ml, no number, or no package size: at least 1
    assert S.packages_needed([{"unit": "el", "quantity": 3}], 500, "ml") == {"aantal": 1, "exact": False}
    assert S.packages_needed([{"unit": None, "quantity": None}], 100, "g") == {"aantal": 1, "exact": False}
    assert S.packages_needed([{"unit": "g", "quantity": 300}], None, None) == {"aantal": 1, "exact": False}
    # mixed: the part that fits decides, the rest needs no extra package
    assert S.packages_needed([{"unit": "ml", "quantity": 900}, {"unit": "el", "quantity": 2}], 500, "ml") == \
        {"aantal": 2, "exact": False}


def test_split_links_evenly_above_80():
    pairs = [(i, 1) for i in range(1, 71)]
    assert len(S.split_links(pairs)) == 1
    assert len(S.split_links([(i, 1) for i in range(1, 81)])) == 1
    links = S.split_links([(i, 2) for i in range(1, 82)])
    assert len(links) == 2
    counts = [len(parse_qs(urlparse(u).query)["p"]) for u in links]
    assert counts == [41, 40]
    assert links[0].startswith("https://www.ah.nl/mijnlijst/add-multiple?p=1:2&p=2:2")


def test_default_week_sunday_to_saturday_next_week_on_saturday():
    assert S.default_week(date(2026, 11, 29)) == ("2026-11-29", "2026-12-05")  # Sunday
    assert S.default_week(date(2026, 12, 3)) == ("2026-11-29", "2026-12-05")   # Thursday
    assert S.default_week(date(2026, 12, 5)) == ("2026-12-06", "2026-12-12")   # Saturday


def test_guess_department():
    assert S.guess_department("Rode ui") == "Groente en fruit"
    assert S.guess_department("kipfilet") == "Vlees en vis"
    assert S.guess_department("paprikapoeder") == "Kruiden en specerijen"
    assert S.guess_department("pindakaas") == "Vleeswaren en spreads"
    assert S.guess_department("geraspte kaas") == "Kaas"
    assert S.guess_department("kokosmelk") == "Conserven en sauzen"
    assert S.guess_department("verse peterselie") == "Verse kruiden"
    assert S.guess_department("gedroogde peterselie") == "Kruiden en specerijen"
    assert S.guess_department("fruit") is None  # "ui" must be a whole word
    assert S.guess_department("xyz-onbekend") is None
    assert S.guess_usually_home("olijfolie", "Olie azijn en bakken")
    assert not S.guess_usually_home("kipfilet", "Vlees en vis")


# ------------------------------------------------------------------ stored list via the API

def test_list_uses_batches_and_portions_over_the_period(client):
    curry = recipe(client, "Prep-curry", [ing("Kip", 500, "g"), ing("Ui", 1)], portions=4)
    # 4 meals of 1 portion from a 4-portion recipe = 1 batch
    plan(client, "sun", "lunch", curry["id"], 1, 0)
    plan(client, "mon", "lunch", curry["id"], 1, 0)
    plan(client, "tue", "lunch", curry["id"], 0, 1)
    plan(client, "wed", "lunch", curry["id"], 0, 1)
    data = get_list(client)
    assert (data["van"], data["tot"]) == ("2026-11-29", "2026-12-05")
    by = lines_by_name(data)
    assert by["Kip"][0]["hoeveelheid"] == "500 g"
    assert by["Ui"][0]["hoeveelheid"] == "1"
    assert by["Kip"][0]["recepten"] == ["Prep-curry"]
    # past days of the period count too (not only from today)
    assert by["Kip"][0]["afdeling"] == "Vlees en vis"


def test_list_exact_portions_not_a_second_batch(client):
    stew = recipe(client, "Stoof", [ing("Rundvlees", 600, "g")], portions=4)
    plan(client, "mon", "diner", stew["id"], 1.5, 1)
    plan(client, "tue", "diner", stew["id"], 1.5, 1)  # 5 portions of 4: 5/4 x 600 g, not 2 x 600 g
    by = lines_by_name(get_list(client))
    assert by["Rundvlees"][0]["hoeveelheid"] == "750 g"


def test_free_period_and_validation(client):
    a = recipe(client, "A", [ing("Rijst", 100, "g")], portions=2)
    plan(client, "sat", "diner", a["id"])
    plan(client, "sun", "diner", a["id"], week="2026-12-06")
    data = get_list(client, van="2026-12-05", tot="2026-12-06")
    assert lines_by_name(data)["Rijst"][0]["hoeveelheid"] == "200 g"
    assert client.get("/shopping/list", params={"van": "2026-12-06", "tot": "2026-12-01"}).status_code == 400
    assert client.get("/shopping/list", params={"van": "2026-12-01"}).status_code == 400


def test_freezer_meals_are_not_bought(client):
    a = recipe(client, "Soep", [ing("Prei", 2)], portions=2)
    plan(client, "mon", "diner", a["id"])
    fi = client.post("/freezer/", json={"recipe_id": a["id"], "portions_total": 4}).json()
    client.put(f"/plan/{WEEK}/tue/diner", json={"week_start": WEEK, "day": "tue", "recipe_id": a["id"],
                                                 "locked": False, "freezer_item_id": fi["id"]})
    by = lines_by_name(get_list(client))
    assert by["Prei"][0]["hoeveelheid"] == "2"


def test_regenerate_keeps_ticks_and_manual_lines(client):
    a = recipe(client, "A", [ing("Kip", 300, "g"), ing("Ui", 1)], portions=2)
    b = recipe(client, "B", [ing("Kip", 200, "g")], portions=2)
    plan(client, "mon", "diner", a["id"])
    data = get_list(client)
    kip = lines_by_name(data)["Kip"][0]
    data = client.put(f"/shopping/lines/{kip['id']}", json={"afgevinkt": True}).json()
    data = client.post(f"/shopping/lists/{data['id']}/lines", json={"tekst": "wc-papier"}).json()
    assert lines_by_name(data)["wc-papier"][0]["soort"] == "handmatig"
    assert lines_by_name(data)["wc-papier"][0]["afdeling"] == "Huishouden"  # guessed

    plan(client, "tue", "diner", b["id"])
    data = client.post(f"/shopping/lists/{data['id']}/regenerate").json()
    by = lines_by_name(data)
    assert by["Kip"][0]["hoeveelheid"] == "500 g"
    assert by["Kip"][0]["afgevinkt"] is True
    assert by["Ui"][0]["afgevinkt"] is False
    assert "wc-papier" in by
    # same list for the other phone
    again = get_list(client)
    assert again["id"] == data["id"] and lines_by_name(again)["Kip"][0]["afgevinkt"] is True


def test_last_change_wins(client):
    a = recipe(client, "A", [ing("Kip", 300, "g")], portions=2)
    plan(client, "mon", "diner", a["id"])
    kip = lines_by_name(get_list(client))["Kip"][0]
    client.put(f"/shopping/lines/{kip['id']}", json={"afgevinkt": True})   # Michael
    client.put(f"/shopping/lines/{kip['id']}", json={"afgevinkt": False})  # Rachel, later
    assert lines_by_name(get_list(client))["Kip"][0]["afgevinkt"] is False


def test_only_manual_lines_can_be_deleted(client):
    a = recipe(client, "A", [ing("Kip", 300, "g")], portions=2)
    plan(client, "mon", "diner", a["id"])
    data = get_list(client)
    kip = lines_by_name(data)["Kip"][0]
    assert client.delete(f"/shopping/lines/{kip['id']}").status_code == 400
    data = client.post(f"/shopping/lists/{data['id']}/lines", json={"tekst": "Zeep"}).json()
    zeep = lines_by_name(data)["Zeep"][0]
    assert "Zeep" not in lines_by_name(client.delete(f"/shopping/lines/{zeep['id']}").json())


# ------------------------------------------------------------------ linked names

def test_linked_names_end_up_on_one_line(client):
    a = recipe(client, "A", [ing("kipfilet", 300, "g")], portions=2)
    b = recipe(client, "B", [ing("Scharrel kipfilet", 400, "g")], portions=2)
    plan(client, "mon", "diner", a["id"])
    plan(client, "tue", "diner", b["id"])
    data = get_list(client)
    by = lines_by_name(data)
    assert set(by) >= {"kipfilet", "Scharrel kipfilet"}
    client.put(f"/shopping/lines/{by['kipfilet'][0]['id']}", json={"afgevinkt": True})
    client.put(f"/shopping/lines/{by['Scharrel kipfilet'][0]['id']}", json={"afgevinkt": True})

    cat = client.get("/shopping/catalog").json()["items"]
    target = next(c for c in cat if c["naam"] == "kipfilet")
    resp = client.post(f"/shopping/catalog/{target['id']}/names", json={"naam": "scharrel  KIPFILET"})
    assert resp.status_code == 200, resp.text
    item = next(c for c in resp.json()["items"] if c["id"] == target["id"])
    assert [a["naam"] for a in item["andere_namen"]] == ["scharrel KIPFILET"]
    assert item["in_recepten"] == 2
    assert not any(c["naam"] == "Scharrel kipfilet" for c in resp.json()["items"])

    # the existing list is merged straight away (ticks kept since both were ticked)
    by = lines_by_name(get_list(client))
    assert len(by["kipfilet"]) == 1 and by["kipfilet"][0]["hoeveelheid"] == "700 g"
    assert by["kipfilet"][0]["afgevinkt"] is True
    assert sorted(by["kipfilet"][0]["recepten"]) == ["A", "B"]
    # and a regenerated list too
    data = client.post(f"/shopping/lists/{data['id']}/regenerate").json()
    assert lines_by_name(data)["kipfilet"][0]["hoeveelheid"] == "700 g"


def test_alias_cannot_be_own_name(client):
    recipe(client, "A", [ing("kipfilet", 300, "g")])
    cat = client.get("/shopping/catalog").json()["items"]
    target = next(c for c in cat if c["naam"] == "kipfilet")
    assert client.post(f"/shopping/catalog/{target['id']}/names", json={"naam": "Kipfilet"}).status_code == 400


# ------------------------------------------------------------------ AH plan

def _set_ah(client, name, **fields):
    cat = client.get("/shopping/catalog").json()["items"]
    item = next(c for c in cat if c["naam"].lower() == name.lower())
    resp = client.put(f"/shopping/catalog/{item['id']}", json=fields)
    assert resp.status_code == 200, resp.text
    return item["id"]


def test_ah_plan_counts_packages_and_lists_unlinked(client):
    a = recipe(client, "A", [ing("Kipfilet", 1000, "g"), ing("Eieren", 7), ing("Courgette", 1),
                             ing("Olijfolie", 3, "el")], portions=2)
    plan(client, "mon", "diner", a["id"])
    _set_ah(client, "kipfilet", ah_id=531825, ah_naam="AH Scharrel kipfilet", ah_hoeveelheid=800, ah_eenheid="g",
            ah_prijs=9.99)
    _set_ah(client, "eieren", ah_id=1111, ah_hoeveelheid=6, ah_eenheid="stuks", ah_prijs=2.5)
    _set_ah(client, "olijfolie", ah_id=54443, ah_hoeveelheid=500, ah_eenheid="ml")  # usually at home
    data = get_list(client)
    ah = data["ah"]
    got = {i["naam"]: (i["verpakkingen"], i["geschatte_prijs"]) for i in ah["meegaan"]}
    assert got == {"Kipfilet": (2, 19.98), "Eieren": (2, 5.0)}
    assert [i["naam"] for i in ah["niet_mee"]] == ["Courgette"]
    assert ah["links"] == ["https://www.ah.nl/mijnlijst/add-multiple?p=531825:2&p=1111:2"]
    assert ah["geschatte_totaalprijs"] == 24.98

    # olive oil is "usually at home": only goes along once marked as needed
    olie = lines_by_name(data)["Olijfolie"][0]
    assert olie["meestal_in_huis"] is True
    data = client.put(f"/shopping/lines/{olie['id']}", json={"nodig": True}).json()
    olie_ah = next(i for i in data["ah"]["meegaan"] if i["naam"] == "Olijfolie")
    assert olie_ah["verpakkingen"] == 1 and olie_ah["aantal_zeker"] is False  # el vs ml
    assert data["ah"]["prijs_onvolledig"] is True

    # ticked lines stay off the AH list
    kip = lines_by_name(data)["Kipfilet"][0]
    data = client.put(f"/shopping/lines/{kip['id']}", json={"afgevinkt": True}).json()
    assert "Kipfilet" not in {i["naam"] for i in data["ah"]["meegaan"]}


def test_manual_line_uses_catalog_ah_link(client):
    a = recipe(client, "A", [ing("Kip", 100, "g")])
    plan(client, "mon", "diner", a["id"])
    client.post("/import/json/catalogus", json={"ingredienten": [
        {"naam": "wc-papier", "afdeling": "Huishouden", "ah_id": 999, "ah_hoeveelheid": 8, "ah_eenheid": "stuks"}]})
    data = get_list(client)
    data = client.post(f"/shopping/lists/{data['id']}/lines", json={"tekst": "WC-papier"}).json()
    line = lines_by_name(data)["WC-papier"][0]
    assert line["afdeling"] == "Huishouden"
    assert {i["ah_id"]: i["verpakkingen"] for i in data["ah"]["meegaan"]}[999] == 1


# ------------------------------------------------------------------ catalog import

EXAMPLE = {"ingredienten": [
    {"naam": "kipfilet", "afdeling": "Vlees en vis", "meestal_in_huis": False, "ah_id": 531825,
     "ah_naam": "AH Scharrel kipfilet", "ah_hoeveelheid": 800, "ah_eenheid": "g", "ah_prijs": 9.99},
    {"naam": "olijfolie", "afdeling": "Olie azijn en bakken", "meestal_in_huis": True, "ah_id": 54443,
     "ah_naam": "AH Olijfolie mild", "ah_hoeveelheid": 500, "ah_eenheid": "ml"},
]}


def test_import_catalog_creates_and_updates_only_given_fields(client):
    recipe(client, "A", [ing("Kipfilet", 300, "g")])
    res = client.post("/import/json/catalogus", json=EXAMPLE).json()
    assert res["ok"], res
    assert len(res["bijgewerkt"]) == 1 and len(res["aangemaakt"]) == 1  # kipfilet existed via the recipe

    res = client.post("/import/json/catalogus", json={"ingredienten": [{"naam": "Kipfilet", "ah_prijs": 8.49}]}).json()
    assert res["ok"] and res["bijgewerkt"] == ["Kipfilet: prijs"]
    cat = {c["naam"]: c for c in client.get("/shopping/catalog").json()["items"]}
    kip = cat["Kipfilet"]
    assert (kip["ah_id"], kip["ah_naam"], kip["ah_hoeveelheid"], kip["ah_eenheid"], kip["ah_prijs"]) == \
        (531825, "AH Scharrel kipfilet", 800, "g", 8.49)
    assert kip["afdeling"] == "Vlees en vis" and kip["afdeling_is_gok"] is False
    assert cat["olijfolie"]["meestal_in_huis"] is True


def test_import_catalog_all_or_nothing(client):
    bad = {"ingredienten": [
        {"naam": "kipfilet", "ah_id": 531825},
        {"naam": "rare", "afdeling": "Bestaat niet"},
        {"naam": "x", "ah_hoeveelheid": -1},
        {"naam": "y", "ah_eenheid": "emmer"},
    ]}
    res = client.post("/import/json/catalogus", json=bad).json()
    assert res["ok"] is False and len(res["fouten"]) == 3
    names = {c["naam"] for c in client.get("/shopping/catalog").json()["items"]}
    assert "kipfilet" not in names and "rare" not in names


def test_import_catalog_aliases_and_clearing_ah(client):
    recipe(client, "A", [ing("Scharrel kipfilet", 300, "g"), ing("kipfilet", 100, "g")])
    res = client.post("/import/json/catalogus", json={"ingredienten": [
        {"naam": "kipfilet", "ah_id": 5, "ah_hoeveelheid": 1, "ah_eenheid": "kg", "andere_namen": ["scharrel kipfilet"]}]}).json()
    assert res["ok"], res
    cat = client.get("/shopping/catalog").json()["items"]
    assert [c["naam"] for c in cat if "kipfilet" in c["naam"].lower()] == ["kipfilet"]
    # updating through the other name hits the same item; ah_id null clears the link
    res = client.post("/import/json/catalogus", json={"ingredienten": [{"naam": "Scharrel kipfilet", "ah_id": None}]}).json()
    assert res["ok"], res
    kip = next(c for c in client.get("/shopping/catalog").json()["items"] if c["naam"] == "kipfilet")
    assert kip["ah_id"] is None and kip["ah_hoeveelheid"] is None


# ------------------------------------------------------------------ departments

def test_departments_seeded_in_walking_order_and_editable(client):
    depts = client.get("/shopping/departments").json()
    assert [d["naam"] for d in depts] == S.DEFAULT_DEPARTMENTS
    ids = [d["id"] for d in depts]
    depts = client.put("/shopping/departments/order", json={"ids": ids[::-1]}).json()
    assert depts[0]["naam"] == "Overig"
    depts = client.put(f"/shopping/departments/{ids[0]}", json={"naam": "Groente & fruit"}).json()
    assert any(d["naam"] == "Groente & fruit" for d in depts)
    recipe(client, "A", [ing("Rode ui", 1)])
    client.delete(f"/shopping/departments/{ids[0]}")
    ui = next(c for c in client.get("/shopping/catalog").json()["items"] if c["naam"] == "Rode ui")
    assert ui["afdeling"] is None


# ------------------------------------------------------------------ export

def test_export_has_boodschappen_and_catalogus(client):
    a = recipe(client, "A", [ing("Kipfilet", 1000, "g"), ing("Zout", "snufje")], portions=2)
    plan(client, "mon", "diner", a["id"])
    client.post("/import/json/catalogus", json=EXAMPLE)

    exp = client.get("/export", params={"week": WEEK}).json()
    b = exp["boodschappen"]
    assert b["van"] == WEEK and b["opgeslagen"] is False
    assert b["afdelingen"][0]["afdeling"] == "Vlees en vis"
    kip = b["afdelingen"][0]["regels"][0]
    assert kip["hoeveelheid"] == "1 kg" and kip["ah_gekoppeld"] and kip["ah_verpakkingen"] == 2
    assert [r["naam"] for r in b["meestal_in_huis"]] == ["Zout"]
    assert b["ah"]["links"] == ["https://www.ah.nl/mijnlijst/add-multiple?p=531825:2"]
    # the export did not create a stored list
    assert client.get("/export", params={"week": WEEK}).json()["boodschappen"]["opgeslagen"] is False

    data = get_list(client)
    kip_line = lines_by_name(data)["Kipfilet"][0]
    client.put(f"/shopping/lines/{kip_line['id']}", json={"afgevinkt": True})
    b = client.get("/export", params={"week": WEEK}).json()["boodschappen"]
    assert b["opgeslagen"] is True and b["afdelingen"][0]["regels"][0]["afgevinkt"] is True
    assert b["ah"]["links"] == []

    cat = {c["naam"]: c for c in exp["catalogus"]}
    assert cat["olijfolie"]["ah_id"] == 54443 and cat["olijfolie"]["meestal_in_huis"] is True
    assert set(cat["Kipfilet"]) >= {"afdeling", "meestal_in_huis", "ah_id", "ah_naam", "ah_hoeveelheid",
                                    "ah_eenheid", "ah_prijs", "andere_namen"}
    # existing parts are still there
    assert {"week", "vorige_week", "voorkeuren", "recepten", "punten"} <= set(exp)


# ------------------------------------------------------------------ migration

def test_migration_backs_up_and_seeds_catalog_from_existing_recipes(tmp_path, monkeypatch):
    import sqlite3
    import app.database as database_module

    db = tmp_path / "old.db"
    monkeypatch.setattr(database_module, "DB_PATH", db)
    database_module.init_db()
    # simulate a database from before this feature
    conn = sqlite3.connect(db)
    conn.execute("INSERT INTO recipes (name) VALUES ('Oud recept')")
    conn.execute("INSERT INTO ingredients (recipe_id, name, amount, unit) VALUES (1, 'Kipfilet', '300', 'g')")
    for t in ("shopping_lines", "shopping_lists", "ingredient_aliases", "ingredient_catalog", "shop_departments"):
        conn.execute(f"DROP TABLE {t}")
    conn.commit()
    conn.close()

    database_module.init_db()
    backups = list((tmp_path / "backups").glob("*voor-boodschappenlijst*.db"))
    assert len(backups) == 1
    conn = sqlite3.connect(db)
    assert conn.execute("SELECT name FROM recipes").fetchall() == [("Oud recept",)]
    row = conn.execute("SELECT c.name, d.name FROM ingredient_catalog c JOIN shop_departments d ON d.id = c.department_id").fetchone()
    assert row == ("Kipfilet", "Vlees en vis")
    conn.close()
