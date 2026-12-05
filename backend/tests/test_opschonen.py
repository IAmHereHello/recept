"""Opschonen: proposals write nothing; execution only does what was chosen."""
import sqlite3
from datetime import date

import pytest

import app.database as database_module
from app import meals
from tests.conftest import make_recipe


@pytest.fixture(autouse=True)
def fixed_today(monkeypatch):
    monkeypatch.setattr(meals, "today", lambda: date(2026, 12, 6))


def _dump(path):
    con = sqlite3.connect(path)
    out = list(con.iterdump())
    con.close()
    return out


def test_vriezer_migration_proposal_and_execution(client, tmp_path):
    real = make_recipe(client, name="Bami", portions=4, kcal_per_portion=600)["id"]
    fake = make_recipe(client, name="Bami (uit de vriezer)", portions=2, kcal_per_portion=550,
                       protein_per_portion=30, ingredients=[])["id"]
    other = make_recipe(client, name="Soep (uit vriezer)", portions=2, ingredients=[])["id"]
    r = client.post("/import/json/planning", json={"week_start": "2026-12-06", "dagen": [
        {"datum": "2026-12-01", "diner": "Bami (uit de vriezer)"},
    ]})
    con = sqlite3.connect(database_module.DB_PATH)
    con.execute("INSERT INTO plan_slots (date, slot, recipe_id, portions_michael, portions_rachel) VALUES "
                "('2026-12-01','diner',?,1,1), ('2026-12-08','diner',?,1.5,1)", (fake, fake))
    con.commit()
    con.close()
    client.post("/import/json/vriezerplan", json={"herinneringen": [
        {"soort": "uithalen", "recept": "Bami (uit de vriezer)", "datum": "2026-12-07",
         "voor": {"datum": "2026-12-08", "vak": "diner"}}]})

    before = _dump(database_module.DB_PATH)
    v = client.get("/opschonen/vriezer/voorstel").json()
    assert _dump(database_module.DB_PATH) == before  # proposal writes nothing
    names = {x["recept"]: x for x in v["recepten"]}
    assert set(names) == {"Bami (uit de vriezer)", "Soep (uit vriezer)"}
    bami = names["Bami (uit de vriezer)"]
    assert bami["echt_recept"]["id"] == real and bami["geplande_porties"] == 2.5
    assert names["Soep (uit vriezer)"]["echt_recept"] is None
    assert bami["voorstel_item"]["kcal_per_portie"] == 550 and bami["vakken_in_het_verleden"] == 1

    res = client.post("/opschonen/vriezer/uitvoeren", json={"keuzes": [{"recept_id": fake, "porties": 3}]}).json()
    assert res["ok"], res
    assert res["backup"] and "voor-vriezer-migratie" in res["backup"]
    con = sqlite3.connect(database_module.DB_PATH)
    con.row_factory = sqlite3.Row
    item = con.execute("SELECT * FROM freezer_items WHERE name = 'Bami' AND kind = 'gerecht'").fetchone()
    assert item["portions_remaining"] == 3 and item["recipe_id"] == real
    future = con.execute("SELECT * FROM plan_slots WHERE date = '2026-12-08'").fetchone()
    assert future["recipe_id"] == real and future["freezer_item_id"] == item["id"]
    past = con.execute("SELECT * FROM plan_slots WHERE date = '2026-12-01'").fetchone()
    assert past["recipe_id"] == fake  # history untouched
    assert con.execute("SELECT archived_at FROM recipes WHERE id = ?", (fake,)).fetchone()[0]
    assert con.execute("SELECT archived_at FROM recipes WHERE id = ?", (other,)).fetchone()[0] is None
    rem = con.execute("SELECT * FROM freezer_reminders WHERE auto = 0").fetchone()
    assert rem["recipe_name"] == "Bami" and rem["link_freezer_item_id"] == item["id"] and rem["status"] == "gepland"
    assert rem["deleted"] == 0
    con.close()
    # proposal now only lists the other one
    assert [x["recept"] for x in client.get("/opschonen/vriezer/voorstel").json()["recepten"]] == ["Soep (uit vriezer)"]


def test_vriezer_migration_rejects_unknown_choice(client):
    res = client.post("/opschonen/vriezer/uitvoeren", json={"keuzes": [{"recept_id": 999}]}).json()
    assert not res["ok"] and res["fouten"]


def test_catalog_proposal_and_merge(client):
    make_recipe(client, name="A", ingredients=[
        {"name": "suiker", "amount": "50", "unit": "g", "sort_order": 0},
        {"name": "eieren", "amount": "2", "unit": "", "sort_order": 1},
        {"name": "tomaat", "amount": "1", "unit": "", "sort_order": 2}])
    make_recipe(client, name="B", ingredients=[
        {"name": "Zucker", "amount": "1", "unit": "el", "sort_order": 0},
        {"name": "Eier", "amount": "3", "unit": "", "sort_order": 1},
        {"name": "ei", "amount": "1", "unit": "", "sort_order": 2},
        {"name": "volle melk", "amount": "1", "unit": "dl", "sort_order": 3},
        {"name": "melk", "amount": "1", "unit": "dl", "sort_order": 4}])
    client.get("/shopping/catalog")
    before = _dump(database_module.DB_PATH)
    v = client.get("/opschonen/catalogus/voorstel").json()
    assert _dump(database_module.DB_PATH) == before
    groups = {g["groep"]: g for g in v["samenvoegen"]}
    assert set(groups) == {"suiker", "ei"}  # volle melk is not merged into melk
    assert {s["naam"] for s in groups["ei"]["samenvoegen"]} | {groups["ei"]["doel"]["naam"]} == {"eieren", "Eier", "ei"}
    assert v["ah_koppelen"] and v["ah_koppelen"][0]["gebruik"] >= 1

    body = {"groepen": [{"doel": g["doel"]["id"], "samenvoegen": [s["id"] for s in g["samenvoegen"]]}
                        for g in v["samenvoegen"]]}
    res = client.post("/opschonen/catalogus/uitvoeren", json=body).json()
    assert res["ok"], res
    assert client.get("/opschonen/catalogus/voorstel").json()["samenvoegen"] == []
    from app.shopping import resolve_catalog_id
    con = sqlite3.connect(database_module.DB_PATH)
    assert resolve_catalog_id(con, "Zucker") == resolve_catalog_id(con, "suiker")
    con.close()


def test_catalog_merge_rejects_overlap(client):
    make_recipe(client, name="A", ingredients=[{"name": "suiker", "amount": "1", "unit": "g", "sort_order": 0},
                                              {"name": "sugar", "amount": "1", "unit": "g", "sort_order": 1}])
    client.get("/shopping/catalog")
    g = client.get("/opschonen/catalogus/voorstel").json()["samenvoegen"][0]
    res = client.post("/opschonen/catalogus/uitvoeren", json={"groepen": [
        {"doel": g["doel"]["id"], "samenvoegen": [g["samenvoegen"][0]["id"]]},
        {"doel": g["samenvoegen"][0]["id"], "samenvoegen": [g["doel"]["id"]]}]}).json()
    assert not res["ok"]
