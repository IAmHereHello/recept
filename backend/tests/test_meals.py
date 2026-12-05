"""Core model: who eats what per slot, recipe needs, freezer reservations."""
import sqlite3
from datetime import date

import pytest

import app.database as database_module
from app import meals
from tests.conftest import make_recipe


@pytest.fixture()
def db(client):
    conn = sqlite3.connect(database_module.DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    yield conn
    conn.close()


def _slot(db, iso, slot, rid=None, pm=1, pr=1, fid=None):
    db.execute("""INSERT INTO plan_slots (date, slot, recipe_id, portions_michael, portions_rachel, freezer_item_id)
                  VALUES (?,?,?,?,?,?)""", (iso, slot, rid, pm, pr, fid))


def _freezer(db, name, qty, unit="portie", kind="gerecht", catalog_id=None, expires="2027-01-01", kcal=None):
    return db.execute("""INSERT INTO freezer_items (kind, name, portions_total, portions_remaining, unit,
                         catalog_id, frozen_at, expires_at, kcal_per_portion, estimated)
                         VALUES (?,?,?,?,?,?,'2026-11-01',?,?,1)""",
                      (kind, name, qty, qty, unit, catalog_id, expires, kcal)).lastrowid


def test_person_deviation_replaces_shared_portion(client, db):
    pasta = make_recipe(client, name="Pasta", portions=4, kcal_per_portion=600)["id"]
    salade = make_recipe(client, name="Salade", portions=2, kcal_per_portion=300)["id"]
    _slot(db, "2026-12-09", "diner", pasta, 1.5, 1)
    meals.set_person(db, "2026-12-09", "diner", "rachel", "recept", recipe_id=salade, portions=1)
    ps = db.execute("SELECT portions_rachel FROM plan_slots").fetchone()
    assert ps[0] == 0
    m = meals.slot_meals(db, "2026-12-09", "2026-12-09")
    assert [(x["person"], x["name"], x["portions"]) for x in m] == [("michael", "Pasta", 1.5), ("rachel", "Salade", 1)]
    dishes = meals.slot_dishes(db, "2026-12-09", "diner")
    assert [(d["name"], d["michael"], d["rachel"]) for d in dishes] == [("Pasta", 1.5, 0), ("Salade", 0, 1)]


def test_elders_counts_as_estimate_and_unknown(client, db):
    pasta = make_recipe(client, name="Pasta", portions=4, kcal_per_portion=600)["id"]
    _slot(db, "2026-12-09", "diner", pasta)
    meals.set_person(db, "2026-12-09", "diner", "rachel", "elders", label="Uit eten", kcal=900)
    meals.set_person(db, "2026-12-09", "lunch", "rachel", "elders", label="Kantine")
    tot = meals.day_totals(meals.slot_meals(db, "2026-12-09", "2026-12-09"))
    assert tot["michael"]["kcal_bekend"] == 600 and tot["michael"]["volledig"]
    assert tot["rachel"]["kcal_geschat"] == 900 and tot["rachel"]["onbekend"] == ["lunch"]


def test_recipe_needs_exact_portions_and_kookplan_max(client, db):
    kip = make_recipe(client, name="Kip", portions=4)["id"]
    _slot(db, "2026-12-07", "diner", kip, 2.25, 2)
    n = meals.recipe_needs(db, "2026-12-06", "2026-12-12")
    assert float(n[kip]["factor"]) == pytest.approx(4.25 / 4)
    db.execute("""INSERT INTO cook_plan_items (date, kind, recipe_id, recipe_name, recipe_key, portions)
                  VALUES ('2026-12-07','koken',?,'Kip','r1',6)""", (kip,))
    n = meals.recipe_needs(db, "2026-12-06", "2026-12-12")
    assert n[kip]["portions"] == 6 and float(n[kip]["factor"]) == pytest.approx(1.5)


def test_freezer_dish_reserved_and_returns_when_plan_changes(client, db, monkeypatch):
    monkeypatch.setattr(meals, "today", lambda: date(2026, 12, 6))
    bami = _freezer(db, "Bami", 4, kcal=550)
    _slot(db, "2026-12-08", "diner", None, 1, 1, fid=bami)
    assert meals.reserved_per_item(meals.freezer_allocations(db)) == {bami: 2}
    assert meals.slot_meals(db, "2026-12-08", "2026-12-08")[0]["name"] == "Bami"
    db.execute("DELETE FROM plan_slots")
    assert meals.reserved_per_item(meals.freezer_allocations(db)) == {}


def test_freezer_ingredient_fifo_and_book_out(client, db, monkeypatch):
    monkeypatch.setattr(meals, "today", lambda: date(2026, 12, 6))
    kip = make_recipe(client, name="Kip", portions=4, ingredients=[
        {"name": "kipfilet", "amount": "800", "unit": "g", "sort_order": 0}])["id"]
    from app.shopping import resolve_catalog_id, sync_catalog
    sync_catalog(db)
    cid = resolve_catalog_id(db, "kipfilet")
    old = _freezer(db, "Kipfilet", 300, unit="g", kind="ingredient", catalog_id=cid, expires="2026-12-20")
    new = _freezer(db, "Kipfilet", 400, unit="g", kind="ingredient", catalog_id=cid, expires="2027-02-01")
    _slot(db, "2026-12-07", "diner", kip, 1.25, 1)  # 2.25 of 4 -> 450 g
    alloc = meals.freezer_allocations(db)
    assert meals.reserved_per_item(alloc) == {old: 300, new: 150}
    db.execute("INSERT OR REPLACE INTO app_settings (key, value) VALUES ('vriezer_afgeboekt_tot', '2026-12-06')")
    assert meals.book_out_until(db, date(2026, 12, 7)) == 2
    left = {r["id"]: r["portions_remaining"] for r in db.execute("SELECT id, portions_remaining FROM freezer_items")}
    assert left == {old: 0, new: 250}
    assert meals.book_out_until(db, date(2026, 12, 7)) == 0  # idempotent
