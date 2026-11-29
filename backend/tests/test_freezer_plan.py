"""Vriezerplan: automatic reminders from the planner, import (update on
duplicate key), sending on time, catch-up after a restart, push encryption."""
from datetime import date, datetime, timedelta

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

import app.database as database_module
from app import push
from app.routers import freezer_plan, planner
from tests.conftest import make_recipe

NOW = datetime(2026, 11, 29, 12, 0)  # a Sunday


@pytest.fixture()
def clock(monkeypatch):
    state = {"now": NOW}
    monkeypatch.setattr(freezer_plan, "_now", lambda: state["now"])
    monkeypatch.setattr(planner, "_today", lambda: state["now"].date())
    return state


@pytest.fixture()
def sent(monkeypatch):
    """Fake push service: records messages instead of sending."""
    log = []

    def fake_send(endpoint, p256dh, auth, data, urgency="high"):
        log.append((endpoint, data))
        if "dood" in endpoint:
            return push.SendResult(False, gone=True, status=410)
        if "stuk" in endpoint:
            return push.SendResult(False, status=500, error="tijdelijk")
        return push.SendResult(True, status=201)

    monkeypatch.setattr(push, "send", fake_send)
    return log


def subscribe(client, endpoint="https://fcm.googleapis.com/fcm/send/abc", person="michael"):
    r = client.post("/vriezerplan/apparaten", json={
        "endpoint": endpoint, "keys": {"p256dh": "x", "auth": "y"}, "persoon": person, "naam": "Android Chrome"})
    assert r.status_code == 201, r.text


def freezer_slot(client, recipe_id, day="wed", slot="diner"):
    item = client.post("/freezer/", json={"recipe_id": recipe_id, "portions_total": 4}).json()
    r = client.put(f"/plan/2026-11-29/{day}/{slot}", json={
        "recipe_id": recipe_id, "portions_michael": 1.75, "portions_rachel": 1.5, "freezer_item_id": item["id"]})
    assert r.status_code == 200, r.text
    return item


def reminders(client):
    return client.get("/vriezerplan").json()["komend"]


def tick():
    freezer_plan.tick(database_module.DB_PATH)


# ---------------------------------------------------------------- planner sync

def test_freezer_slot_creates_uithalen_evening_before(client, clock):
    chili = make_recipe(client, name="Chili con carne")
    freezer_slot(client, chili["id"])
    rs = reminders(client)
    assert len(rs) == 1
    r = rs[0]
    assert (r["soort"], r["datum"], r["tijd"], r["status"]) == ("uithalen", "2026-12-01", "20:00", "gepland")
    assert r["voor"] == {"datum": "2026-12-02", "vak": "diner"}
    assert r["automatisch"] and r["porties"] == 3.25
    assert r["tekst"] == "Chili con carne (3¼ porties) uit de vriezer naar de koelkast, voor woensdag diner"
    # Idempotent: syncing again makes no second one.
    tick()
    assert len(reminders(client)) == 1


def test_reminder_disappears_with_slot_or_link(client, clock):
    chili = make_recipe(client, name="Chili")
    item = freezer_slot(client, chili["id"])
    assert len(reminders(client)) == 1
    client.delete("/plan/2026-11-29/wed/diner")
    assert reminders(client) == []

    freezer_slot(client, chili["id"], day="thu")
    assert len(reminders(client)) == 1
    # Removing the link (slot keeps the recipe) also removes it.
    client.put("/plan/2026-11-29/thu/diner", json={"recipe_id": chili["id"], "freezer_item_id": None})
    assert reminders(client) == []
    assert item  # first batch untouched


def test_sent_auto_reminder_stays_when_slot_goes(client, clock, sent):
    chili = make_recipe(client, name="Chili")
    freezer_slot(client, chili["id"])
    subscribe(client)
    clock["now"] = datetime(2026, 12, 1, 20, 0)
    tick()
    client.delete("/plan/2026-11-29/wed/diner")
    rs = client.get("/vriezerplan").json()
    assert [r["status"] for r in rs["geschiedenis"] + rs["komend"]] == ["verstuurd"]


def test_deleted_auto_reminder_is_not_recreated(client, clock):
    chili = make_recipe(client, name="Chili")
    freezer_slot(client, chili["id"])
    rid = reminders(client)[0]["id"]
    assert client.delete(f"/vriezerplan/{rid}").status_code == 204
    tick()
    assert reminders(client) == []


def test_default_time_setting_moves_planned_reminders(client, clock):
    chili = make_recipe(client, name="Chili")
    freezer_slot(client, chili["id"])
    r = client.put("/vriezerplan/instellingen", json={"uithalen": "19:30", "invriezen": "21:15"})
    assert r.json()["uithalen"] == "19:30"
    assert reminders(client)[0]["tijd"] == "19:30"


# ---------------------------------------------------------------- import

PAYLOAD = {"herinneringen": [
    {"soort": "invriezen", "recept": "Chili con carne met rijst", "porties": 3.25, "datum": "2026-11-29",
     "tijd": "21:00", "tekst": "Zet 3¼ porties chili in de vriezer voor woensdag"},
    {"soort": "uithalen", "recept": "Chili con carne met rijst", "porties": 3.25, "datum": "2026-12-01",
     "voor": {"datum": "2026-12-02", "vak": "diner"}},
]}


def test_import_creates_then_updates_on_same_key(client, clock):
    make_recipe(client, name="Chili con carne met rijst")
    r = client.post("/import/json/vriezerplan", json=PAYLOAD).json()
    assert r["ok"], r
    assert len(r["aangemaakt"]) == 2
    rs = reminders(client)
    assert [x["tijd"] for x in rs] == ["21:00", "20:00"]  # second: default time
    assert rs[1]["tekst"].startswith("Chili con carne met rijst (3¼ porties) uit de vriezer")

    again = {"herinneringen": [dict(PAYLOAD["herinneringen"][0], porties=4, tijd="21:30")]}
    r = client.post("/import/json/vriezerplan", json=again).json()
    assert r["ok"] and len(r["bijgewerkt"]) == 1 and not r["aangemaakt"]
    rs = reminders(client)
    assert len(rs) == 2
    assert (rs[0]["porties"], rs[0]["tijd"]) == (4, "21:30")


def test_import_merges_with_automatic_reminder(client, clock):
    chili = make_recipe(client, name="Chili con carne met rijst")
    freezer_slot(client, chili["id"])
    r = client.post("/import/json/vriezerplan", json=PAYLOAD).json()
    assert r["ok"]
    rs = reminders(client)
    assert sorted(x["soort"] for x in rs) == ["invriezen", "uithalen"]


def test_import_all_or_nothing(client, clock):
    make_recipe(client, name="Chili con carne met rijst")
    bad = {"herinneringen": [PAYLOAD["herinneringen"][0],
                             {"soort": "ontdooien", "recept": "Bestaat niet", "datum": "morgen"}]}
    r = client.post("/import/json/vriezerplan", json=bad).json()
    assert not r["ok"]
    assert len(r["fouten"]) >= 3
    assert reminders(client) == []


def test_import_in_past_warns_and_never_sends(client, clock, sent):
    make_recipe(client, name="Chili con carne met rijst")
    subscribe(client)
    r = client.post("/import/json/vriezerplan", json={"herinneringen": [
        {"soort": "invriezen", "recept": "Chili con carne met rijst", "datum": "2026-11-29", "tijd": "11:30"}]}).json()
    assert r["ok"] and any("verleden" in w for w in r["waarschuwingen"])
    tick()
    assert sent == []


# ---------------------------------------------------------------- sending

def test_sends_on_time_to_all_devices(client, clock, sent):
    make_recipe(client, name="Chili con carne met rijst")
    subscribe(client, "https://fcm.googleapis.com/fcm/send/michael", "michael")
    subscribe(client, "https://fcm.googleapis.com/fcm/send/rachel", "rachel")
    client.post("/import/json/vriezerplan", json=PAYLOAD)

    clock["now"] = datetime(2026, 11, 29, 20, 59)
    tick()
    assert sent == []
    clock["now"] = datetime(2026, 11, 29, 21, 0)
    tick()
    assert len(sent) == 2
    assert sent[0][1]["body"] == "Zet 3¼ porties chili in de vriezer voor woensdag"
    assert sent[0][1]["url"] == "/vriezer"
    tick()  # not twice
    assert len(sent) == 2
    clock["now"] = datetime(2026, 12, 1, 20, 0)
    tick()
    assert len(sent) == 4 and sent[-1][1]["url"] == "/plan?datum=2026-12-02"
    statuses = {r["soort"]: r for r in client.get("/export?week=2026-11-29").json()["vriezerplan"]["herinneringen"]}
    assert statuses["invriezen"]["status"] == "verstuurd" and statuses["invriezen"]["verstuurd_naar"] == 2


def test_done_or_skipped_is_not_sent(client, clock, sent):
    make_recipe(client, name="Chili con carne met rijst")
    subscribe(client)
    client.post("/import/json/vriezerplan", json=PAYLOAD)
    rs = reminders(client)
    client.post(f"/vriezerplan/{rs[0]['id']}/status", json={"status": "gedaan", "persoon": "rachel"})
    client.post(f"/vriezerplan/{rs[1]['id']}/status", json={"status": "overgeslagen"})
    clock["now"] = datetime(2026, 12, 1, 21, 0)
    tick()
    assert sent == []


def test_catch_up_after_restart_only_last_two_hours(client, clock, sent):
    make_recipe(client, name="Chili con carne met rijst")
    make_recipe(client, name="Soep")
    subscribe(client)
    client.post("/import/json/vriezerplan", json={"herinneringen": [
        {"soort": "invriezen", "recept": "Chili con carne met rijst", "datum": "2026-11-29", "tijd": "18:00"},
        {"soort": "uithalen", "recept": "Soep", "datum": "2026-11-29", "tijd": "20:30"},
    ]})
    # Pi was off from 17:00 until 21:15: the first loop round after start.
    clock["now"] = datetime(2026, 11, 29, 21, 15)
    tick()
    assert [d["body"] for _, d in sent] == ["Soep uit de vriezer naar de koelkast"]
    home = client.get("/home").json()["vriezer"]["herinneringen"]
    missed = [h for h in home if h["recept"] == "Chili con carne met rijst"][0]
    assert missed["gemist"] and missed["status"] == "gepland"


def test_dead_subscription_is_removed_and_temporary_failure_retried(client, clock, sent):
    make_recipe(client, name="Soep")
    subscribe(client, "https://fcm.googleapis.com/fcm/send/dood")
    subscribe(client, "https://fcm.googleapis.com/fcm/send/stuk")
    client.post("/import/json/vriezerplan", json={"herinneringen": [
        {"soort": "uithalen", "recept": "Soep", "datum": "2026-11-29", "tijd": "20:00"}]})
    clock["now"] = datetime(2026, 11, 29, 20, 0)
    tick()
    devices = client.get("/vriezerplan").json()["apparaten"]
    assert len(devices) == 1 and "tijdelijk" in devices[0]["laatste_fout"]
    assert reminders(client)[0]["status"] == "gepland"  # retried next minute
    clock["now"] = datetime(2026, 11, 29, 20, 1)
    tick()
    assert len([s for s in sent if "stuk" in s[0]]) == 2


def test_home_card_only_today_or_tomorrow(client, clock):
    make_recipe(client, name="Soep")
    assert client.get("/home").json()["vriezer"] is None
    client.post("/import/json/vriezerplan", json={"herinneringen": [
        {"soort": "uithalen", "recept": "Soep", "datum": "2026-12-05"}]})
    assert client.get("/home").json()["vriezer"] is None
    client.post("/import/json/vriezerplan", json={"herinneringen": [
        {"soort": "uithalen", "recept": "Soep", "datum": "2026-11-30"}]})
    card = client.get("/home").json()["vriezer"]["herinneringen"]
    assert [(c["datum"], c["wanneer"]) for c in card] == [("2026-11-30", "morgen")]


def test_export_lists_devices_without_keys(client, clock):
    subscribe(client)
    part = client.get("/export?week=2026-11-29").json()["vriezerplan"]
    assert part["van"] == "2026-11-29" and part["tot"] == "2026-12-12"
    assert part["apparaten"]["aantal"] == 1
    assert "endpoint" not in str(part) and "p256dh" not in str(part)
    assert part["apparaten"]["lijst"][0]["persoon"] == "michael"


def test_manual_add_edit_delete(client, clock):
    soep = make_recipe(client, name="Soep")
    r = client.post("/vriezerplan", json={"soort": "invriezen", "recept": soep["id"], "porties": 2,
                                          "datum": "2026-11-30"})
    assert r.status_code == 201, r.text
    rid = r.json()["id"]
    assert r.json()["tijd"] == "21:00"
    assert client.post("/vriezerplan", json={"soort": "invriezen", "recept": "Soep",
                                             "datum": "2026-11-30"}).status_code == 409
    r = client.put(f"/vriezerplan/{rid}", json={"soort": "invriezen", "recept": "Soep", "porties": 3,
                                                "datum": "2026-11-30", "tijd": "22:00", "tekst": "Soep in de vriezer!"})
    assert r.json()["tekst"] == "Soep in de vriezer!" and r.json()["tijd"] == "22:00"
    assert client.delete(f"/vriezerplan/{rid}").status_code == 204
    assert reminders(client) == []


# ---------------------------------------------------------------- push itself

def _decrypt(body: bytes, ua_private, auth_secret: bytes) -> bytes:
    """Receiver side of RFC 8291, written independently of app.push."""
    salt, rs, idlen = body[:16], int.from_bytes(body[16:20], "big"), body[20]
    as_public = body[21:21 + idlen]
    ciphertext = body[21 + idlen:]
    ua_public = ua_private.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    shared = ua_private.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), as_public))
    ikm = HKDF(hashes.SHA256(), 32, salt=auth_secret, info=b"WebPush: info\x00" + ua_public + as_public).derive(shared)
    cek = HKDF(hashes.SHA256(), 16, salt=salt, info=b"Content-Encoding: aes128gcm\x00").derive(ikm)
    nonce = HKDF(hashes.SHA256(), 12, salt=salt, info=b"Content-Encoding: nonce\x00").derive(ikm)
    assert rs == 4096
    plain = AESGCM(cek).decrypt(nonce, ciphertext, None)
    assert plain.endswith(b"\x02")
    return plain[:-1]


def test_push_encryption_roundtrip():
    ua = ec.generate_private_key(ec.SECP256R1())
    auth = b"0123456789abcdef"
    p256dh = push.b64url_encode(ua.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint))
    msg = '{"body": "Chili uit de vriezer ❄"}'.encode()
    body = push.encrypt(msg, p256dh, push.b64url_encode(auth))
    assert _decrypt(body, ua, auth) == msg


def test_vapid_keys_made_once_and_private(tmp_path, monkeypatch):
    key = tmp_path / "secrets" / "vapid_private.pem"
    monkeypatch.setattr(push, "KEY_FILE", key)
    monkeypatch.setattr(push, "_vapid", None)
    first = push.public_key_b64()
    assert key.exists() and (key.stat().st_mode & 0o077) == 0
    monkeypatch.setattr(push, "_vapid", None)
    assert push.public_key_b64() == first
    headers = push.get_vapid().sign({"aud": "https://fcm.googleapis.com", "sub": push.VAPID_SUBJECT})
    assert headers["Authorization"].startswith("vapid t=")
