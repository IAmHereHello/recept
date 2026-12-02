"""Beoordelen na het eten: eat moment from planner and kookplan, first time
ever for ontbijt/snack, only who eats, "niet gegeten" moves on or expires,
one combined push per moment, switching kinds off per phone, pop-up only
after the eat moment, export format."""
import sqlite3
from datetime import datetime, timezone

import pytest

import app.database as database_module
from app import push
from app.routers import freezer_plan, planner
from tests.conftest import make_recipe

TZ = freezer_plan.TZ
SUNDAY = datetime(2026, 11, 29, 12, 0)


@pytest.fixture()
def clock(monkeypatch):
    state = {"now": SUNDAY}
    monkeypatch.setattr(freezer_plan, "_now", lambda: state["now"])
    monkeypatch.setattr(planner, "_today", lambda: state["now"].date())
    return state


@pytest.fixture()
def sent(monkeypatch):
    log = []

    def fake_send(endpoint, p256dh, auth, data, urgency="high"):
        log.append((endpoint, data))
        return push.SendResult(True, status=201)

    monkeypatch.setattr(push, "send", fake_send)
    return log


def subscribe(client, person):
    endpoint = f"https://fcm.googleapis.com/fcm/send/{person}"
    r = client.post("/vriezerplan/apparaten", json={
        "endpoint": endpoint, "keys": {"p256dh": "x", "auth": "y"}, "persoon": person, "naam": "Android"})
    assert r.status_code == 201
    return endpoint


def utc(local: datetime) -> str:
    return local.replace(tzinfo=TZ).astimezone(timezone.utc).isoformat()


def cook(recipe_id, start: datetime, end: datetime, by="michael", cooking_mode=1) -> int:
    """A finished cook session, times given as Amsterdam wall clock."""
    conn = sqlite3.connect(database_module.DB_PATH)
    sid = conn.execute(
        """INSERT INTO cook_sessions (recipe_id, cooked_at, cooked_by, cooking_mode, current_step, finished_at)
           VALUES (?,?,?,?,0,?)""", (recipe_id, utc(start), by, cooking_mode, utc(end))).lastrowid
    conn.commit()
    conn.close()
    return sid


def plan(client, recipe_id, day, slot, m=1, r=1):
    resp = client.put(f"/plan/2026-11-29/{day}/{slot}", json={
        "recipe_id": recipe_id, "portions_michael": m, "portions_rachel": r})
    assert resp.status_code == 200, resp.text


def requests(sid):
    conn = sqlite3.connect(database_module.DB_PATH)
    conn.row_factory = sqlite3.Row
    rows = {r["person"]: dict(r) for r in conn.execute("SELECT * FROM rating_requests WHERE cook_session_id=?", (sid,))}
    conn.close()
    return rows


def pending(client, person):
    return client.get(f"/sessions/pending/{person}").json()


def tick():
    freezer_plan.tick(database_module.DB_PATH)


CHILI_PLAN = {"datum": "2026-11-29", "soort": "koken", "recept": "Chili", "porties": 8, "verdeling": [
    {"bestemming": "vandaag", "vak": "diner", "michael": 1.5, "rachel": 0},
    {"bestemming": "bakje", "datum": "2026-11-30", "vak": "lunch", "michael": 1, "rachel": 1},
    {"bestemming": "vriezer", "datum": "2026-12-02", "vak": "diner", "michael": 1.5, "rachel": 1.5},
]}


# ---------------------------------------------------------------- eat moment

def test_eat_moment_from_planner_and_popup_only_after_it(client, clock):
    salad = make_recipe(client, name="Couscoussalade")
    plan(client, salad["id"], "mon", "lunch")
    plan(client, salad["id"], "tue", "lunch")
    sid = cook(salad["id"], datetime(2026, 11, 29, 15, 0), datetime(2026, 11, 29, 16, 0))

    clock["now"] = datetime(2026, 11, 29, 21, 0)
    assert pending(client, "michael") == []  # cooked, not eaten yet
    rq = requests(sid)
    assert rq["michael"]["eat_date"] == "2026-11-30" and rq["michael"]["eat_slot"] == "lunch"
    assert rq["michael"]["due_at"] == "2026-11-30 14:00" and rq["michael"]["source"] == "planner"

    clock["now"] = datetime(2026, 11, 30, 13, 59)
    assert pending(client, "rachel") == []
    clock["now"] = datetime(2026, 11, 30, 14, 0)
    p = pending(client, "rachel")
    assert len(p) == 1 and p[0]["eetmoment"] == "vandaag lunch" and p[0]["eet_vak"] == "lunch"


def test_planner_change_before_eating_moves_the_moment(client, clock):
    salad = make_recipe(client, name="Couscoussalade")
    plan(client, salad["id"], "tue", "lunch")
    sid = cook(salad["id"], datetime(2026, 11, 29, 15, 0), datetime(2026, 11, 29, 16, 0))
    pending(client, "michael")
    assert requests(sid)["michael"]["eat_date"] == "2026-12-01"
    plan(client, salad["id"], "mon", "diner")
    pending(client, "michael")
    assert (requests(sid)["michael"]["eat_date"], requests(sid)["michael"]["eat_slot"]) == ("2026-11-30", "diner")


def test_eat_moment_from_kookplan_per_person(client, clock):
    chili = make_recipe(client, name="Chili")
    assert client.post("/import/json/kookplan", json={"kookplan": [CHILI_PLAN]}).json()["ok"]
    plan(client, chili["id"], "sun", "diner")  # planner too, but the kookplan wins
    sid = cook(chili["id"], datetime(2026, 11, 29, 17, 0), datetime(2026, 11, 29, 18, 30))
    pending(client, "michael")
    rq = requests(sid)
    assert (rq["michael"]["eat_date"], rq["michael"]["eat_slot"], rq["michael"]["due_at"]) == \
        ("2026-11-29", "diner", "2026-11-29 20:30")
    # Rachel has no portions tonight: her first moment is the lunch box on Monday.
    assert (rq["rachel"]["eat_date"], rq["rachel"]["eat_slot"]) == ("2026-11-30", "lunch")
    assert rq["michael"]["source"] == "kookplan"


def test_session_without_planner_slot_uses_start_time_or_finish(client, clock):
    soup = make_recipe(client, name="Soep")
    sid = cook(soup["id"], datetime(2026, 11, 29, 17, 0), datetime(2026, 11, 29, 18, 0))
    late = cook(soup["id"], datetime(2026, 11, 29, 19, 50), datetime(2026, 11, 29, 21, 10))
    pending(client, "michael")
    assert requests(sid)["michael"]["eat_slot"] == "diner" and requests(sid)["michael"]["due_at"] == "2026-11-29 20:30"
    assert requests(late)["rachel"]["due_at"] == "2026-11-29 21:10"  # finished after 20:30: right after finishing
    assert requests(sid)["michael"]["source"] == "starttijd"


def test_finish_does_not_fill_todays_diner_when_planned_later(client, clock, monkeypatch):
    from app.routers import sessions
    monkeypatch.setattr(sessions, "_now", lambda: utc(datetime(2026, 11, 29, 16, 0)))
    salad = make_recipe(client, name="Couscoussalade")
    plan(client, salad["id"], "mon", "lunch")
    s = client.post("/sessions/", json={"recipe_id": salad["id"], "cooked_by": "michael", "cooking_mode": True,
                                        "cooked_at": utc(datetime(2026, 11, 29, 15, 0))}).json()
    assert client.post(f"/sessions/{s['id']}/finish").status_code == 200
    week = client.get("/plan/2026-11-29").json()
    assert not (week["sun"]["diner"] and week["sun"]["diner"].get("recipe_id"))


# ---------------------------------------------------------------- who, first time ever

def test_only_who_eats_gets_the_question_and_push(client, clock, sent):
    stew = make_recipe(client, name="Stoof")
    plan(client, stew["id"], "sun", "diner", m=1.5, r=0)
    subscribe(client, "michael")
    subscribe(client, "rachel")
    sid = cook(stew["id"], datetime(2026, 11, 29, 16, 0), datetime(2026, 11, 29, 18, 0))
    clock["now"] = datetime(2026, 11, 29, 20, 30)
    tick()
    rq = requests(sid)
    assert rq["rachel"]["status"] == "niet_van_toepassing" and rq["michael"]["status"] == "open"
    assert [e for e, _ in sent] == ["https://fcm.googleapis.com/fcm/send/michael"]
    assert pending(client, "rachel") == []


def test_breakfast_and_snack_only_first_time_ever(client, clock):
    oats = make_recipe(client, name="Overnight oats")
    plan(client, oats["id"], "mon", "ontbijt")
    first = cook(oats["id"], datetime(2026, 11, 29, 20, 0), datetime(2026, 11, 29, 20, 15))
    clock["now"] = datetime(2026, 11, 30, 10, 0)
    assert len(pending(client, "michael")) == 1
    client.post(f"/sessions/{first}/rate", json={"user": "michael", "stars": 4})

    plan(client, oats["id"], "wed", "ontbijt")
    second = cook(oats["id"], datetime(2026, 11, 30, 20, 0), datetime(2026, 11, 30, 20, 15))
    clock["now"] = datetime(2026, 12, 2, 11, 0)
    pending(client, "michael")
    rq = requests(second)
    assert rq["michael"]["status"] == "niet_van_toepassing" and rq["michael"]["reason"] == "al_eerder_beoordeeld"
    # Rachel never rated it, but still has the open question of the first time: no second one.
    assert rq["rachel"]["status"] == "niet_van_toepassing"
    assert [p["id"] for p in pending(client, "rachel")] == [first]


def test_lunch_is_asked_again_for_every_cook_session(client, clock):
    salad = make_recipe(client, name="Couscoussalade")
    plan(client, salad["id"], "mon", "lunch")
    first = cook(salad["id"], datetime(2026, 11, 29, 15, 0), datetime(2026, 11, 29, 16, 0))
    clock["now"] = datetime(2026, 11, 30, 15, 0)
    client.post(f"/sessions/{first}/rate", json={"user": "michael", "stars": 3.5})
    plan(client, salad["id"], "thu", "lunch")
    second = cook(salad["id"], datetime(2026, 12, 2, 15, 0), datetime(2026, 12, 2, 16, 0))
    clock["now"] = datetime(2026, 12, 3, 14, 0)
    assert [p["id"] for p in pending(client, "michael")] == [second]


def test_leftovers_of_same_session_give_no_new_question(client, clock):
    chili = make_recipe(client, name="Chili")
    client.post("/import/json/kookplan", json={"kookplan": [CHILI_PLAN]})
    sid = cook(chili["id"], datetime(2026, 11, 29, 17, 0), datetime(2026, 11, 29, 18, 30))
    clock["now"] = datetime(2026, 11, 29, 20, 30)
    client.post(f"/sessions/{sid}/rate", json={"user": "michael", "stars": 4})
    clock["now"] = datetime(2026, 12, 2, 21, 0)  # after the lunch box and the freezer portion
    assert pending(client, "michael") == []


# ---------------------------------------------------------------- niet gegeten

def test_not_eaten_moves_to_next_moment_then_expires(client, clock, sent):
    chili = make_recipe(client, name="Chili")
    client.post("/import/json/kookplan", json={"kookplan": [CHILI_PLAN]})
    subscribe(client, "rachel")
    sid = cook(chili["id"], datetime(2026, 11, 29, 17, 0), datetime(2026, 11, 29, 18, 30))
    clock["now"] = datetime(2026, 11, 30, 14, 0)
    tick()
    assert len(sent) == 1
    rid = pending(client, "rachel")[0]["request_id"]

    out = client.post(f"/beoordelen/{rid}/niet-gegeten").json()
    assert out["status"] == "niet_gegeten_doorgeschoven"
    assert (out["eet_datum"], out["eet_vak"], out["vragen_vanaf"]) == ("2026-12-02", "diner", "2026-12-02 20:30")
    assert pending(client, "rachel") == []
    clock["now"] = datetime(2026, 12, 2, 20, 30)
    tick()
    assert len(sent) == 2 and sent[-1][1]["body"] == "Hoe was de chili?"  # new moment, new push
    assert len(pending(client, "rachel")) == 1

    out = client.post(f"/beoordelen/{rid}/niet-gegeten").json()
    assert out["status"] == "vervallen" and out["rating"] is None
    assert pending(client, "rachel") == []
    assert client.get(f"/recipes/{chili['id']}").json()["avg_rating"] is None  # does not count
    assert client.post(f"/beoordelen/{rid}/niet-gegeten").status_code == 400


# ---------------------------------------------------------------- push

def test_one_combined_push_per_moment_and_no_second_push(client, clock, sent):
    salad = make_recipe(client, name="Couscoussalade")
    pesto = make_recipe(client, name="Pasta pesto")
    plan(client, salad["id"], "mon", "lunch")
    client.put("/plan/2026-11-29/mon/lunch", json={"recipe_id": salad["id"], "portions_michael": 1,
                                                   "portions_rachel": 1, "side_ids": [pesto["id"]]})
    conn = sqlite3.connect(database_module.DB_PATH)
    conn.execute("INSERT OR IGNORE INTO plan_slot_sides (date, slot, recipe_id) VALUES ('2026-11-30','lunch',?)",
                 (pesto["id"],))
    conn.commit()
    conn.close()
    subscribe(client, "michael")
    cook(salad["id"], datetime(2026, 11, 29, 15, 0), datetime(2026, 11, 29, 16, 0))
    cook(pesto["id"], datetime(2026, 11, 29, 16, 0), datetime(2026, 11, 29, 16, 30))

    clock["now"] = datetime(2026, 11, 30, 13, 59)
    tick()
    assert sent == []
    clock["now"] = datetime(2026, 11, 30, 14, 0)
    tick()
    assert len(sent) == 1
    msg = sent[0][1]
    assert msg["body"] == "Hoe waren de couscoussalade en de pasta pesto?"
    assert msg["url"] == "/beoordelen?persoon=michael&datum=2026-11-30&vak=lunch"
    screen = client.get("/beoordelen/open", params={"persoon": "michael", "datum": "2026-11-30", "vak": "lunch"}).json()
    assert [i["recept"] for i in screen["items"]] == ["Couscoussalade", "Pasta pesto"]

    clock["now"] = datetime(2026, 11, 30, 18, 0)
    tick()
    assert len(sent) == 1  # no answer: no second push, the pop-up stays
    assert len(pending(client, "michael")) == 2

    r = client.post(f"/beoordelen/{screen['items'][0]['id']}/sterren", json={"sterren": 4.5})
    assert r.status_code == 200 and r.json()["status"] == "beoordeeld" and r.json()["rating"] == 4.5
    assert client.post(f"/beoordelen/{screen['items'][1]['id']}/sterren", json={"sterren": 4.25}).status_code == 400


def test_missed_by_more_than_two_hours_is_not_pushed_and_snack_never(client, clock, sent):
    salad = make_recipe(client, name="Couscoussalade")
    nuts = make_recipe(client, name="Notenmix")
    plan(client, salad["id"], "mon", "lunch")
    plan(client, nuts["id"], "mon", "snack")
    subscribe(client, "michael")
    cook(salad["id"], datetime(2026, 11, 29, 15, 0), datetime(2026, 11, 29, 16, 0))
    cook(nuts["id"], datetime(2026, 11, 29, 16, 0), datetime(2026, 11, 29, 16, 10))
    clock["now"] = datetime(2026, 11, 30, 16, 1)
    tick()
    assert sent == []
    assert {p["recipe_name"] for p in pending(client, "michael")} == {"Couscoussalade", "Notenmix"}


def test_notification_kinds_per_phone(client, clock, sent):
    endpoint = subscribe(client, "michael")
    kinds = client.post("/vriezerplan/apparaten/soorten", json={"endpoint": endpoint}).json()["soorten"]
    assert [k["soort"] for k in kinds] == ["invriezen", "uithalen", "klaarzetten", "beoordelen_ontbijt",
                                          "beoordelen_lunch", "beoordelen_diner"]
    assert all(k["aan"] for k in kinds)
    assert kinds[4]["tijd_instelling"] == "beoordelen_lunch"
    r = client.put("/vriezerplan/apparaten/soorten", json={"endpoint": endpoint, "soort": "beoordelen_lunch", "aan": False})
    assert {k["soort"]: k["aan"] for k in r.json()["soorten"]}["beoordelen_lunch"] is False
    client.put("/vriezerplan/apparaten/soorten", json={"endpoint": endpoint, "soort": "invriezen", "aan": False})
    assert client.put("/vriezerplan/apparaten/soorten", json={"endpoint": endpoint, "soort": "x"}).status_code == 400

    salad = make_recipe(client, name="Couscoussalade")
    plan(client, salad["id"], "mon", "lunch")
    cook(salad["id"], datetime(2026, 11, 29, 15, 0), datetime(2026, 11, 29, 16, 0))
    client.post("/import/json/vriezerplan", json={"herinneringen": [
        {"soort": "invriezen", "recept": "Couscoussalade", "datum": "2026-11-30", "tijd": "14:00"}]})
    clock["now"] = datetime(2026, 11, 30, 14, 0)
    tick()
    assert sent == []  # both kinds off on this phone
    assert len(pending(client, "michael")) == 1  # the pop-up still asks


def test_ask_times_are_settings(client, clock):
    salad = make_recipe(client, name="Couscoussalade")
    plan(client, salad["id"], "mon", "lunch")
    sid = cook(salad["id"], datetime(2026, 11, 29, 15, 0), datetime(2026, 11, 29, 16, 0))
    s = client.get("/vriezerplan/instellingen").json()
    assert (s["beoordelen_ontbijt"], s["beoordelen_lunch"], s["beoordelen_diner"]) == ("10:00", "14:00", "20:30")
    client.put("/vriezerplan/instellingen", json={"beoordelen_lunch": "13:15"})
    pending(client, "michael")
    assert requests(sid)["michael"]["due_at"] == "2026-11-30 13:15"
    assert client.put("/vriezerplan/instellingen", json={"beoordelen_diner": "25:00"}).status_code == 400


# ---------------------------------------------------------------- old data, import, export

def test_old_sessions_get_no_push_but_show_open_in_export(client, clock, sent):
    stew = make_recipe(client, name="Stoof")
    plan(client, stew["id"], "sun", "diner")
    sid = cook(stew["id"], datetime(2026, 11, 29, 16, 0), datetime(2026, 11, 29, 18, 0))
    conn = sqlite3.connect(database_module.DB_PATH)
    conn.execute("UPDATE app_settings SET value=? WHERE key='beoordelen_oude_sessies_tot'", (str(sid),))
    conn.commit()
    conn.close()
    subscribe(client, "michael")
    clock["now"] = datetime(2026, 11, 29, 21, 0)
    tick()
    assert sent == []
    week = client.get("/export?week=2026-11-29").json()["week"]["kooksessies"]
    assert week[0]["personen"]["michael"]["status"] == "open"


def test_import_marks_rated_and_prevents_push_and_popup(client, clock, sent):
    salad = make_recipe(client, name="Couscoussalade")
    plan(client, salad["id"], "mon", "lunch")
    subscribe(client, "michael")
    sid = cook(salad["id"], datetime(2026, 11, 29, 15, 0), datetime(2026, 11, 29, 16, 0))
    r = client.post("/import/json/beoordelingen", json={"beoordelingen": [
        {"recept": "Couscoussalade", "datum": "2026-11-29", "michael": 4}]}).json()
    assert r["ok"], r
    assert requests(sid)["michael"]["status"] == "beoordeeld"
    clock["now"] = datetime(2026, 11, 30, 14, 0)
    tick()
    assert sent == []
    assert pending(client, "michael") == []


def test_rating_on_recipe_page_sets_status_and_delete_reopens(client, clock):
    salad = make_recipe(client, name="Couscoussalade")
    plan(client, salad["id"], "mon", "lunch")
    sid = cook(salad["id"], datetime(2026, 11, 29, 15, 0), datetime(2026, 11, 29, 16, 0))
    client.post(f"/sessions/{sid}/rate", json={"user": "rachel", "stars": 5})
    assert requests(sid)["rachel"]["status"] == "beoordeeld"
    client.delete(f"/sessions/{sid}/rate/rachel")
    assert requests(sid)["rachel"]["status"] == "open"


def test_export_format_per_cook_session(client, clock):
    chili = make_recipe(client, name="Chili")
    client.post("/import/json/kookplan", json={"kookplan": [CHILI_PLAN]})
    sid = cook(chili["id"], datetime(2026, 11, 29, 17, 0), datetime(2026, 11, 29, 18, 30))
    clock["now"] = datetime(2026, 11, 29, 21, 0)
    client.post(f"/sessions/{sid}/rate", json={"user": "michael", "stars": 4.5})
    data = client.get("/export?week=2026-11-29").json()
    assert "kooksessies" in data["vorige_week"]
    item = next(k for k in data["week"]["kooksessies"] if k["sessie_id"] == sid)
    assert item["recept"] == "Chili" and item["kookdatum"] == "2026-11-29"
    assert item["eetmoment"] == {"datum": "2026-11-29", "vak": "diner"} and item["eetmoment_bron"] == "kookplan"
    assert item["personen"]["michael"] == {"status": "beoordeeld", "rating": 4.5,
                                           "eetmoment": {"datum": "2026-11-29", "vak": "diner"}}
    assert item["personen"]["rachel"]["status"] == "open"
    assert item["personen"]["rachel"]["eetmoment"] == {"datum": "2026-11-30", "vak": "lunch"}
