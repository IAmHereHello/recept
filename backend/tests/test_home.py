"""GET /home: the data behind the Home page."""
from datetime import date

import app.routers.planner as planner_module
import app.routers.points as points_module
import app.routers.weight as weight_module
from tests.conftest import make_recipe

SATURDAY = date(2026, 11, 28)  # week 2026-11-22 .. 2026-11-28
MONDAY = date(2026, 11, 23)
WEEK = "2026-11-22"


def freeze(monkeypatch, d):
    for m in (planner_module, points_module, weight_module):
        monkeypatch.setattr(m, "_today", lambda d=d: d)


def acts(client):
    return {a["naam"]: a for a in client.get("/points/overview").json()["instellingen"]["activiteiten"]}


def add(client, person, activity, day):
    resp = client.post("/points/entries", json={"person": person, "activity_id": acts(client)[activity]["id"], "date": day})
    assert resp.status_code == 201, resp.text


def weigh(client, person, day, kg):
    resp = client.post(f"/weight/measurements/{person}", json={"measured_on": day, "weight_kg": kg})
    assert resp.status_code == 201, resp.text


def plan(client, day, slot, rid, m=1, r=1):
    resp = client.put(f"/plan/{WEEK}/{day}/{slot}", json={
        "week_start": WEEK, "day": day, "recipe_id": rid, "locked": False,
        "portions_michael": m, "portions_rachel": r})
    assert resp.status_code == 200, resp.text


def home(client):
    resp = client.get("/home")
    assert resp.status_code == 200, resp.text
    return resp.json()


# ---------------------------------------------------------------- points

def test_points_block_weekbonus_text_and_milestone(client, monkeypatch):
    freeze(monkeypatch, MONDAY)
    add(client, "michael", "Judo", "2026-11-22")
    add(client, "michael", "Sportschool", "2026-11-23")
    add(client, "rachel", "Sportschool", "2026-11-23")
    p = home(client)["punten"]
    assert p["sport_deze_week"] == {"michael": 2, "rachel": 1}
    assert p["weekbonus"]["nog"] == {"michael": 0, "rachel": 1}
    assert p["weekbonus"]["tekst"] == "Weekbonus: Rachel nog 1×"
    assert p["teamtotaal"] == 30
    nxt = p["volgende_mijlpaal"]
    assert nxt["punten"] > 30 and nxt["nog_nodig"] == nxt["punten"] - 30
    assert all(a["actief"] for a in p["activiteiten"]) and p["activiteiten"]


def test_points_block_nobody_sported_and_bonus_reached(client, monkeypatch):
    freeze(monkeypatch, MONDAY)
    assert home(client)["punten"]["weekbonus"]["tekst"] == "Weekbonus: Michael nog 2×, Rachel nog 2×"
    for who in ("michael", "rachel"):
        add(client, who, "Judo", "2026-11-22")
        add(client, who, "Sportschool", "2026-11-23")
    wb = home(client)["punten"]["weekbonus"]
    assert wb["behaald"] and wb["tekst"].startswith("Weekbonus binnen")


# ---------------------------------------------------------------- weigh reminder

def test_weigh_reminder_only_on_saturday(client, monkeypatch):
    freeze(monkeypatch, MONDAY)
    assert home(client)["weeg_herinnering"] is None
    freeze(monkeypatch, SATURDAY)
    names = [p["persoon"] for p in home(client)["weeg_herinnering"]["personen"]]
    assert names == ["michael", "rachel"]


def test_weigh_reminder_only_for_who_has_not_weighed_and_gone_when_both_did(client, monkeypatch):
    freeze(monkeypatch, SATURDAY)
    weigh(client, "michael", "2026-11-15", 90)  # previous week does not count
    weigh(client, "michael", "2026-11-24", 89.5)
    assert [p["persoon"] for p in home(client)["weeg_herinnering"]["personen"]] == ["rachel"]
    weigh(client, "rachel", "2026-11-28", 70)
    assert home(client)["weeg_herinnering"] is None


# ---------------------------------------------------------------- today

def test_today_lists_only_filled_slots_with_kcal(client, monkeypatch):
    freeze(monkeypatch, MONDAY)
    pasta = make_recipe(client, name="Pasta", kcal_per_portion=500)
    yoghurt = make_recipe(client, name="Yoghurt", kcal_per_portion=200)
    plan(client, "mon", "diner", pasta["id"], m=1.5, r=1)
    plan(client, "mon", "ontbijt", yoghurt["id"], m=1, r=0)
    plan(client, "tue", "lunch", pasta["id"])  # another day: not shown
    menu = home(client)["menu"]
    assert menu["datum"] == "2026-11-23"
    assert [v["vak"] for v in menu["vakken"]] == ["ontbijt", "diner"]
    diner = menu["vakken"][1]
    assert diner["recept"] == "Pasta" and diner["porties_michael"] == 1.5 and diner["kcal_michael"] == 750
    assert menu["totaal"] == {"kcal_michael": 950, "kcal_rachel": 500, "onvolledig": False}


def test_today_incomplete_kcal(client, monkeypatch):
    freeze(monkeypatch, MONDAY)
    known = make_recipe(client, name="Bekend", kcal_per_portion=400)
    unknown = make_recipe(client, name="Onbekend")
    plan(client, "mon", "lunch", known["id"])
    plan(client, "mon", "diner", unknown["id"])
    menu = home(client)["menu"]
    assert menu["totaal"]["onvolledig"] is True and menu["totaal"]["kcal_michael"] == 400
    assert menu["vakken"][1]["kcal_michael"] is None


def test_today_nothing_planned(client, monkeypatch):
    freeze(monkeypatch, MONDAY)
    menu = home(client)["menu"]
    assert menu["vakken"] == [] and menu["totaal"] is None


# ---------------------------------------------------------------- fitness + shopping

def test_fitness_block(client, monkeypatch):
    freeze(monkeypatch, SATURDAY)
    weigh(client, "michael", "2026-11-08", 92)
    weigh(client, "michael", "2026-11-24", 90.5)
    f = {p["persoon"]: p for p in home(client)["fitness"]["personen"]}
    assert f["michael"]["huidig_kg"] == 90.5 and f["michael"]["kwijt_kg"] == 1.5
    assert f["rachel"]["huidig_kg"] is None and f["rachel"]["kwijt_kg"] is None


def test_shopping_count_does_not_create_a_list(client, monkeypatch):
    freeze(monkeypatch, MONDAY)
    r = make_recipe(client, name="Soep", ingredients=[
        {"name": "Ui", "amount": "1", "unit": None, "sort_order": 0},
        {"name": "Wortel", "amount": "2", "unit": None, "sort_order": 1},
    ])
    plan(client, "wed", "diner", r["id"])
    b = home(client)["boodschappen"]
    assert b["van"] == WEEK and b["open"] == 2
    import sqlite3
    import app.database as database_module
    conn = sqlite3.connect(database_module.DB_PATH)
    assert conn.execute("SELECT COUNT(*) FROM shopping_lists").fetchone()[0] == 0
    # Once the list exists, ticked lines no longer count.
    data = client.get("/shopping/list").json()
    client.put(f"/shopping/lines/{data['regels'][0]['id']}", json={"afgevinkt": True})
    assert home(client)["boodschappen"]["open"] == 1
