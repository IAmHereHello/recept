"""Compact export (/export?compact=1) and the additions to the full export,
on a realistic dataset: ~120 recipes, two fully planned weeks, kookplan,
freezer stock, weights."""
import json

import pytest

WEEK = "2026-11-29"   # Sunday
PREV = "2026-11-22"
DAYS = ["zondag", "maandag", "dinsdag", "woensdag", "donderdag", "vrijdag", "zaterdag"]

PROTEINS = ["Kip", "Zalm", "Gehakt", "Tofu", "Kikkererwten", "Garnalen", "Kalkoen", "Linzen", "Tempeh", "Varkenshaas"]
DISHES = ["teriyaki met rijst", "curry met bloemkoolrijst", "ovenschotel met groenten", "wraps met salsa",
          "pasta met spinazie", "salade met feta", "stoofpot met zoete aardappel", "roerbak met noedels",
          "soep met brood", "bowl met quinoa", "taco's met kool", "gnocchi met tomaat"]
TAGS = ["diner", "lunch", "ontbijt", "meal-prep", "snel", "meeneembaar-magnetron", "eiwitrijk", "vriezer",
        "pittig", "oven", "budget", "zomer", "winter"]


def imp(client, soort, payload):
    r = client.post(f"/import/json/{soort}", json=payload)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"], body
    return body


def recipe(i: int) -> dict:
    title = f"{PROTEINS[i % len(PROTEINS)]} {DISHES[(i // len(PROTEINS)) % len(DISHES)]}"
    if i >= len(PROTEINS) * len(DISHES):
        title += " (variant)"
    return {
        "titel": title, "porties": 4 if i % 3 else 2, "kcal_per_portie": 380 + (i * 37) % 400,
        "eiwit_per_portie": 20 + (i * 7) % 30, "tijd_min": 20 + i % 40,
        "tags": [TAGS[i % len(TAGS)], TAGS[(i + 3) % len(TAGS)], TAGS[(i + 7) % len(TAGS)]],
        "vegetarisch": PROTEINS[i % len(PROTEINS)] in ("Tofu", "Kikkererwten", "Linzen", "Tempeh"),
        "ingredienten": [{"naam": f"ingredient {i}-{j}", "hoeveelheid": 100 + j, "eenheid": "g"} for j in range(7)],
        "stappen": [f"Stap {j} van recept {i}." for j in range(4)],
    }


def titles(n=120):
    return [recipe(i)["titel"] for i in range(n)]


def week_plan(ws, day_dates, t, offset, deviations=False):
    days = []
    for d, iso in enumerate(day_dates):
        day = {"datum": iso,
               "ontbijt": {"recept": t[(offset + d) % 120], "michael": 1, "rachel": 0.75},
               "lunch": {"recept": t[(offset + 10 + d) % 120], "michael": 1, "rachel": 1},
               "diner": {"recept": t[(offset + 20 + d) % 120], "michael": 1.5, "rachel": 1},
               "snack": {"recept": t[(offset + 30 + d) % 120], "michael": 1, "rachel": 1}}
        if deviations and d == 6:
            day["lunch"] = [{"recept": t[(offset + 12) % 120], "michael": 0, "rachel": 1},
                            {"vriezer": "Bami goreng", "wie": "michael", "porties": 1.5}]
        if deviations and d == 5:
            day["diner"] = [{"recept": t[(offset + 25) % 120], "michael": 1.5, "rachel": 0},
                            {"elders": "Etentje met collega's", "wie": "rachel", "kcal": 900}]
        if deviations and d == 6:
            day["ontbijt"] = [{"recept": t[(offset + 6) % 120], "michael": 1, "rachel": 0},
                              {"recept": t[(offset + 40) % 120], "wie": "rachel", "porties": 1}]
        days.append(day)
    return {"week_start": ws, "dagen": days}


def dates(ws):
    from datetime import date, timedelta
    return [(date.fromisoformat(ws) + timedelta(days=i)).isoformat() for i in range(7)]


@pytest.fixture()
def dataset(client):
    imp(client, "recept", {"recepten": [recipe(i) for i in range(120)]})
    t = titles()
    # Archive one recipe: kept (flagged) in the full export, left out of the compact one.
    import sqlite3
    import app.database as dbm
    conn = sqlite3.connect(dbm.DB_PATH)
    conn.execute("UPDATE recipes SET archived_at = '2026-11-01' WHERE name = ?", (t[119],))
    conn.commit()
    conn.close()

    ratings = []
    for i in range(90):
        day = f"2026-{9 + (i % 2):02d}-{1 + i % 28:02d}"
        ratings.append({"recept": t[i], "datum": day, "michael": 3 + (i % 5) / 2, "rachel": 2.5 + (i % 6) / 2})
    for i in range(7):
        ratings.append({"recept": t[(20 + i) % 120], "datum": dates(PREV)[i], "michael": 4, "rachel": 3.5})
    imp(client, "beoordelingen", {"beoordelingen": ratings})

    imp(client, "vriezervoorraad", {"vriezervoorraad": [
        {"naam": "Bami goreng", "porties": 4, "kcal_per_portie": 550, "eiwit_per_portie": 30, "geschat": True,
         "ingevroren": "2026-11-20"},
        {"naam": t[3], "recept": t[3], "porties": 3, "ingevroren": "2026-11-10"},
        {"naam": t[14], "recept": t[14], "porties": 2, "ingevroren": "2026-10-28"},
        {"naam": "Erwtensoep", "porties": 5, "kcal_per_portie": 420, "eiwit_per_portie": 24, "ingevroren": "2026-11-02"},
        {"naam": "Lasagne", "porties": 2.5, "kcal_per_portie": 640, "eiwit_per_portie": 33, "geschat": True,
         "ingevroren": "2026-11-15"},
        {"naam": "Pompoensoep", "porties": 3, "kcal_per_portie": 260, "eiwit_per_portie": 8,
         "ingevroren": "2026-11-18"},
        {"naam": t[40], "recept": t[40], "porties": 1.5, "ingevroren": "2026-11-25"},
        {"naam": "Kipfilet", "soort": "ingredient", "hoeveelheid": 400, "eenheid": "g", "ingevroren": "2026-11-21"},
        {"naam": "Doperwten", "soort": "ingredient", "hoeveelheid": 750, "eenheid": "g", "ingevroren": "2026-11-01"},
        {"naam": "Pizzadeeg", "soort": "ingredient", "hoeveelheid": 2, "eenheid": "stuk", "ingevroren": "2026-11-12"},
    ]})

    imp(client, "planning", week_plan(PREV, dates(PREV), t, 50))
    imp(client, "planning", week_plan(WEEK, dates(WEEK), t, 0, deviations=True))

    for ws, off in ((WEEK, 0), (PREV, 50)):
        d = dates(ws)
        imp(client, "kookplan", {"kookplan": [
            {"datum": d[0], "soort": "koken", "recept": t[(off + 20) % 120], "porties": 8, "verdeling": [
                {"bestemming": "vandaag", "vak": "diner", "michael": 1.5, "rachel": 1},
                {"bestemming": "bakje", "datum": d[1], "vak": "lunch", "michael": 1, "rachel": 1},
                {"bestemming": "vriezer", "datum": d[4], "vak": "diner", "michael": 1.5, "rachel": 1}]},
            {"datum": d[2], "soort": "koken", "recept": t[(off + 22) % 120], "porties": 5, "verdeling": [
                {"bestemming": "vandaag", "vak": "diner", "michael": 1.5, "rachel": 1},
                {"bestemming": "bakje", "datum": d[3], "vak": "lunch", "michael": 1, "rachel": 1}]},
            {"datum": d[3], "soort": "klaarzetten", "recept": t[(off + 4) % 120], "porties": 1.75, "verdeling": [
                {"bestemming": "bakje", "datum": d[4], "vak": "ontbijt", "michael": 1, "rachel": 0.75}]},
            {"datum": d[5], "soort": "koken", "recept": t[(off + 25) % 120], "porties": 4, "verdeling": [
                {"bestemming": "vandaag", "vak": "diner", "michael": 1.5, "rachel": 1}]},
        ]})

    imp(client, "voorkeuren", {"voorkeuren": [
        {"soort": "geleerd", "tekst": f"Leerpunt {i}: vindt gerecht {i} te zout", "wie": "rachel"} for i in range(6)]})

    for person, start in (("michael", 96.0), ("rachel", 74.0)):
        client.put(f"/weight/profiles/{person}", json={
            "height_cm": 185 if person == "michael" else 170, "birth_year": 1990, "sex": "man" if person == "michael" else "vrouw",
            "activity_level": "licht_actief", "goal_weight_kg": start - 10, "kcal_target": 2200 if person == "michael" else 1700})
        for w in range(10):
            from datetime import date, timedelta
            day = (date(2026, 12, 5) - timedelta(days=7 * (9 - w))).isoformat()
            client.post(f"/weight/measurements/{person}", json={"measured_on": day, "weight_kg": start - w * 0.4})
    imp(client, "punten", {"punten": [
        {"soort": "weekmenu", "persoon": "michael", "week_start": PREV, "dagen_volgens_plan": 6},
        {"soort": "Sportschool", "persoon": "rachel", "datum": "2026-12-01"}]})
    return t


def _size(x) -> int:
    return len(json.dumps(x, ensure_ascii=False))


def test_compact_export_stays_small_and_complete(client, dataset, capsys):
    compact = client.get(f"/export?week={WEEK}&compact=1").json()
    full = client.get(f"/export?week={WEEK}").json()
    n_compact, n_full = _size(compact), _size(full)
    with capsys.disabled():
        print(f"\ncompact export: {n_compact} chars, full export: {n_full} chars")
        for k, v in compact.items():
            print(f"  compact[{k}]: {_size(v)}")
    assert n_compact < 30000
    assert n_compact < n_full / 3

    assert compact["formaat"] == "compact"
    assert "catalogus" not in compact and "boodschappen" not in compact and "fitness" not in compact
    for key in ("uitleg", "week", "vorige_week", "gewicht", "kookplan", "vriezervoorraad", "vriezerplan",
                "voorkeuren", "punten", "recepten"):
        assert key in compact, key
    assert "/api/import/json/{soort}" in compact["uitleg"] and "vriezervoorraad" in compact["uitleg"]

    # Recipes: table without the archived one.
    rec = compact["recepten"]
    assert rec["kolommen"][:3] == ["id", "titel", "porties"]
    assert len(rec["rijen"]) == 119
    assert dataset[119] not in {r[1] for r in rec["rijen"]}
    row = next(r for r in rec["rijen"] if r[1] == dataset[0])
    cols = dict(zip(rec["kolommen"], row))
    assert cols["kcal"] == 380 and cols["sterren_michael"] == 3 and cols["keer_gegeten"] == 1

    # Week: every day, every slot, deviations in the import list format.
    days = compact["week"]["dagen"]
    assert [d["dag"] for d in days] == DAYS
    assert all(all(s in d for s in ("ontbijt", "lunch", "diner", "snack")) for d in days)
    tue_lunch = days[6]["lunch"]  # Saturday = today: the freezer portion is reserved
    assert tue_lunch[0]["michael"] == 0 and "rachel" not in tue_lunch[0]  # 1 = default, left out
    assert tue_lunch[1]["vriezer"] == "Bami goreng" and tue_lunch[1]["wie"] == "michael"
    fri = days[5]
    assert fri["diner"][1] == {"elders": "Etentje met collega's", "wie": "rachel", "kcal": 900}
    assert fri["totaal"]["rachel"]["geschat"] == 900
    assert days[6]["totaal"]["michael"]["geschat"] == 825  # 1.5 x 550, estimated freezer item
    assert "onbekend" not in days[0]["totaal"]["michael"]

    sessions = compact["vorige_week"]["kooksessies"]
    assert len(sessions) == 7 and sessions[0]["michael"] == 4 and sessions[0]["rachel"] == 3.5
    assert len(compact["kookplan"]["deze_week"]) == 4 and len(compact["kookplan"]["vorige_week"]) == 4
    stock = {s["naam"]: s for s in compact["vriezervoorraad"]}
    assert len(stock) == 10
    assert stock["Bami goreng"]["geschat"] is True and stock["Kipfilet"]["eenheid"] == "g"
    assert stock["Bami goreng"]["gereserveerd"] == 1.5 and "soort" not in stock["Bami goreng"]
    assert compact["gewicht"]["michael"]["kcal_doel"] == 2200
    assert compact["gewicht"]["rachel"]["doel_kg"] == 64


def test_compact_export_details_on_request(client, dataset):
    out = client.get(f"/export?week={WEEK}&compact=1&met=catalogus,recepten_volledig,onzin").json()
    assert set(out["volledig"]) == {"catalogus", "recepten_volledig"}
    assert len(out["volledig"]["recepten_volledig"]) == 120
    assert "onzin" in out["waarschuwingen"][0]


def test_full_export_additions(client, dataset):
    full = client.get(f"/export?week={WEEK}").json()
    # Old keys unchanged in presence and meaning.
    for key in ("gegenereerd_op", "uitleg", "week", "vorige_week", "voorkeuren", "recepten", "punten",
                "boodschappen", "catalogus", "fitness", "vriezerplan", "kookplan"):
        assert key in full
    tue = full["week"]["dagen"][6]
    lunch = tue["lunch"]
    assert lunch["recept"] == dataset[12] and lunch["michael"] == 0 and lunch["rachel"] == 1
    assert lunch["personen"]["michael"]["soort"] == "vriezer"
    assert lunch["personen"]["michael"]["recept"] == "Bami goreng"
    assert [g["bron"] for g in lunch["gerechten"]] == ["gedeeld", "eigen"]
    assert "personen" not in tue["diner"]
    assert tue["dagtotaal"]["michael"]["kcal_geschat"] == 825
    fri = full["week"]["dagen"][5]
    assert fri["diner"]["personen"]["rachel"] == {"soort": "elders", "label": "Etentje met collega's",
                                                  "kcal": 900, "geschat": True}
    archived = [r for r in full["recepten"] if r["gearchiveerd"]]
    assert [r["titel"] for r in archived] == [dataset[119]]
    assert len(full["vriezervoorraad"]) == 10
    bami = next(s for s in full["vriezervoorraad"] if s["naam"] == "Bami goreng")
    assert bami["gereserveerd"] == 1.5 and bami["vrij"] == 2.5
    assert full["gewicht"]["michael"]["kcal_doel"] == 2200


def test_freezer_dish_without_recipe_in_old_slot_keys(client):
    imp(client, "vriezervoorraad", {"vriezervoorraad": [
        {"naam": "Bami", "porties": 4, "kcal_per_portie": 500, "eiwit_per_portie": 25}]})
    res = imp(client, "planning", {"week_start": WEEK, "dagen": [
        {"dag": "maandag", "diner": {"vriezer": "Bami", "michael": 1, "rachel": 1}}]})
    assert res["items"][0]["vriezer_id"] and res["items"][0]["recept_id"] is None
    full = client.get(f"/export?week={WEEK}").json()
    diner = full["week"]["dagen"][1]["diner"]
    assert diner["recept"] == "Bami" and diner["recept_id"] is None and diner["vriezer_id"]
    assert diner["kcal_michael"] == 500 and full["week"]["dagen"][1]["totaal"]["kcal_michael"] == 500
    compact = client.get(f"/export?week={WEEK}&compact=1").json()
    assert compact["week"]["dagen"][1]["diner"] == [{"vriezer": "Bami", "vriezer_id": diner["vriezer_id"]}]


