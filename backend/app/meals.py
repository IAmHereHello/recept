"""Who eats what in each planner slot, and what the freezer stock is used for.

The shared dish of a slot lives in plan_slots (recipe and/or freezer item,
portions per person). A person can deviate in plan_slot_persons: an own
recipe, a freezer item, or eating elsewhere. While a deviation exists, that
person's portions in plan_slots are 0 (set_person keeps that invariant), so
code that only reads plan_slots stays right for the shared part.

Every feature that needs "what is eaten" (shopping, kookplan, beoordelen,
reminders, export, day totals) should read it from here:

* ``slot_meals``: one entry per person per slot that has something.
* ``slot_dishes``: the dishes of a slot (shared dish + deviations), each with
  portions per person; what the planner shows.
* ``recipe_needs``: portions to cook per recipe in a period (plan, or the
  kookplan when that cooks more).
* ``freezer_allocations``: which freezer stock the plan reserves (dishes per
  meal; loose ingredients FIFO for planned recipes using them).
* ``book_out_until``: book reserved stock out after the planned day.
"""
from __future__ import annotations

import json
from collections import defaultdict
from datetime import date, datetime, timedelta
from fractions import Fraction
from sqlite3 import Connection
from typing import Optional
from zoneinfo import ZoneInfo

PERSONS = ("michael", "rachel")
SLOTS = ("ontbijt", "lunch", "diner", "snack")
SLOT_ORDER = {s: i for i, s in enumerate(SLOTS)}
PERSON_KINDS = ("recept", "vriezer", "elders")
FREEZER_UNITS = ("portie", "g", "ml", "stuk")
TZ = ZoneInfo("Europe/Amsterdam")

# Freezer item unit -> canonical recipe unit (see shopping.split_unit).
FREEZER_TO_RECIPE_UNIT = {"g": "g", "ml": "ml", "stuk": ""}


def today() -> date:
    """Amsterdam date. Tests monkeypatch this."""
    return datetime.now(TZ).date()


def week_start(d: date) -> date:
    return d - timedelta(days=(d.weekday() + 1) % 7)


# ------------------------------------------------------------------ reading

def _freezer_names(conn: Connection) -> dict[int, dict]:
    return {r["id"]: dict(r) for r in conn.execute(
        """SELECT id, kind, name, recipe_id, unit, kcal_per_portion, protein_per_portion, estimated,
                  portions_remaining, expires_at FROM freezer_items""")}


def _recipe_info(conn: Connection) -> dict[int, dict]:
    return {r["id"]: dict(r) for r in conn.execute(
        "SELECT id, name, portions, kcal_per_portion, protein_per_portion FROM recipes")}


def slot_meals(conn: Connection, start: str, end: str) -> list[dict]:
    """One dict per (date, slot, person) where that person eats something:

    {date, slot, person, source: 'gedeeld'|'eigen', kind: 'recept'|'vriezer'|'elders',
     recipe_id, freezer_item_id, portions, name, label, kcal, protein,
     kcal_estimated: bool, kcal_known: bool}

    kcal/protein are totals for that person's portions (None when unknown).
    Elders: kcal is the estimate given (always estimated), portions 0.
    """
    recipes = _recipe_info(conn)
    freezer = _freezer_names(conn)
    out = []

    def nutrition(recipe_id, freezer_item_id, portions):
        kc = pr = None
        est = False
        fi = freezer.get(freezer_item_id) if freezer_item_id else None
        r = recipes.get(recipe_id) if recipe_id else None
        if fi and fi["kcal_per_portion"] is not None:
            kc, est = fi["kcal_per_portion"], bool(fi["estimated"])
        elif r and r["kcal_per_portion"] is not None:
            kc = r["kcal_per_portion"]
        if fi and fi["protein_per_portion"] is not None:
            pr = fi["protein_per_portion"]
        elif r and r["protein_per_portion"] is not None:
            pr = r["protein_per_portion"]
        return (None if kc is None else kc * portions, None if pr is None else pr * portions, est)

    def name_of(recipe_id, freezer_item_id):
        if recipe_id and recipe_id in recipes:
            return recipes[recipe_id]["name"]
        if freezer_item_id and freezer_item_id in freezer:
            return freezer[freezer_item_id]["name"]
        return None

    overrides = {(r["date"], r["slot"], r["person"]): dict(r) for r in conn.execute(
        "SELECT * FROM plan_slot_persons WHERE date BETWEEN ? AND ?", (start, end))}
    for ps in conn.execute(
            "SELECT * FROM plan_slots WHERE date BETWEEN ? AND ? ORDER BY date", (start, end)).fetchall():
        if not ps["recipe_id"] and not ps["freezer_item_id"]:
            continue
        for person in PERSONS:
            if (ps["date"], ps["slot"], person) in overrides:
                continue
            portions = ps[f"portions_{person}"] or 0
            if portions <= 0:
                continue
            kc, pr, est = nutrition(ps["recipe_id"], ps["freezer_item_id"], portions)
            out.append({
                "date": ps["date"], "slot": ps["slot"], "person": person, "source": "gedeeld",
                "kind": "vriezer" if ps["freezer_item_id"] else "recept",
                "recipe_id": ps["recipe_id"], "freezer_item_id": ps["freezer_item_id"],
                "portions": portions, "name": name_of(ps["recipe_id"], ps["freezer_item_id"]),
                "label": None, "kcal": kc, "protein": pr,
                "kcal_estimated": est, "kcal_known": kc is not None,
            })
    for (d, slot, person), o in overrides.items():
        if o["kind"] == "elders":
            out.append({
                "date": d, "slot": slot, "person": person, "source": "eigen", "kind": "elders",
                "recipe_id": None, "freezer_item_id": None, "portions": 0,
                "name": o["label"] or "Elders", "label": o["label"], "kcal": o["kcal"], "protein": o["protein"],
                "kcal_estimated": o["kcal"] is not None, "kcal_known": o["kcal"] is not None,
            })
            continue
        if not o["recipe_id"] and not o["freezer_item_id"]:
            continue  # recipe or freezer item deleted
        portions = o["portions"] or 0
        if portions <= 0:
            continue
        kc, pr, est = nutrition(o["recipe_id"], o["freezer_item_id"], portions)
        out.append({
            "date": d, "slot": slot, "person": person, "source": "eigen",
            "kind": "vriezer" if o["freezer_item_id"] else "recept",
            "recipe_id": o["recipe_id"], "freezer_item_id": o["freezer_item_id"],
            "portions": portions, "name": name_of(o["recipe_id"], o["freezer_item_id"]),
            "label": o["label"], "kcal": kc, "protein": pr,
            "kcal_estimated": est, "kcal_known": kc is not None,
        })
    out.sort(key=lambda m: (m["date"], SLOT_ORDER[m["slot"]], m["person"]))
    return out


def slot_dishes(conn: Connection, iso: str, slot: str) -> list[dict]:
    """Dishes in one slot, grouped: [{kind, recipe_id, freezer_item_id, name,
    label, michael, rachel, source, kcal_michael, kcal_rachel}]. The shared dish comes
    first (also when nobody eats it any more, so the planner can show it)."""
    dishes: list[dict] = []
    for m in slot_meals(conn, iso, iso):
        if m["slot"] != slot:
            continue
        if m["kind"] == "elders":
            key = ("elders", m["person"])
        else:
            key = (m["kind"], m["recipe_id"], m["freezer_item_id"])
        hit = next((d for d in dishes if d["_key"] == key), None)
        if hit is None:
            hit = {"_key": key, "kind": m["kind"], "recipe_id": m["recipe_id"],
                   "freezer_item_id": m["freezer_item_id"], "name": m["name"], "label": m["label"],
                   "source": m["source"], "michael": 0, "rachel": 0,
                   "kcal_michael": None, "kcal_rachel": None, "kcal_geschat": False}
            dishes.append(hit)
        hit[m["person"]] += m["portions"]
        hit[f"kcal_{m['person']}"] = m["kcal"]
        hit["kcal_geschat"] = hit["kcal_geschat"] or m["kcal_estimated"]
        if m["source"] == "gedeeld":
            hit["source"] = "gedeeld"
    dishes.sort(key=lambda d: 0 if d["source"] == "gedeeld" else 1)
    for d in dishes:
        d.pop("_key")
    return dishes


def day_totals(meals: list[dict]) -> dict:
    """Per person: kcal/eiwit known (recipe or freezer values), geschat
    (elders estimates and freezer items marked estimated) and the slots
    without a number."""
    out = {}
    for person in PERSONS:
        known = est = prot = 0.0
        unknown = []
        for m in meals:
            if m["person"] != person:
                continue
            if m["kcal"] is None:
                unknown.append(m["slot"])
            elif m["kcal_estimated"]:
                est += m["kcal"]
            else:
                known += m["kcal"]
            if m["protein"] is not None:
                prot += m["protein"]
        out[person] = {"kcal_bekend": round(known), "kcal_geschat": round(est),
                       "kcal_totaal": round(known + est), "eiwit": round(prot, 1),
                       "onbekend": unknown, "volledig": not unknown}
    return out


# ------------------------------------------------------------------ writing

def set_person(conn: Connection, iso: str, slot: str, person: str, kind: Optional[str],
               recipe_id: Optional[int] = None, freezer_item_id: Optional[int] = None,
               portions: float = 1, label: Optional[str] = None, kcal: Optional[float] = None,
               protein: Optional[float] = None, note: Optional[str] = None) -> None:
    """Set (kind given) or clear (kind None) a person's deviation in a slot.
    Setting one puts that person's shared portions to 0. Clearing does not
    give them back their shared portion; the caller decides (restore_shared)."""
    if person not in PERSONS or slot not in SLOTS:
        raise ValueError("Onbekende persoon of vak")
    if kind is None:
        conn.execute("DELETE FROM plan_slot_persons WHERE date = ? AND slot = ? AND person = ?",
                     (iso, slot, person))
        return
    if kind not in PERSON_KINDS:
        raise ValueError(f"Onbekende soort {kind!r}")
    conn.execute(
        """INSERT INTO plan_slot_persons
           (date, slot, person, kind, recipe_id, freezer_item_id, portions, label, kcal, protein, note)
           VALUES (?,?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT(date, slot, person) DO UPDATE SET kind = excluded.kind, recipe_id = excluded.recipe_id,
             freezer_item_id = excluded.freezer_item_id, portions = excluded.portions, label = excluded.label,
             kcal = excluded.kcal, protein = excluded.protein, note = excluded.note,
             updated_at = datetime('now', 'localtime')""",
        (iso, slot, person, kind, recipe_id if kind == "recept" else None,
         freezer_item_id if kind == "vriezer" else None,
         0 if kind == "elders" else portions, label, kcal, protein, note))
    conn.execute(f"UPDATE plan_slots SET portions_{person} = 0 WHERE date = ? AND slot = ?", (iso, slot))


def restore_shared(conn: Connection, iso: str, slot: str, person: str, portions: float = 1) -> None:
    """Give a person back their portion of the shared dish (after clearing a deviation)."""
    conn.execute(f"UPDATE plan_slots SET portions_{person} = ? WHERE date = ? AND slot = ?", (portions, iso, slot))


def clear_slot_persons(conn: Connection, iso: str, slot: str) -> None:
    conn.execute("DELETE FROM plan_slot_persons WHERE date = ? AND slot = ?", (iso, slot))


# ------------------------------------------------------------------ needs

def recipe_needs(conn: Connection, start: str, end: str) -> dict[int, dict]:
    """recipe_id -> {portions, planned, cooked, first_date, slots, yield, factor}
    for meals cooked from a recipe in the period (freezer meals excluded).

    portions: planned portions, or the kookplan's koken portions for that
    recipe in the period when those are more (Michael's choice, dec 2026:
    shop for what is cooked). factor: batches of the recipe as an exact
    fraction (portions / yield); recipes without a yield count once per slot.
    Side dishes are not included (see shopping)."""
    recipes = _recipe_info(conn)
    out: dict[int, dict] = {}
    slots_seen: dict[int, set] = defaultdict(set)
    for m in slot_meals(conn, start, end):
        if m["kind"] != "recept" or not m["recipe_id"]:
            continue
        n = out.setdefault(m["recipe_id"], {"planned": 0.0, "cooked": 0.0, "first_date": m["date"]})
        n["planned"] += m["portions"]
        n["first_date"] = min(n["first_date"], m["date"])
        slots_seen[m["recipe_id"]].add((m["date"], m["slot"]))
    for r in conn.execute(
            """SELECT recipe_id, date, portions FROM cook_plan_items
               WHERE kind = 'koken' AND recipe_id IS NOT NULL AND date BETWEEN ? AND ?""", (start, end)):
        n = out.setdefault(r["recipe_id"], {"planned": 0.0, "cooked": 0.0, "first_date": r["date"]})
        n["cooked"] += r["portions"] or 0
        n["first_date"] = min(n["first_date"], r["date"])
    for rid, n in out.items():
        info = recipes.get(rid) or {}
        n["portions"] = max(n["planned"], n["cooked"])
        n["slots"] = max(1, len(slots_seen[rid]))
        n["yield"] = info.get("portions")
        if n["yield"]:
            n["factor"] = Fraction(n["portions"]).limit_denominator(1000) / n["yield"]
        else:
            n["factor"] = Fraction(n["slots"])
    return {rid: n for rid, n in out.items() if n["portions"] > 0}


# ------------------------------------------------------------------ freezer

def _ingredient_needs(conn: Connection, start: str, end: str, catalog_ids: set[int]) -> list[dict]:
    """Per recipe in the period: needed amount of the given catalog items, in
    canonical units. [{recipe_id, first_date, catalog_id, unit, amount}]"""
    from app.shopping import _parse_qty, resolve_catalog_id, split_unit
    out = []
    if not catalog_ids:
        return out
    for rid, n in recipe_needs(conn, start, end).items():
        per: dict[tuple, Fraction] = defaultdict(Fraction)
        for ing in conn.execute("SELECT name, amount, unit FROM ingredients WHERE recipe_id = ?", (rid,)):
            cid = resolve_catalog_id(conn, ing["name"])
            if cid not in catalog_ids:
                continue
            qty = _parse_qty(ing["amount"])
            if qty is None:
                continue
            unit, factor = split_unit(ing["unit"])
            per[(cid, unit)] += qty * factor * n["factor"]
        for (cid, unit), amount in per.items():
            out.append({"recipe_id": rid, "first_date": n["first_date"], "catalog_id": cid,
                        "unit": unit, "amount": float(amount)})
    return out


def _horizon(conn: Connection, start: date) -> date:
    row = conn.execute(
        """SELECT MAX(d) FROM (SELECT MAX(date) AS d FROM plan_slots UNION ALL
                               SELECT MAX(date) FROM plan_slot_persons UNION ALL
                               SELECT MAX(date) FROM cook_plan_items)""").fetchone()
    last = date.fromisoformat(row[0]) if row and row[0] else start
    return max(start, last)


def freezer_allocations(conn: Connection, from_date: Optional[str] = None) -> list[dict]:
    """What the plan reserves from the freezer stock, from from_date (default
    today) on, against the current remaining stock. Already booked-out usage
    is not reserved again.

    [{item_id, kind: 'gerecht'|'ingredient', usage_key, date, slot, person,
      recipe_id, amount, unit, short: amount that was not in stock}]

    Dishes: every planned meal with a freezer item reserves its portions.
    Ingredients (auto_use items with a catalog link): planned recipes from
    the plan/kookplan, week by week, take the stock FIFO by expiry date."""
    start = date.fromisoformat(from_date) if from_date else today()
    end = _horizon(conn, start)
    items = {r["id"]: dict(r) for r in conn.execute(
        "SELECT * FROM freezer_items WHERE portions_remaining > 0 ORDER BY expires_at, id")}
    used = {r["usage_key"] for r in conn.execute("SELECT usage_key FROM freezer_usage")}
    left = {iid: it["portions_remaining"] for iid, it in items.items()}
    allocs: list[dict] = []

    # Dishes.
    for m in slot_meals(conn, start.isoformat(), end.isoformat()):
        if m["kind"] != "vriezer" or not m["freezer_item_id"]:
            continue
        key = f"m:{m['freezer_item_id']}:{m['date']}:{m['slot']}:{m['person']}"
        if key in used:
            continue
        iid = m["freezer_item_id"]
        have = left.get(iid, 0)
        take = min(have, m["portions"])
        left[iid] = have - take
        allocs.append({"item_id": iid, "kind": "gerecht", "usage_key": key, "date": m["date"],
                       "slot": m["slot"], "person": m["person"], "recipe_id": m["recipe_id"],
                       "amount": take, "unit": "portie", "short": m["portions"] - take})

    # Loose ingredients, week by week (Sunday..Saturday), FIFO by expiry.
    ingr = [it for it in items.values()
            if it["kind"] == "ingredient" and it["auto_use"] and it["catalog_id"] and it["unit"] in FREEZER_TO_RECIPE_UNIT]
    if ingr:
        cids = {it["catalog_id"] for it in ingr}
        ws = week_start(start)
        while ws <= end:
            wstart = max(ws, start).isoformat()
            wend = (ws + timedelta(days=6)).isoformat()
            needs = sorted(_ingredient_needs(conn, wstart, wend, cids), key=lambda n: (n["first_date"], n["recipe_id"]))
            for need in needs:
                key_base = f"i:{need['recipe_id']}:{ws.isoformat()}"
                remaining = need["amount"]
                for it in ingr:
                    if it["catalog_id"] != need["catalog_id"] or FREEZER_TO_RECIPE_UNIT[it["unit"]] != need["unit"]:
                        continue
                    key = f"{key_base}:{it['id']}"
                    if key in used or remaining <= 1e-9:
                        continue
                    take = min(left.get(it["id"], 0), remaining)
                    if take <= 1e-9:
                        continue
                    left[it["id"]] -= take
                    remaining -= take
                    allocs.append({"item_id": it["id"], "kind": "ingredient", "usage_key": key,
                                   "date": need["first_date"], "slot": None, "person": None,
                                   "recipe_id": need["recipe_id"], "amount": take, "unit": it["unit"],
                                   "catalog_id": need["catalog_id"], "short": 0})
            ws += timedelta(days=7)
    return allocs


def reserved_per_item(allocs: list[dict]) -> dict[int, float]:
    out: dict[int, float] = defaultdict(float)
    for a in allocs:
        out[a["item_id"]] += a["amount"]
    return dict(out)


def book_out(conn: Connection, alloc: dict, reason: str = "plan") -> bool:
    """Book one allocation out of the stock. False when it was already booked."""
    if conn.execute("SELECT 1 FROM freezer_usage WHERE usage_key = ?", (alloc["usage_key"],)).fetchone():
        return False
    if alloc["amount"] <= 0:
        return False
    conn.execute(
        """INSERT INTO freezer_usage (item_id, usage_key, date, slot, person, recipe_id, amount, unit, reason)
           VALUES (?,?,?,?,?,?,?,?,?)""",
        (alloc["item_id"], alloc["usage_key"], alloc["date"], alloc["slot"], alloc["person"],
         alloc["recipe_id"], alloc["amount"], alloc["unit"], reason))
    conn.execute(
        """UPDATE freezer_items SET portions_remaining = max(0, portions_remaining - ?),
           updated_at = datetime('now', 'localtime') WHERE id = ?""",
        (alloc["amount"], alloc["item_id"]))
    return True


def book_out_until(conn: Connection, until: Optional[date] = None) -> int:
    """Book out everything the plan reserved for days up to and including
    `until` (default: yesterday), from the day after vriezer_afgeboekt_tot.
    Idempotent. Returns the number of bookings. Does not commit."""
    until = until or (today() - timedelta(days=1))
    row = conn.execute("SELECT value FROM app_settings WHERE key = 'vriezer_afgeboekt_tot'").fetchone()
    done = date.fromisoformat(row[0]) if row else until
    n = 0
    d = done + timedelta(days=1)
    while d <= until:
        for a in freezer_allocations(conn, d.isoformat()):
            if a["date"] == d.isoformat() and book_out(conn, a):
                n += 1
        conn.execute("INSERT INTO app_settings (key, value) VALUES ('vriezer_afgeboekt_tot', ?) "
                     "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (d.isoformat(),))
        d += timedelta(days=1)
    return n


def book_out_meal(conn: Connection, freezer_item_id: int, iso: str, slot: str) -> int:
    """Book out a planned freezer dish early (uithalen reminder ticked)."""
    n = 0
    for a in freezer_allocations(conn, iso):
        if a["kind"] == "gerecht" and a["item_id"] == freezer_item_id and a["date"] == iso and a["slot"] == slot:
            n += book_out(conn, a, "uithalen")
    return n


def stock_overview(conn: Connection) -> list[dict]:
    """Freezer stock with what the plan reserves: [{..item.., gereserveerd, vrij, reserveringen}]."""
    allocs = freezer_allocations(conn)
    per: dict[int, list] = defaultdict(list)
    for a in allocs:
        per[a["item_id"]].append(a)
    out = []
    for r in conn.execute(
            """SELECT fi.*, r.name AS recipe_name FROM freezer_items fi
               LEFT JOIN recipes r ON r.id = fi.recipe_id
               WHERE fi.portions_remaining > 0 ORDER BY fi.expires_at, fi.id"""):
        it = dict(r)
        res = per.get(it["id"], [])
        reserved = sum(a["amount"] for a in res)
        it["gereserveerd"] = round(reserved, 2)
        it["vrij"] = round(max(0.0, it["portions_remaining"] - reserved), 2)
        it["reserveringen"] = [{k: a.get(k) for k in ("date", "slot", "person", "recipe_id", "amount", "short")}
                               for a in res]
        out.append(it)
    return out


def dumps(x) -> str:
    return json.dumps(x, ensure_ascii=False)
