"""Vriezervoorraad API, per-person slots, elders, booking out, reminders that
follow the plan, quick rating and archived recipes (dec 2026)."""
import sqlite3
from datetime import date, datetime

import pytest

import app.database as database_module
from app import meals
from app.routers import beoordelen, freezer_plan, planner
from tests.conftest import make_recipe

WEEK = "2026-12-06"  # Sunday
NOW = datetime(2026, 12, 6, 10, 0)


@pytest.fixture()
def clock(monkeypatch):
    state = {"now": NOW}
    monkeypatch.setattr(freezer_plan, "_now", lambda: state["now"])
    monkeypatch.setattr(planner, "_today", lambda: state["now"].date())
    monkeypatch.setattr(meals, "today", lambda: state["now"].date())
    return state


@pytest.fixture()
def db(client):
    conn = sqlite3.connect(database_module.DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    yield conn
    conn.close()


def tick():
    freezer_plan.tick(database_module.DB_PATH)


def add_stock(client, **kw):
    body = {"soort": "gerecht", "naam": "Bami", "hoeveelheid": 4, "kcal_per_portie": 550, "geschat": True}
    body.update(kw)
    r = client.post("/freezer/voorraad", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def week(client):
    return client.get(f"/plan/{WEEK}").json()


def put_person(client, day, slot, person, **body):
    r = client.put(f"/plan/{WEEK}/{day}/{slot}/persoon/{person}", json=body)
    assert r.status_code == 200, r.text
    return r.json()["vak"]


# ---------------------------------------------------------------- vriezervoorraad

def test_stock_add_both_kinds_with_reservation_and_history(client, clock):
    bami = add_stock(client)
    assert bami["soort"] == "gerecht" and bami["recept_id"] is None and bami["houdbaar_tot"] == "2027-03-06"
    spinazie = add_stock(client, soort="ingredient", naam="Spinazie", hoeveelheid=450, eenheid="g",
                         kcal_per_portie=None, geschat=False)
    assert spinazie["catalogus_id"] and spinazie["catalogus_naam"] == "Spinazie"
    assert spinazie["automatisch_gebruiken"] is True and spinazie["eenheid"] == "g"

    # Planned for wednesday dinner (both): reserved, not booked yet.
    r = client.put(f"/plan/{WEEK}/wed/diner", json={"freezer_item_id": bami["id"], "portions_michael": 1,
                                                    "portions_rachel": 1})
    assert r.status_code == 200 and r.json()["recipe_id"] is None
    stock = client.get("/freezer/voorraad").json()
    item = stock["gerechten"][0]
    assert item["gereserveerd"] == 2 and item["vrij"] == 2
    assert item["reserveringen"][0]["moment"] == "wo 9 dec diner"
    assert [i["naam"] for i in stock["ingredienten"]] == ["Spinazie"]

    # The old list shows it too, with its own name.
    old = client.get("/freezer/").json()
    assert {o["recipe_name"] for o in old} == {"Bami", "Spinazie"}
    assert all(o["recipe_id"] is None for o in old)

    # Edit and take out by hand -> history.
    r = client.put(f"/freezer/voorraad/{bami['id']}", json={"hoeveelheid": 3.5, "notitie": "bakje rood"})
    assert r.json()["hoeveelheid"] == 3.5 and r.json()["totaal"] == 4 and r.json()["kcal_per_portie"] == 550
    r = client.post(f"/freezer/voorraad/{bami['id']}/uithalen", json={"hoeveelheid": 0.5, "persoon": "rachel"})
    assert r.json()["hoeveelheid"] == 3 and r.json()["geschiedenis"][0]["reden"] == "handmatig"
    assert client.post(f"/freezer/voorraad/{bami['id']}/uithalen", json={"hoeveelheid": 9}).status_code == 400
    assert len(client.get("/freezer/geschiedenis").json()["items"]) == 1


def test_stock_validation_and_recipe_link(client, clock):
    chili = make_recipe(client, name="Chili", kcal_per_portion=480, freezer_months=2)
    r = client.post("/freezer/voorraad", json={"recept": "chili", "hoeveelheid": 3})
    item = r.json()
    assert item["naam"] == "Chili" and item["kcal_per_portie"] == 480 and item["houdbaar_tot"] == "2027-02-06"
    assert client.post("/freezer/voorraad", json={"naam": "X", "hoeveelheid": 0}).status_code == 400
    assert client.post("/freezer/voorraad", json={"naam": "X", "hoeveelheid": 1, "eenheid": "kg"}).status_code == 400
    assert client.post("/freezer/voorraad", json={"hoeveelheid": 1}).status_code == 400
    _, errors, _ = meals.write_freezer_item(sqlite3.connect(database_module.DB_PATH), {"naam": "Y"})
    assert errors


def test_freezer_item_deleted_while_planned(client, clock):
    bami = add_stock(client)
    client.put(f"/plan/{WEEK}/wed/diner", json={"freezer_item_id": bami["id"]})
    rachel_item = add_stock(client, naam="Soep", hoeveelheid=2)
    put_person(client, "wed", "lunch", "rachel", soort="vriezer", vriezer_id=rachel_item["id"])
    assert client.get(f"/freezer/voorraad/{bami['id']}").json()["gepland"][0]["datum"] == "2026-12-09"
    assert client.delete(f"/freezer/voorraad/{bami['id']}").status_code == 204
    assert client.delete(f"/freezer/voorraad/{rachel_item['id']}").status_code == 204
    w = week(client)
    assert w["wed"]["diner"]["freezer_item_id"] is None and w["wed"]["diner"]["gerechten"] == []
    assert w["wed"]["lunch"]["personen"]["rachel"]["verwijderd"] is True


# ---------------------------------------------------------------- per person

def test_two_dishes_in_one_slot_and_back_to_shared(client, clock):
    pasta = make_recipe(client, name="Pasta", kcal_per_portion=600, portions=4)
    salade = make_recipe(client, name="Salade", kcal_per_portion=350, portions=2)
    client.put(f"/plan/{WEEK}/mon/diner", json={"recipe_id": pasta["id"], "portions_michael": 1.5,
                                               "portions_rachel": 1})
    vak = put_person(client, "mon", "diner", "rachel", soort="recept", recept_id=salade["id"], porties=1)
    assert vak["recipe_name"] == "Pasta" and vak["portions_rachel"] == 0
    assert vak["personen"]["michael"] is None and vak["personen"]["rachel"]["recept"] == "Salade"
    assert [(g["naam"], g["michael"], g["rachel"]) for g in vak["gerechten"]] == [("Pasta", 1.5, 0), ("Salade", 0, 1)]
    totals = week(client)["mon"]["totalen"]
    assert totals["michael"]["kcal_bekend"] == 900 and totals["rachel"]["kcal_bekend"] == 350

    # Re-saving the shared dish keeps Rachel's own dish (deviation wins).
    client.put(f"/plan/{WEEK}/mon/diner", json={"recipe_id": pasta["id"], "portions_michael": 1.5,
                                               "portions_rachel": 1, "locked": True})
    assert week(client)["mon"]["diner"]["portions_rachel"] == 0

    vak = put_person(client, "mon", "diner", "rachel", soort="gedeeld", porties=1.25)
    assert vak["personen"]["rachel"] is None and vak["portions_rachel"] == 1.25
    vak = put_person(client, "mon", "diner", "michael", soort="niets")
    assert vak["portions_michael"] == 0 and [g["naam"] for g in vak["gerechten"]] == ["Pasta"]
    assert vak["gerechten"][0]["personen"] == ["rachel"]

    # Clearing the slot clears person rows too.
    put_person(client, "mon", "diner", "michael", soort="elders", label="Pizza", kcal=900)
    client.delete(f"/plan/{WEEK}/mon/diner")
    assert week(client)["mon"]["diner"] is None


def test_elders_estimate_and_day_totals_text(client, clock):
    pasta = make_recipe(client, name="Pasta", kcal_per_portion=600)
    client.put(f"/plan/{WEEK}/tue/diner", json={"recipe_id": pasta["id"]})
    put_person(client, "tue", "diner", "rachel", soort="elders", label="Uit eten", kcal=900)
    put_person(client, "tue", "lunch", "rachel", soort="elders", label="Kantine")
    vak = week(client)["tue"]["lunch"]
    assert vak["recipe_id"] is None and vak["personen"]["rachel"]["naam"] == "Kantine"
    assert vak["portions_rachel"] == 0
    t = week(client)["tue"]["totalen"]
    assert t["tekst"] == "Michael 600 kcal · Rachel 0 + ca. 900 geschat · 1 vak onbekend"
    # Elders is not cooked: no shopping need, no kookplan.
    with sqlite3.connect(database_module.DB_PATH) as c:
        c.row_factory = sqlite3.Row
        assert set(meals.recipe_needs(c, "2026-12-06", "2026-12-12")) == {pasta["id"]}
    # Invalid input.
    r = client.put(f"/plan/{WEEK}/tue/lunch/persoon/rachel", json={"soort": "recept"})
    assert r.status_code == 400
    assert client.put(f"/plan/{WEEK}/tue/lunch/persoon/kees", json={"soort": "niets"}).status_code == 404


def test_person_freezer_dish_and_recipe_deleted(client, clock):
    pasta = make_recipe(client, name="Pasta")
    soep = make_recipe(client, name="Soep")
    client.put(f"/plan/{WEEK}/thu/lunch", json={"recipe_id": pasta["id"], "portions_michael": 0,
                                               "portions_rachel": 1})
    bami = add_stock(client)
    put_person(client, "thu", "lunch", "michael", soort="vriezer", vriezer_id=bami["id"], porties=1)
    put_person(client, "thu", "diner", "rachel", soort="recept", recept_id=soep["id"])
    vak = week(client)["thu"]["lunch"]
    assert [(g["naam"], g["soort"], g["michael"], g["rachel"]) for g in vak["gerechten"]] == [
        ("Pasta", "recept", 0, 1), ("Bami", "vriezer", 1, 0)]
    stock = client.get("/freezer/voorraad").json()["gerechten"][0]
    assert stock["gereserveerd"] == 1 and stock["reserveringen"][0]["persoon"] == "michael"
    # A deleted recipe leaves the person row without dish.
    client.delete(f"/recipes/{soep['id']}")
    assert week(client)["thu"]["diner"]["personen"]["rachel"]["verwijderd"] is True
    assert week(client)["thu"]["diner"]["gerechten"] == []


def test_swapping_dishes_between_days(client, clock):
    a = make_recipe(client, name="A")
    b = make_recipe(client, name="B")
    c = make_recipe(client, name="C")
    client.put(f"/plan/{WEEK}/mon/diner", json={"recipe_id": a["id"]})
    client.put(f"/plan/{WEEK}/tue/diner", json={"recipe_id": b["id"]})
    put_person(client, "mon", "diner", "rachel", soort="recept", recept_id=c["id"])
    # Swap: shared dishes trade days; Rachel's own dish stays on monday.
    client.put(f"/plan/{WEEK}/mon/diner", json={"recipe_id": b["id"]})
    client.put(f"/plan/{WEEK}/tue/diner", json={"recipe_id": a["id"]})
    w = week(client)
    assert [g["naam"] for g in w["mon"]["diner"]["gerechten"]] == ["B", "C"]
    assert [g["naam"] for g in w["tue"]["diner"]["gerechten"]] == ["A"]


# ---------------------------------------------------------------- booking out

def test_book_out_after_the_day_and_early_with_uithalen(client, clock):
    bami = add_stock(client)
    soep = add_stock(client, naam="Soep", hoeveelheid=3)
    client.put(f"/plan/{WEEK}/mon/diner", json={"freezer_item_id": bami["id"]})
    put_person(client, "tue", "lunch", "rachel", soort="vriezer", vriezer_id=soep["id"])
    rs = client.get("/vriezerplan").json()["komend"]
    by_name = {r["recept"]: r for r in rs}
    assert set(by_name) == {"Bami", "Soep"}
    assert by_name["Soep"]["voor"] == {"datum": "2026-12-08", "vak": "lunch"} and by_name["Soep"]["porties"] == 1
    assert by_name["Bami"]["porties"] == 2 and by_name["Bami"]["recept_id"] is None

    # Ticking the soup reminder books it out now; undo gives it back.
    client.post(f"/vriezerplan/{by_name['Soep']['id']}/status", json={"status": "gedaan"})
    assert client.get(f"/freezer/voorraad/{soep['id']}").json()["hoeveelheid"] == 2
    client.post(f"/vriezerplan/{by_name['Soep']['id']}/status", json={"status": "gepland"})
    assert client.get(f"/freezer/voorraad/{soep['id']}").json()["hoeveelheid"] == 3
    client.post(f"/vriezerplan/{by_name['Soep']['id']}/status", json={"status": "gedaan"})

    # The day after monday the tick books the bami out; ticking twice changes nothing.
    clock["now"] = datetime(2026, 12, 8, 0, 5)
    tick()
    tick()
    item = client.get(f"/freezer/voorraad/{bami['id']}").json()
    assert item["hoeveelheid"] == 2 and len(item["geschiedenis"]) == 2
    assert {h["persoon"] for h in item["geschiedenis"]} == {"michael", "rachel"}
    clock["now"] = datetime(2026, 12, 9, 0, 5)
    tick()
    assert client.get(f"/freezer/voorraad/{soep['id']}").json()["hoeveelheid"] == 2  # not twice
    with sqlite3.connect(database_module.DB_PATH) as c:
        assert c.execute("SELECT value FROM app_settings WHERE key='vriezer_afgeboekt_tot'").fetchone()[0] == "2026-12-08"


def test_freezer_suggestions_with_stock_without_recipe(client, clock):
    add_stock(client, houdbaar_tot="2026-12-10")
    s = client.post(f"/plan/suggest/{WEEK}").json()
    hits = [v for v in s.values() if v and v["from_freezer"]]
    assert len(hits) == 1 and hits[0]["id"] is None and hits[0]["name"] == "Bami"
    r = client.put(f"/plan/{WEEK}/sun/diner", json={"recipe_id": hits[0]["id"],
                                                   "freezer_item_id": hits[0]["freezer_item_id"]})
    assert r.status_code == 200
    assert not [v for v in client.post(f"/plan/suggest/{WEEK}").json().values() if v and v["from_freezer"]]


# ---------------------------------------------------------------- reminders follow the plan

def manual(client, recipe, plan_date, slot="diner", date_=None):
    r = client.post("/vriezerplan", json={"soort": "uithalen", "recept": recipe, "porties": 2,
                                          "datum": date_ or str(date.fromordinal(date.fromisoformat(plan_date).toordinal() - 1)),
                                          "voor": {"datum": plan_date, "vak": slot}})
    assert r.status_code == 201, r.text
    return r.json()


def get_reminder(client, rid):
    o = client.get("/vriezerplan").json()
    return next(r for r in o["komend"] + o["geschiedenis"] + o["vervallen"] if r["id"] == rid)


def test_manual_reminder_moves_lapses_and_comes_back(client, clock):
    chili = make_recipe(client, name="Chili")
    client.put(f"/plan/{WEEK}/wed/diner", json={"recipe_id": chili["id"]})
    r = manual(client, "Chili", "2026-12-09")
    assert r["koppeling"]["status"] == "gekoppeld"

    # Moved to friday: the reminder moves two days, same time.
    client.delete(f"/plan/{WEEK}/wed/diner")
    client.put(f"/plan/{WEEK}/fri/diner", json={"recipe_id": chili["id"]})
    m = get_reminder(client, r["id"])
    assert (m["datum"], m["tijd"], m["voor"]) == ("2026-12-10", r["tijd"], {"datum": "2026-12-11", "vak": "diner"})
    assert "vrijdag diner" in m["tekst"]

    # Gone: vervallen (hidden from komend, kept), not sent.
    client.delete(f"/plan/{WEEK}/fri/diner")
    o = client.get("/vriezerplan").json()
    assert r["id"] not in [x["id"] for x in o["komend"]]
    assert [x["id"] for x in o["vervallen"]] == [r["id"]]
    assert client.get("/vriezerplan/koppelingen").json()["vervallen"][0]["id"] == r["id"]

    # Back in its own slot: restored.
    client.put(f"/plan/{WEEK}/fri/diner", json={"recipe_id": chili["id"]})
    assert get_reminder(client, r["id"])["koppeling"]["status"] == "gekoppeld"


def test_unmatched_and_done_reminders_are_untouched(client, clock):
    chili = make_recipe(client, name="Chili")
    soep = make_recipe(client, name="Soep")
    client.put(f"/plan/{WEEK}/wed/diner", json={"recipe_id": chili["id"]})
    other = manual(client, "Soep", "2026-12-09")       # not what is in the slot
    done = manual(client, "Chili", "2026-12-09", date_="2026-12-07")
    assert other["koppeling"]["status"] == "niet_gekoppeld"
    client.post(f"/vriezerplan/{done['id']}/status", json={"status": "gedaan"})
    client.delete(f"/plan/{WEEK}/wed/diner")
    client.put(f"/plan/{WEEK}/thu/diner", json={"recipe_id": chili["id"]})
    a, b = get_reminder(client, other["id"]), get_reminder(client, done["id"])
    assert (a["datum"], a["voor"]["datum"], a["koppeling"]["status"]) == ("2026-12-08", "2026-12-09", "niet_gekoppeld")
    assert (b["datum"], b["status"], b["voor"]["datum"]) == ("2026-12-07", "gedaan", "2026-12-09")
    assert soep


def test_first_sync_links_existing_reminders_only_on_exact_match(client, clock, db):
    """Current week as deployed: hand-made reminders without link columns."""
    chili = make_recipe(client, name="Chili (uit de vriezer)")
    stamppot = make_recipe(client, name="Stamppot")
    client.put(f"/plan/{WEEK}/wed/diner", json={"recipe_id": chili["id"]})
    client.put(f"/plan/{WEEK}/thu/diner", json={"recipe_id": stamppot["id"]})
    db.execute("DELETE FROM app_settings WHERE key = ?", (freezer_plan.FIRST_LINK_KEY,))
    for name, rid, d, pd in [("Chili (uit de vriezer)", chili["id"], "2026-12-08", "2026-12-09"),
                             ("Stamppot", stamppot["id"], "2026-12-08", "2026-12-10"),   # wrong slot day
                             ("Chili (uit de vriezer)", chili["id"], "2026-12-11", None)]:
        db.execute("""INSERT INTO freezer_reminders (kind, recipe_id, recipe_name, recipe_key, date, time, text,
                      plan_date, plan_slot, source) VALUES ('uithalen', ?, ?, ?, ?, '20:00', 't', ?, ?, 'import')""",
                   (rid, name, f"id:{rid}", d, pd, "diner" if pd else None))
    db.execute("UPDATE freezer_reminders SET plan_date = '2026-12-11' WHERE recipe_name = 'Stamppot'")
    db.commit()
    rep = client.get("/vriezerplan/koppelingen").json()
    assert rep["eerste_koppeling"]["gekoppeld"] == 1 and rep["eerste_koppeling"]["niet_gekoppeld"] == 2
    assert [r["recept"] for r in rep["gekoppeld"]] == ["Chili (uit de vriezer)"]
    # Nothing moved or removed.
    rows = db.execute("SELECT date, plan_date, status, deleted FROM freezer_reminders ORDER BY id").fetchall()
    assert [tuple(r) for r in rows] == [("2026-12-08", "2026-12-09", "gepland", 0),
                                        ("2026-12-08", "2026-12-11", "gepland", 0),
                                        ("2026-12-11", None, "gepland", 0)]
    tick()
    assert db.execute("SELECT COUNT(*) FROM freezer_reminders").fetchone()[0] == 3


# ---------------------------------------------------------------- beoordelen

def test_rating_request_for_own_recipe_only_for_that_person(client, clock, db):
    pasta = make_recipe(client, name="Pasta")
    salade = make_recipe(client, name="Salade")
    client.put(f"/plan/{WEEK}/sun/diner", json={"recipe_id": pasta["id"]})
    put_person(client, "sun", "diner", "rachel", soort="recept", recept_id=salade["id"])
    put_person(client, "sun", "lunch", "michael", soort="elders", label="Werk")
    sid = db.execute("""INSERT INTO cook_sessions (recipe_id, cooked_at, cooked_by, cooking_mode, current_step,
                        finished_at) VALUES (?, '2026-12-06T16:00:00+00:00', 'michael', 1, 0,
                        '2026-12-06T17:00:00+00:00')""", (salade["id"],)).lastrowid
    db.commit()
    s = beoordelen._session(db, sid)
    info = beoordelen.session_moments(db, s)
    assert info["source"] == "planner"
    assert beoordelen.person_moments(info, "rachel") == [("2026-12-06", "diner")]
    assert beoordelen.person_moments(info, "michael") == []


def test_quick_rating_card_flow(client, clock, db):
    yoghurt = make_recipe(client, name="Yoghurt")
    client.put(f"/plan/{WEEK}/sun/ontbijt", json={"recipe_id": yoghurt["id"]})
    client.put(f"/plan/{WEEK}/sun/lunch", json={"recipe_id": yoghurt["id"], "portions_michael": 0})
    # Before the ask time of ontbijt (10:00) nothing; at 10:00 the card is there.
    clock["now"] = datetime(2026, 12, 6, 9, 30)
    assert client.get("/beoordelen/snel?persoon=michael").json()["items"] == []
    clock["now"] = datetime(2026, 12, 6, 14, 30)
    items = client.get("/beoordelen/snel?persoon=michael").json()["items"]
    assert [(i["vak"], i["recept"]) for i in items] == [("ontbijt", "Yoghurt")]
    r = client.post("/beoordelen/snel", json={"persoon": "michael", "recept_id": yoghurt["id"], "vak": "ontbijt",
                                              "sterren": 4})
    assert r.status_code == 200 and r.json()["nieuwe_sessie"] is True
    assert client.get("/beoordelen/snel?persoon=michael").json()["items"] == []
    # Same day again: same session, rating updated.
    r2 = client.post("/beoordelen/snel", json={"persoon": "michael", "recept_id": yoghurt["id"], "vak": "ontbijt",
                                               "sterren": 5})
    assert r2.json()["sessie_id"] == r.json()["sessie_id"] and r2.json()["nieuwe_sessie"] is False
    assert db.execute("SELECT stars FROM ratings").fetchall()[0][0] == 5
    # Rachel: no pop-up from the new session, but the card for her lunch/ontbijt.
    assert client.get("/sessions/pending/rachel").json() == []
    rachel = client.get("/beoordelen/snel?persoon=rachel").json()["items"]
    assert {(i["vak"]) for i in rachel} == {"ontbijt", "lunch"}
    client.post("/beoordelen/snel/verbergen", json={"persoon": "rachel", "vak": "lunch"})
    assert [i["vak"] for i in client.get("/beoordelen/snel?persoon=rachel").json()["items"]] == ["ontbijt"]
    assert client.post("/beoordelen/snel", json={"persoon": "rachel", "recept_id": yoghurt["id"], "vak": "lunch",
                                                 "sterren": 7}).status_code == 400


# ---------------------------------------------------------------- archive

def test_archived_recipes_hidden_from_list_and_suggestions(client, clock):
    keep = make_recipe(client, name="Echt")
    old = make_recipe(client, name="Chili (uit de vriezer)")
    r = client.post(f"/recipes/{old['id']}/archive")
    assert r.status_code == 200 and r.json()["archived_at"]
    assert [x["name"] for x in client.get("/recipes/").json()] == ["Echt"]
    assert [x["name"] for x in client.get("/recipes/?archived=true").json()] == ["Chili (uit de vriezer)"]
    assert len(client.get("/recipes/?include_archived=true").json()) == 2
    names = {v["name"] for v in client.post(f"/plan/suggest/{WEEK}").json().values() if v}
    assert names == {"Echt"}
    assert client.get(f"/recipes/{old['id']}").status_code == 200
    client.post(f"/recipes/{old['id']}/unarchive")
    assert len(client.get("/recipes/").json()) == 2
    assert keep


def test_kookplan_two_recipes_in_one_slot(client, clock, db):
    """Michael and Rachel eat different bakjes in the same slot: each cook
    session asks only the person who eats it; reminders per recipe."""
    pasta = make_recipe(client, name="Pasta")
    curry = make_recipe(client, name="Curry")
    client.put(f"/plan/{WEEK}/mon/lunch", json={"recipe_id": pasta["id"], "portions_rachel": 0})
    put_person(client, "mon", "lunch", "rachel", soort="recept", recept_id=curry["id"])
    r = client.post("/import/json/kookplan", json={"kookplan": [
        {"datum": "2026-12-06", "soort": "koken", "recept": "Pasta", "porties": 2, "verdeling": [
            {"bestemming": "bakje", "datum": "2026-12-07", "vak": "lunch", "michael": 1},
            {"bestemming": "vriezer", "datum": "2026-12-10", "vak": "lunch", "michael": 1}]},
        {"datum": "2026-12-06", "soort": "koken", "recept": "Curry", "porties": 2, "verdeling": [
            {"bestemming": "bakje", "datum": "2026-12-07", "vak": "lunch", "rachel": 1},
            {"bestemming": "vriezer", "datum": "2026-12-10", "vak": "lunch", "rachel": 1}]}]})
    assert not r.json()["fouten"], r.json()
    rs = [x for x in client.get("/vriezerplan").json()["komend"] if x["soort"] == "uithalen"]
    assert sorted(x["recept"] for x in rs) == ["Curry", "Pasta"]
    for rid, eater, other in ((pasta["id"], "michael", "rachel"), (curry["id"], "rachel", "michael")):
        sid = db.execute("""INSERT INTO cook_sessions (recipe_id, cooked_at, cooked_by, cooking_mode, current_step,
                            finished_at) VALUES (?, '2026-12-06T15:00:00+00:00', NULL, 1, 0,
                            '2026-12-06T16:00:00+00:00')""", (rid,)).lastrowid
        info = beoordelen.session_moments(db, beoordelen._session(db, sid))
        assert info["source"] == "kookplan"
        assert beoordelen.person_moments(info, eater)[0] == ("2026-12-07", "lunch")
        assert beoordelen.person_moments(info, other) == []


def test_planner_eaten_button_books_out_once(client, clock):
    bami = add_stock(client)
    client.put(f"/plan/{WEEK}/sun/diner", json={"freezer_item_id": bami["id"]})
    r = client.post(f"/freezer/voorraad/{bami['id']}/afboeken", json={"datum": "2026-12-06", "vak": "diner"})
    assert r.json()["afgeboekt"] == 2 and r.json()["hoeveelheid"] == 2
    clock["now"] = datetime(2026, 12, 7, 1, 0)
    tick()
    assert client.get(f"/freezer/voorraad/{bami['id']}").json()["hoeveelheid"] == 2


def test_imported_reminder_links_by_freezer_item_name(client, clock):
    chili = make_recipe(client, name="Chili")
    bami = add_stock(client)  # freezer dish without recipe, named Bami
    client.put(f"/plan/{WEEK}/wed/diner", json={"freezer_item_id": bami["id"]})
    make_recipe(client, name="Bami")  # the import needs a known recipe title
    r = client.post("/import/json/vriezerplan", json={"herinneringen": [
        {"soort": "uithalen", "recept": "Bami", "datum": "2026-12-08", "voor": {"datum": "2026-12-09", "vak": "diner"}},
        {"soort": "uithalen", "recept": "Chili", "datum": "2026-12-08", "voor": {"datum": "2026-12-09", "vak": "diner"}},
    ]}).json()
    assert not r["fouten"], r
    by = {x["recept"]: x for x in r["items"]}
    assert by["Bami"]["koppeling"]["status"] == "gekoppeld"
    assert by["Chili"]["koppeling"]["status"] == "niet_gekoppeld"
    assert chili
