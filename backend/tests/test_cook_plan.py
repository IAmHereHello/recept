"""Kookplan: import (update, too many portions, freezer link with
reminders), Home blocks (only today, tick off) and the 21:00 push."""
from datetime import datetime

import pytest

import app.database as database_module
from app import push
from app.routers import cook_plan, freezer_plan, planner
from tests.conftest import make_recipe

NOW = datetime(2026, 11, 29, 12, 0)  # Sunday


@pytest.fixture()
def clock(monkeypatch):
    state = {"now": NOW}
    monkeypatch.setattr(freezer_plan, "_now", lambda: state["now"])
    monkeypatch.setattr(planner, "_today", lambda: state["now"].date())
    return state


@pytest.fixture()
def sent(monkeypatch):
    log = []

    def fake_send(endpoint, p256dh, auth, data, urgency="high"):
        log.append(data)
        return push.SendResult(True, status=201)

    monkeypatch.setattr(push, "send", fake_send)
    return log


@pytest.fixture()
def recipes(client):
    return {
        "chili": make_recipe(client, name="Chili con carne met rijst"),
        "oats": make_recipe(client, name="Overnight oats met kwark en banaan"),
    }


CHILI = {"datum": "2026-11-29", "soort": "koken", "recept": "Chili con carne met rijst", "porties": 10,
         "verdeling": [
             {"bestemming": "vandaag", "vak": "diner", "michael": 1.75, "rachel": 1.5},
             {"bestemming": "bakje", "datum": "2026-11-30", "vak": "diner", "michael": 1.75, "rachel": 1.5},
             {"bestemming": "vriezer", "datum": "2026-12-02", "vak": "diner", "michael": 1.75, "rachel": 1.5},
         ]}
OATS = {"datum": "2026-11-29", "soort": "klaarzetten", "recept": "Overnight oats met kwark en banaan",
        "porties": 2.75, "notitie": "voor maandagochtend",
        "verdeling": [{"bestemming": "bakje", "datum": "2026-11-30", "vak": "ontbijt", "michael": 1.5, "rachel": 1.25}]}


def imp(client, *items, **extra):
    return client.post("/import/json/kookplan", json={"kookplan": list(items), **extra}).json()


def reminders(client):
    return client.get("/vriezerplan").json()["komend"]


def tick():
    freezer_plan.tick(database_module.DB_PATH)


def test_import_and_plain_language_lines(client, clock, recipes):
    r = imp(client, CHILI, OATS)
    assert r["ok"], r
    assert len(r["aangemaakt"]) == 2
    chili = r["items"][0]
    assert chili["regels"] == [
        "Vanavond eten: M 1¾ · R 1½",
        "Bakje ma diner: M 1¾ · R 1½",
        "Vriezer voor wo diner: M 1¾ · R 1½",
        "Over: ¼",
    ]
    assert chili["over"] == 0.25


def test_same_key_updates_instead_of_duplicating(client, clock, recipes):
    imp(client, CHILI)
    changed = dict(CHILI, porties=8, verdeling=CHILI["verdeling"][:2])
    r = imp(client, changed)
    assert r["ok"] and len(r["bijgewerkt"]) == 1 and not r["aangemaakt"]
    items = client.get("/kookplan?van=2026-11-29&tot=2026-11-29").json()["kookmomenten"]
    assert len(items) == 1 and items[0]["porties"] == 8 and len(items[0]["verdeling"]) == 2


def test_too_many_portions_is_an_error_and_nothing_saved(client, clock, recipes):
    bad = dict(CHILI, porties=9)  # verdeling is 9.75
    r = imp(client, OATS, bad)
    assert not r["ok"]
    assert any("meer dan het totaal" in f for f in r["fouten"])
    assert client.get("/kookplan?van=2026-11-29").json()["kookmomenten"] == []


def test_validation_errors(client, clock, recipes):
    r = imp(client, {"datum": "2026-11-29", "soort": "bakken", "recept": "Onbekend", "porties": 2,
                     "verdeling": [{"bestemming": "bakje", "michael": 1}, {"bestemming": "zolder"}]})
    assert not r["ok"]
    joined = " ".join(r["fouten"])
    for part in ("soort", "niet gevonden", "'bakje' heeft een 'datum'", "'bakje' heeft een 'vak'", "bestemming"):
        assert part in joined


def test_freezer_destination_makes_and_removes_reminders(client, clock, recipes):
    imp(client, CHILI)
    rs = {(r["soort"], r["datum"]): r for r in reminders(client)}
    assert set(rs) == {("invriezen", "2026-11-29"), ("uithalen", "2026-12-01")}
    assert rs[("invriezen", "2026-11-29")]["tijd"] == "21:00"
    assert rs[("invriezen", "2026-11-29")]["porties"] == 3.25
    assert rs[("uithalen", "2026-12-01")]["tijd"] == "20:00"
    assert rs[("uithalen", "2026-12-01")]["voor"] == {"datum": "2026-12-02", "vak": "diner"}

    # Freezer moves to Thursday: uithalen moves along, no leftovers.
    moved = dict(CHILI, verdeling=CHILI["verdeling"][:2] + [dict(CHILI["verdeling"][2], datum="2026-12-03")])
    imp(client, moved)
    assert {(r["soort"], r["datum"]) for r in reminders(client)} == {("invriezen", "2026-11-29"), ("uithalen", "2026-12-02")}

    # Freezer destination removed: both reminders go.
    imp(client, dict(CHILI, verdeling=CHILI["verdeling"][:2]))
    assert reminders(client) == []


def test_deleting_moment_removes_unsent_reminders_only(client, clock, recipes, sent):
    client.post("/vriezerplan/apparaten", json={"endpoint": "https://fcm.googleapis.com/x",
                                                "keys": {"p256dh": "a", "auth": "b"}})
    item = imp(client, CHILI)["items"][0]
    clock["now"] = datetime(2026, 11, 29, 21, 0)
    tick()  # invriezen sent
    assert client.delete(f"/kookplan/{item['id']}").status_code == 204
    all_rows = client.get("/export?week=2026-11-29").json()["vriezerplan"]["herinneringen"]
    assert [(r["soort"], r["status"]) for r in all_rows] == [("invriezen", "verstuurd")]


def test_delete_via_import(client, clock, recipes):
    imp(client, CHILI, OATS)
    r = imp(client, {"datum": "2026-11-29", "soort": "koken", "recept": "Chili con carne met rijst", "verwijderen": True})
    assert r["ok"]
    assert [i["soort"] for i in client.get("/kookplan?van=2026-11-29").json()["kookmomenten"]] == ["klaarzetten"]
    assert reminders(client) == []


def test_replace_days(client, clock, recipes):
    imp(client, CHILI, OATS)
    r = imp(client, OATS, vervang_dagen=True)
    assert r["ok"]
    assert [i["soort"] for i in client.get("/kookplan?van=2026-11-29").json()["kookmomenten"]] == ["klaarzetten"]


def test_home_blocks_only_today_and_tick_off(client, clock, recipes):
    assert client.get("/home").json()["kookplan"] is None
    imp(client, dict(CHILI, datum="2026-11-30"))
    assert client.get("/home").json()["kookplan"] is None  # tomorrow only
    imp(client, CHILI, OATS)
    block = client.get("/home").json()["kookplan"]
    assert [i["recept"] for i in block["koken"]] == ["Chili con carne met rijst"]
    assert [i["recept"] for i in block["klaarzetten"]] == ["Overnight oats met kwark en banaan"]
    oid = block["klaarzetten"][0]["id"]
    r = client.post(f"/kookplan/{oid}/klaar", json={"klaar": True, "persoon": "rachel"}).json()
    assert r["klaar"] and r["klaar_door"] == "rachel"
    assert client.get("/home").json()["kookplan"]["klaarzetten"][0]["klaar"]
    client.post(f"/kookplan/{oid}/klaar", json={"klaar": False})
    assert not client.get("/home").json()["kookplan"]["klaarzetten"][0]["klaar"]


def test_prep_push_at_21_when_open(client, clock, recipes, sent):
    client.post("/vriezerplan/apparaten", json={"endpoint": "https://fcm.googleapis.com/x",
                                                "keys": {"p256dh": "a", "auth": "b"}})
    imp(client, OATS)
    clock["now"] = datetime(2026, 11, 29, 20, 59)
    tick()
    assert sent == []
    clock["now"] = datetime(2026, 11, 29, 21, 0)
    tick()
    prep = [m for m in sent if m["title"] == "Klaarzetten voor morgen"]
    assert [m["body"] for m in prep] == ["Nog klaarzetten voor morgen: overnight oats met kwark en banaan (1 bakje)"]
    tick()  # once per day
    assert len([m for m in sent if m["title"] == "Klaarzetten voor morgen"]) == 1


def test_no_prep_push_when_all_ticked(client, clock, recipes, sent):
    client.post("/vriezerplan/apparaten", json={"endpoint": "https://fcm.googleapis.com/x",
                                                "keys": {"p256dh": "a", "auth": "b"}})
    oid = imp(client, OATS)["items"][0]["id"]
    client.post(f"/kookplan/{oid}/klaar", json={"klaar": True})
    clock["now"] = datetime(2026, 11, 29, 21, 0)
    tick()
    assert sent == []


def test_prep_time_setting_and_catch_up(client, clock, recipes, sent):
    client.post("/vriezerplan/apparaten", json={"endpoint": "https://fcm.googleapis.com/x",
                                                "keys": {"p256dh": "a", "auth": "b"}})
    assert client.put("/vriezerplan/instellingen", json={"klaarzetten": "20:30"}).json()["klaarzetten"] == "20:30"
    assert client.get("/vriezerplan/instellingen").json()["klaarzetten"] == "20:30"
    imp(client, OATS)
    clock["now"] = datetime(2026, 11, 29, 23, 0)  # Pi was off: 2.5 hours late, too late
    tick()
    assert sent == []
    clock["now"] = datetime(2026, 11, 30, 21, 0)  # next day: no klaarzetten moments
    tick()
    assert sent == []


def test_export_part(client, clock, recipes):
    imp(client, CHILI)
    part = client.get("/export?week=2026-11-29").json()["kookplan"]
    assert part["week_start"] == "2026-11-29"
    m = part["kookmomenten"][0]
    assert m["klaar"] is False and m["porties"] == 10 and len(m["verdeling"]) == 3
    assert m["verdeling"][1] == {"bestemming": "bakje", "datum": "2026-11-30", "vak": "diner",
                                 "michael": 1.75, "rachel": 1.5, "porties": 3.25}
