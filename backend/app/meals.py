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
    label, michael, rachel, source, kcal_michael, kcal_rachel}]. The shared dish
    comes first. A dish nobody eats (all portions 0) is not listed."""
    return dishes_by_slot(conn, iso, iso).get((iso, slot), [])


def dishes_by_slot(conn: Connection, start: str, end: str,
                   meals: Optional[list[dict]] = None) -> dict[tuple, list[dict]]:
    """(date, slot) -> slot_dishes for every slot in the period, from one
    slot_meals read (pass `meals` to reuse one)."""
    per: dict[tuple, list] = defaultdict(list)
    for m in (meals if meals is not None else slot_meals(conn, start, end)):
        per[(m["date"], m["slot"])].append(m)
    return {k: _group_dishes(v) for k, v in per.items()}


def _group_dishes(slot_meal_list: list[dict]) -> list[dict]:
    dishes: list[dict] = []
    for m in slot_meal_list:
        if m["kind"] == "elders":
            key = ("elders", m["person"])
        else:
            key = (m["kind"], m["recipe_id"], m["freezer_item_id"])
        hit = next((d for d in dishes if d["_key"] == key), None)
        if hit is None:
            hit = {"_key": key, "kind": m["kind"], "recipe_id": m["recipe_id"],
                   "freezer_item_id": m["freezer_item_id"], "name": m["name"], "label": m["label"],
                   "source": m["source"], "michael": 0, "rachel": 0,
                   "kcal_michael": None, "kcal_rachel": None, "kcal_geschat": False, "personen": []}
            dishes.append(hit)
        hit[m["person"]] += m["portions"]
        if m["person"] not in hit["personen"]:
            hit["personen"].append(m["person"])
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
    if not row:
        # Never booked before: start from now on, nothing retroactive.
        conn.execute("INSERT INTO app_settings (key, value) VALUES ('vriezer_afgeboekt_tot', ?)", (until.isoformat(),))
        return 0
    done = date.fromisoformat(row[0])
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


def unbook_meal(conn: Connection, freezer_item_id: int, iso: str, slot: str) -> int:
    """Undo book_out_meal (uithalen reminder un-ticked): give the stock back."""
    n = 0
    for u in conn.execute(
            """SELECT * FROM freezer_usage WHERE item_id = ? AND date = ? AND slot = ? AND reason = 'uithalen'""",
            (freezer_item_id, iso, slot)).fetchall():
        conn.execute("DELETE FROM freezer_usage WHERE id = ?", (u["id"],))
        conn.execute(
            """UPDATE freezer_items SET portions_remaining = portions_remaining + ?,
               updated_at = datetime('now', 'localtime') WHERE id = ?""", (u["amount"], freezer_item_id))
        n += 1
    return n


# ------------------------------------------------------------------ labels

SHORT_DAYS = ["ma", "di", "wo", "do", "vr", "za", "zo"]
SHORT_MONTHS = ["jan", "feb", "mrt", "apr", "mei", "jun", "jul", "aug", "sep", "okt", "nov", "dec"]
PERSON_NAMES = {"michael": "Michael", "rachel": "Rachel"}


def moment_label(iso: Optional[str], slot: Optional[str] = None) -> str:
    """'wo 9 dec diner'."""
    if not iso:
        return ""
    d = date.fromisoformat(iso)
    out = f"{SHORT_DAYS[d.weekday()]} {d.day} {SHORT_MONTHS[d.month - 1]}"
    return f"{out} {slot}" if slot else out


def fmt_num(x: Optional[float]) -> str:
    if x is None:
        return ""
    return f"{round(x, 2):g}".replace(".", ",")


# ------------------------------------------------------------------ freezer stock items

FREEZER_KINDS = ("gerecht", "ingredient")
FREEZER_ITEM_KEYS = {"soort", "naam", "recept", "recept_id", "hoeveelheid", "porties", "totaal", "eenheid",
                     "kcal_per_portie", "eiwit_per_portie", "geschat", "ingevroren_op", "houdbaar_tot",
                     "automatisch_gebruiken", "notitie", "catalogus_id", "toegevoegd_door", "id"}
DEFAULT_MONTHS = {"gerecht": 3, "ingredient": 6}


def _add_months(d: date, months: int) -> date:
    import calendar
    total = d.month - 1 + months
    year, month = d.year + total // 12, total % 12 + 1
    return date(year, month, min(d.day, calendar.monthrange(year, month)[1]))


def _norm(t: Optional[str]) -> str:
    return " ".join((t or "").strip().lower().split())


def _num_field(raw: dict, key: str, label: str, errors: list, minimum: float = 0,
               strict_positive=False) -> Optional[float]:
    v = raw.get(key)
    if v in (None, ""):
        return None
    if isinstance(v, bool):
        errors.append(f"{label}: '{key}' moet een getal zijn")
        return None
    try:
        f = float(str(v).replace(",", "."))
    except ValueError:
        errors.append(f"{label}: '{key}' moet een getal zijn")
        return None
    if f < minimum or (strict_positive and f <= 0) or f > 100000:
        errors.append(f"{label}: '{key}' moet {'groter dan' if strict_positive else 'minstens'} {minimum:g} zijn")
        return None
    return f


def validate_freezer_item(conn: Connection, raw, label: str, errors: list, warnings: list,
                          existing: Optional[dict] = None) -> Optional[dict]:
    """A freezer stock item from Dutch keys (API, form, import) -> column
    dict for save_freezer_item, or None with errors filled.

    Keys: soort (gerecht|ingredient), naam, recept (titel of id) / recept_id,
    hoeveelheid (or porties: what is in the freezer now), totaal, eenheid
    (portie|g|ml|stuk), kcal_per_portie, eiwit_per_portie, geschat,
    ingevroren_op, houdbaar_tot, automatisch_gebruiken, notitie, catalogus_id,
    toegevoegd_door. With `existing` (a freezer_items row as dict) missing keys
    keep their current value (edit)."""
    if not isinstance(raw, dict):
        errors.append(f"{label}: moet een object zijn")
        return None
    n = len(errors)
    extra = set(raw) - FREEZER_ITEM_KEYS
    if extra:
        warnings.append(f"{label}: onbekende velden genegeerd: {', '.join(sorted(extra))}")
    ex = existing or {}
    kind = raw.get("soort", ex.get("kind") or "gerecht")
    if kind in ("ingrediënt", "ingredienten", "ingrediënten"):
        kind = "ingredient"
    if kind not in FREEZER_KINDS:
        errors.append(f"{label}: 'soort' moet gerecht of ingredient zijn")
        kind = "gerecht"

    recipe = None
    rid = ex.get("recipe_id")
    ref = raw.get("recept_id", raw.get("recept")) if ("recept_id" in raw or "recept" in raw) else "__keep__"
    if ref != "__keep__":
        if ref in (None, ""):
            rid = None
        elif isinstance(ref, bool):
            errors.append(f"{label}: 'recept' moet een titel of id zijn")
        elif isinstance(ref, (int, float)) or (isinstance(ref, str) and ref.strip().isdigit()):
            row = conn.execute("SELECT id FROM recipes WHERE id = ?", (int(ref),)).fetchone()
            if not row:
                errors.append(f"{label}: recept met id {int(ref)} bestaat niet")
            rid = int(ref) if row else None
        elif isinstance(ref, str):
            key = _norm(ref)
            rid = next((r["id"] for r in conn.execute("SELECT id, name FROM recipes ORDER BY archived_at IS NOT NULL, id")
                        if _norm(r["name"]) == key), None)
            if rid is None:
                if "naam" in raw or ex:
                    warnings.append(f"{label}: recept '{ref}' niet gevonden; opgeslagen zonder recept")
                else:
                    errors.append(f"{label}: recept '{ref}' niet gevonden (geef 'naam' voor iets zonder recept)")
        else:
            errors.append(f"{label}: 'recept' moet een titel of id zijn")
    if rid:
        recipe = conn.execute("SELECT id, name, freezer_months, kcal_per_portion, protein_per_portion FROM recipes "
                              "WHERE id = ?", (rid,)).fetchone()

    name = raw.get("naam", ex.get("name"))
    if name is not None and not isinstance(name, str):
        errors.append(f"{label}: 'naam' moet tekst zijn")
        name = None
    name = " ".join((name or "").split()) or (recipe["name"] if recipe else None)
    if not name:
        errors.append(f"{label}: 'naam' ontbreekt")
    elif len(name) > 120:
        errors.append(f"{label}: 'naam' is te lang (max 120 tekens)")

    unit = raw.get("eenheid", ex.get("unit") or ("portie" if kind == "gerecht" else "g"))
    unit = {"porties": "portie", "gram": "g", "stuks": "stuk"}.get(unit, unit)
    if unit not in FREEZER_UNITS:
        errors.append(f"{label}: 'eenheid' moet portie, g, ml of stuk zijn")

    qty_key = "hoeveelheid" if "hoeveelheid" in raw else "porties"
    qty = _num_field(raw, qty_key, label, errors)
    remaining = qty if qty is not None else ex.get("portions_remaining")
    if remaining is None and len(errors) == n:
        errors.append(f"{label}: 'hoeveelheid' ontbreekt")
    total = _num_field(raw, "totaal", label, errors, strict_positive=True)
    if total is None:
        total = max(ex.get("portions_total") or 0, remaining or 0)
    if remaining is not None and total is not None and remaining > total:
        total = remaining
    if total is not None and total <= 0 and len(errors) == n:
        errors.append(f"{label}: 'hoeveelheid' moet groter dan 0 zijn")

    kcal = _num_field(raw, "kcal_per_portie", label, errors) if "kcal_per_portie" in raw else ex.get(
        "kcal_per_portion", recipe["kcal_per_portion"] if recipe and not ex else None)
    prot = _num_field(raw, "eiwit_per_portie", label, errors) if "eiwit_per_portie" in raw else ex.get(
        "protein_per_portion", recipe["protein_per_portion"] if recipe and not ex else None)
    estimated = bool(raw["geschat"]) if "geschat" in raw else bool(ex.get("estimated", 0))
    auto_use = bool(raw["automatisch_gebruiken"]) if "automatisch_gebruiken" in raw else bool(ex.get("auto_use", 1))

    def _d(key, current):
        v = raw.get(key, current)
        if v in (None, ""):
            return None
        try:
            return date.fromisoformat(str(v).strip()[:10]).isoformat()
        except ValueError:
            errors.append(f"{label}: '{key}' is geen geldige datum (JJJJ-MM-DD)")
            return None

    frozen = _d("ingevroren_op", ex.get("frozen_at")) or today().isoformat()
    expires = _d("houdbaar_tot", ex.get("expires_at"))
    if not expires:
        months = (recipe["freezer_months"] if recipe and recipe["freezer_months"] else DEFAULT_MONTHS[kind])
        expires = _add_months(date.fromisoformat(frozen), months).isoformat()
    note = raw.get("notitie", ex.get("note"))
    if note is not None and not isinstance(note, str):
        errors.append(f"{label}: 'notitie' moet tekst zijn")
        note = None
    added_by = raw.get("toegevoegd_door", ex.get("added_by"))
    if added_by not in (None, *PERSONS):
        errors.append(f"{label}: 'toegevoegd_door' moet michael of rachel zijn")
    catalog_id = ex.get("catalog_id") if ex and _norm(ex.get("name")) == _norm(name) else None
    if raw.get("catalogus_id") not in (None, ""):
        try:
            catalog_id = int(raw["catalogus_id"])
        except (TypeError, ValueError):
            errors.append(f"{label}: 'catalogus_id' moet een getal zijn")
        else:
            if not conn.execute("SELECT 1 FROM ingredient_catalog WHERE id = ?", (catalog_id,)).fetchone():
                errors.append(f"{label}: catalogus_id {catalog_id} bestaat niet")
    if len(errors) > n:
        return None
    return {"kind": kind, "name": name, "recipe_id": rid, "portions_total": total,
            "portions_remaining": remaining, "unit": unit, "kcal_per_portion": kcal,
            "protein_per_portion": prot, "estimated": int(estimated), "catalog_id": catalog_id,
            "auto_use": int(auto_use), "note": (note or "").strip() or None, "frozen_at": frozen,
            "expires_at": expires, "added_by": added_by}


def save_freezer_item(conn: Connection, item: dict, item_id: Optional[int] = None) -> int:
    """Insert (item_id None) or update a freezer stock item from
    validate_freezer_item's dict. Loose ingredients get a catalog link from
    their name (made when missing). Does not commit. Returns the id."""
    if item["kind"] == "ingredient" and not item.get("catalog_id"):
        from app.shopping import create_catalog_item, resolve_catalog_id
        item["catalog_id"] = resolve_catalog_id(conn, item["name"]) or create_catalog_item(conn, item["name"])
    cols = ("kind", "name", "recipe_id", "portions_total", "portions_remaining", "unit", "kcal_per_portion",
            "protein_per_portion", "estimated", "catalog_id", "auto_use", "note", "frozen_at", "expires_at",
            "added_by")
    vals = [item.get(c) for c in cols]
    if item_id is None:
        return conn.execute(f"INSERT INTO freezer_items ({', '.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                            vals).lastrowid
    conn.execute(f"UPDATE freezer_items SET {', '.join(c + ' = ?' for c in cols)}, "
                 f"updated_at = datetime('now', 'localtime') WHERE id = ?", (*vals, item_id))
    return item_id


def write_freezer_item(conn: Connection, raw: dict, item_id: Optional[int] = None,
                       label: str = "Vriezeritem") -> tuple[Optional[int], list, list]:
    """validate + save in one call: (id or None, errors, warnings). For imports."""
    errors: list = []
    warnings: list = []
    existing = None
    if item_id is not None:
        row = conn.execute("SELECT * FROM freezer_items WHERE id = ?", (item_id,)).fetchone()
        if not row:
            return None, [f"{label}: vriezeritem {item_id} bestaat niet"], warnings
        existing = dict(row)
    item = validate_freezer_item(conn, raw, label, errors, warnings, existing)
    if item is None:
        return None, errors, warnings
    return save_freezer_item(conn, item, item_id), errors, warnings


def take_out(conn: Connection, item_id: int, amount: float, person: Optional[str] = None,
             reason: str = "handmatig", iso: Optional[str] = None) -> None:
    """Take stock out by hand (recorded in freezer_usage). Does not commit."""
    import uuid
    conn.execute(
        """INSERT INTO freezer_usage (item_id, usage_key, date, slot, person, recipe_id, amount, unit, reason)
           SELECT id, ?, ?, NULL, ?, recipe_id, ?, unit, ? FROM freezer_items WHERE id = ?""",
        (f"h:{item_id}:{uuid.uuid4().hex}", iso or today().isoformat(), person, amount, reason, item_id))
    conn.execute("""UPDATE freezer_items SET portions_remaining = max(0, portions_remaining - ?),
                    updated_at = datetime('now', 'localtime') WHERE id = ?""", (amount, item_id))


def usage_out(r) -> dict:
    return {"id": r["id"], "vriezer_id": r["item_id"], "naam": r["item_name"] if "item_name" in r.keys() else None,
            "datum": r["date"], "vak": r["slot"], "persoon": r["person"], "recept_id": r["recipe_id"],
            "hoeveelheid": r["amount"], "eenheid": r["unit"], "reden": r["reason"],
            "moment": moment_label(r["date"], r["slot"]), "geboekt_op": r["created_at"]}


def freezer_history(conn: Connection, item_id: Optional[int] = None, since: Optional[str] = None,
                    limit: int = 200) -> list[dict]:
    """What was taken out of the freezer stock, newest first."""
    q = """SELECT fu.*, fi.name AS item_name FROM freezer_usage fu JOIN freezer_items fi ON fi.id = fu.item_id
           WHERE 1=1"""
    args: list = []
    if item_id is not None:
        q += " AND fu.item_id = ?"
        args.append(item_id)
    if since:
        q += " AND COALESCE(fu.date, substr(fu.created_at, 1, 10)) >= ?"
        args.append(since)
    q += " ORDER BY COALESCE(fu.date, fu.created_at) DESC, fu.id DESC LIMIT ?"
    args.append(limit)
    return [usage_out(r) for r in conn.execute(q, args)]


def freezer_item_out(conn: Connection, it: dict, history: bool = True) -> dict:
    """Dutch API shape of a freezer item (a stock_overview entry or a plain row)."""
    recipes = {}
    if it.get("recipe_id"):
        r = conn.execute("SELECT name, archived_at FROM recipes WHERE id = ?", (it["recipe_id"],)).fetchone()
        recipes = dict(r) if r else {}
    cat = None
    if it.get("catalog_id"):
        c = conn.execute("SELECT name FROM ingredient_catalog WHERE id = ?", (it["catalog_id"],)).fetchone()
        cat = c["name"] if c else None
    res = it.get("reserveringen", [])
    rec_names = {}
    for a in res:
        if a.get("recipe_id") and a["recipe_id"] not in rec_names:
            row = conn.execute("SELECT name FROM recipes WHERE id = ?", (a["recipe_id"],)).fetchone()
            rec_names[a["recipe_id"]] = row["name"] if row else None
    out = {
        "id": it["id"], "soort": it["kind"], "naam": it["name"], "recept_id": it.get("recipe_id"),
        "recept": recipes.get("name"), "recept_gearchiveerd": bool(recipes.get("archived_at")),
        "hoeveelheid": it["portions_remaining"], "totaal": it["portions_total"], "eenheid": it["unit"],
        "kcal_per_portie": it.get("kcal_per_portion"), "eiwit_per_portie": it.get("protein_per_portion"),
        "geschat": bool(it.get("estimated")), "ingevroren_op": it.get("frozen_at"),
        "houdbaar_tot": it.get("expires_at"), "automatisch_gebruiken": bool(it.get("auto_use")),
        "catalogus_id": it.get("catalog_id"), "catalogus_naam": cat, "notitie": it.get("note"),
        "toegevoegd_door": it.get("added_by"),
        "gereserveerd": it.get("gereserveerd", 0.0),
        "vrij": it.get("vrij", it["portions_remaining"]),
        "reserveringen": [{
            "datum": a["date"], "vak": a.get("slot"), "persoon": a.get("person"),
            "recept_id": a.get("recipe_id"), "recept": rec_names.get(a.get("recipe_id")),
            "hoeveelheid": a["amount"], "tekort": a.get("short") or 0,
            "moment": moment_label(a["date"], a.get("slot")),
        } for a in res],
    }
    if history:
        out["geschiedenis"] = freezer_history(conn, it["id"], limit=20)
    return out


def freezer_stock(conn: Connection) -> dict:
    """Vriezervoorraad for the API / page: two sections with reserved and free amounts."""
    items = [freezer_item_out(conn, it) for it in stock_overview(conn)]
    row = conn.execute("SELECT value FROM app_settings WHERE key = 'vriezer_afgeboekt_tot'").fetchone()
    return {"gerechten": [i for i in items if i["soort"] == "gerecht"],
            "ingredienten": [i for i in items if i["soort"] == "ingredient"],
            "afgeboekt_tot": row[0] if row else None}


# ------------------------------------------------------------------ per person choices

def person_rows(conn: Connection, start: str, end: str) -> dict[tuple, dict]:
    """(date, slot, person) -> plan_slot_persons row with recipe/freezer names."""
    return {(r["date"], r["slot"], r["person"]): dict(r) for r in conn.execute(
        """SELECT psp.*, r.name AS recipe_name, fi.name AS freezer_name, fi.unit AS freezer_unit
           FROM plan_slot_persons psp
           LEFT JOIN recipes r ON r.id = psp.recipe_id
           LEFT JOIN freezer_items fi ON fi.id = psp.freezer_item_id
           WHERE psp.date BETWEEN ? AND ?""", (start, end))}


def person_out(row: Optional[dict]) -> Optional[dict]:
    """API shape of one person's deviation, or None (eats the shared dish)."""
    if not row:
        return None
    name = row.get("recipe_name") or row.get("freezer_name") or row.get("label")
    if row["kind"] == "elders":
        name = row.get("label") or "Elders"
    return {"soort": row["kind"], "recept_id": row.get("recipe_id"), "recept": row.get("recipe_name"),
            "vriezer_id": row.get("freezer_item_id"), "vriezer_naam": row.get("freezer_name"),
            "naam": name, "porties": row["portions"], "label": row.get("label"), "kcal": row.get("kcal"),
            "eiwit": row.get("protein"), "notitie": row.get("note"),
            "kcal_geschat": row["kind"] == "elders" and row.get("kcal") is not None,
            "verwijderd": row["kind"] != "elders" and not row.get("recipe_id") and not row.get("freezer_item_id")}


PERSON_CHOICES = ("gedeeld", "niets", "recept", "vriezer", "elders")


def validate_person_choice(conn: Connection, raw, label: str, errors: list) -> Optional[dict]:
    """{soort: gedeeld|niets|recept|vriezer|elders, recept_id, vriezer_id,
    porties, label, kcal, eiwit, notitie} -> clean dict or None."""
    if not isinstance(raw, dict):
        errors.append(f"{label}: moet een object zijn")
        return None
    n = len(errors)
    kind = raw.get("soort")
    if kind not in PERSON_CHOICES:
        errors.append(f"{label}: 'soort' moet gedeeld, niets, recept, vriezer of elders zijn")
        return None
    out = {"soort": kind, "recept_id": None, "vriezer_id": None, "label": None, "kcal": None, "eiwit": None,
           "notitie": None}
    portions = _num_field(raw, "porties", label, errors)
    out["porties"] = 1.0 if portions is None else portions
    if kind == "recept":
        rid = raw.get("recept_id")
        if rid is None and isinstance(raw.get("recept"), str):
            key = _norm(raw["recept"])
            rid = next((r["id"] for r in conn.execute("SELECT id, name FROM recipes ORDER BY archived_at IS NOT NULL, id")
                        if _norm(r["name"]) == key), None)
            if rid is None:
                errors.append(f"{label}: recept '{raw['recept']}' niet gevonden")
        elif not isinstance(rid, int) or isinstance(rid, bool) or not conn.execute(
                "SELECT 1 FROM recipes WHERE id = ?", (rid,)).fetchone():
            errors.append(f"{label}: recept_id ontbreekt of bestaat niet")
        out["recept_id"] = rid
    elif kind == "vriezer":
        fid = raw.get("vriezer_id")
        if not isinstance(fid, int) or isinstance(fid, bool) or not conn.execute(
                "SELECT 1 FROM freezer_items WHERE id = ?", (fid,)).fetchone():
            errors.append(f"{label}: vriezer_id ontbreekt of bestaat niet")
        out["vriezer_id"] = fid
    elif kind == "elders":
        out["kcal"] = _num_field(raw, "kcal", label, errors)
        out["eiwit"] = _num_field(raw, "eiwit", label, errors)
        lab = raw.get("label")
        if lab is not None and not isinstance(lab, str):
            errors.append(f"{label}: 'label' moet tekst zijn")
            lab = None
        out["label"] = (lab or "").strip()[:80] or None
    if kind in ("recept", "vriezer") and out["porties"] <= 0:
        errors.append(f"{label}: 'porties' moet groter dan 0 zijn")
    note = raw.get("notitie")
    out["notitie"] = note.strip()[:200] or None if isinstance(note, str) else None
    if len(errors) > n:
        return None
    return out


def apply_person_choice(conn: Connection, iso: str, slot: str, person: str, choice: dict) -> None:
    """Write a validated person choice. gedeeld: back to the shared dish
    (restore_shared with porties); niets: no deviation and 0 shared portions.
    Does not commit."""
    kind = choice["soort"]
    if kind == "gedeeld":
        set_person(conn, iso, slot, person, None)
        restore_shared(conn, iso, slot, person, choice.get("porties") or 1)
    elif kind == "niets":
        set_person(conn, iso, slot, person, None)
        restore_shared(conn, iso, slot, person, 0)
    else:
        set_person(conn, iso, slot, person, kind, recipe_id=choice.get("recept_id"),
                   freezer_item_id=choice.get("vriezer_id"), portions=choice.get("porties") or 1,
                   label=choice.get("label"), kcal=choice.get("kcal"), protein=choice.get("eiwit"),
                   note=choice.get("notitie"))


def dishes_out(dishes: list[dict]) -> list[dict]:
    return [{**d, "soort": d["kind"], "naam": d["name"], "vriezer_id": d["freezer_item_id"]} for d in dishes]


def totals_text(totals: dict) -> str:
    """'Michael 1.850 kcal · Rachel 1.420 + ca. 900 geschat · 1 vak onbekend'."""
    def n(x):
        return f"{x:,}".replace(",", ".")
    parts = []
    unknown = 0
    for p in PERSONS:
        t = totals[p]
        if not t["kcal_bekend"] and not t["kcal_geschat"] and not t["onbekend"]:
            continue
        txt = f"{PERSON_NAMES[p]} {n(t['kcal_bekend'])}"
        if t["kcal_geschat"]:
            txt += f" + ca. {n(t['kcal_geschat'])} geschat"
        else:
            txt += " kcal"
        parts.append(txt)
        unknown += len(t["onbekend"])
    if unknown:
        parts.append(f"{unknown} {'vak' if unknown == 1 else 'vakken'} onbekend")
    return " · ".join(parts)


def slot_export(conn: Connection, start: str, end: str) -> list[dict]:
    """Per slot with something in it (for export): [{datum, vak, gedeeld,
    personen: {michael, rachel}, gerechten}] where gedeeld is the plan_slots
    dish ({recept_id, recept, vriezer_id, vriezer_naam, michael, rachel}) or None."""
    shared = {(r["date"], r["slot"]): dict(r) for r in conn.execute(
        """SELECT ps.*, r.name AS recipe_name, fi.name AS freezer_name FROM plan_slots ps
           LEFT JOIN recipes r ON r.id = ps.recipe_id LEFT JOIN freezer_items fi ON fi.id = ps.freezer_item_id
           WHERE ps.date BETWEEN ? AND ?""", (start, end))}
    persons = person_rows(conn, start, end)
    all_meals = slot_meals(conn, start, end)
    dishes = dishes_by_slot(conn, start, end, all_meals)
    keys = set(shared) | {(d, s) for d, s, _ in persons}
    out = []
    for d, s in sorted(keys, key=lambda k: (k[0], SLOT_ORDER[k[1]])):
        ps = shared.get((d, s))
        g = None
        if ps and (ps["recipe_id"] or ps["freezer_item_id"]):
            g = {"recept_id": ps["recipe_id"], "recept": ps["recipe_name"], "vriezer_id": ps["freezer_item_id"],
                 "vriezer_naam": ps["freezer_name"], "michael": ps["portions_michael"],
                 "rachel": ps["portions_rachel"]}
        out.append({"datum": d, "vak": s, "gedeeld": g,
                    "personen": {p: person_out(persons.get((d, s, p))) for p in PERSONS},
                    "gerechten": dishes_out(dishes.get((d, s), []))})
    return out


def dumps(x) -> str:
    return json.dumps(x, ensure_ascii=False)
