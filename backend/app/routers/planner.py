from fastapi import APIRouter, Body, Depends, HTTPException
from sqlite3 import Connection
from datetime import date, timedelta
from math import ceil
from typing import Optional
from app.database import get_db
from app.health import grade as health_grade
from app.grocery import combine as combine_groceries
from app.models import PlanSlotIn, GroceryRequest, SideDishIn, SuggestIn

router = APIRouter(prefix="/plan", tags=["planner"])

# A planning week runs Sunday through Saturday.
DAYS = ["sun", "mon", "tue", "wed", "thu", "fri", "sat"]
SLOTS = ["ontbijt", "lunch", "diner", "snack"]
MEAL_TAGS = set(SLOTS)
COOLDOWN_DAYS = 14
FREEZER_BOOST_WINDOW_DAYS = 14

# Healthiness is a gentle nudge, not a gate: a 100/100 recipe gains +0.75 and a
# 0/100 loses 0.75, versus the 1.5 cooldown penalty and the 1-5 rating base.
# Unscored recipes (health_score IS NULL) are unaffected.
HEALTH_WEIGHT = 0.75


def _week_start(week_start: str) -> str:
    """Normalize any date to the Sunday that starts its week."""
    try:
        d = date.fromisoformat(week_start)
    except ValueError:
        raise HTTPException(400, f"Ongeldige datum: {week_start!r} (gebruik JJJJ-MM-DD)")
    return (d - timedelta(days=(d.weekday() + 1) % 7)).isoformat()


def week_start_of(d: date) -> str:
    return _week_start(d.isoformat())


def day_key(d: date) -> str:
    return DAYS[(d.weekday() + 1) % 7]


def _today() -> date:
    # Indirection so tests can freeze "today" via monkeypatch.
    return date.today()


def _day_date(week_start: str, day: str) -> date:
    return date.fromisoformat(week_start) + timedelta(days=DAYS.index(day))


def _check_day_slot(day: str, slot: str) -> None:
    if day not in DAYS:
        raise HTTPException(404, "Unknown day")
    if slot not in SLOTS:
        raise HTTPException(404, "Unknown slot")


def _recent_planned_dates(conn: Connection, before: date, cutoff: date) -> dict[int, str]:
    """recipe_id -> most recent planned dinner date on/after `cutoff` and
    strictly before `before`. A dish that was on the menu recently is treated
    like a real cook session for cooldown scoring — you presumably ate it.
    """
    out: dict[int, str] = {}
    for row in conn.execute(
        """SELECT recipe_id, MAX(date) AS d FROM plan_slots
           WHERE recipe_id IS NOT NULL AND slot = 'diner' AND date >= ? AND date < ?
           GROUP BY recipe_id""",
        (cutoff.isoformat(), before.isoformat()),
    ).fetchall():
        out[row["recipe_id"]] = row["d"]
    return out


def _non_dinner_ids(conn: Connection) -> set[int]:
    """Recipes tagged with a meal moment, but not 'diner' (e.g. only
    'ontbijt'): never suggested for dinner. Untagged recipes stay eligible."""
    tags: dict[int, set] = {}
    for row in conn.execute("SELECT recipe_id, tag FROM recipe_tags").fetchall():
        tags.setdefault(row["recipe_id"], set()).add(row["tag"])
    return {rid for rid, t in tags.items() if (t & MEAL_TAGS) and "diner" not in t}


def _score_recipes(conn: Connection, week_start: str) -> list[dict]:
    ws_date = date.fromisoformat(week_start)
    cutoff_date = ws_date - timedelta(days=COOLDOWN_DAYS)
    cutoff = cutoff_date.isoformat()
    recent_planned = _recent_planned_dates(conn, before=ws_date, cutoff=cutoff_date)
    skip = _non_dinner_ids(conn)
    rows = conn.execute("""
        SELECT
            r.id,
            r.name,
            r.is_vegetarian,
            r.is_vegan,
            r.health_score,
            AVG(rt.stars) as avg_stars,
            COUNT(DISTINCT rt.id) as rating_count,
            MAX(cs.cooked_at) as last_cooked
        FROM recipes r
        LEFT JOIN cook_sessions cs ON cs.recipe_id = r.id
        LEFT JOIN ratings rt ON rt.cook_session_id = cs.id
        WHERE r.is_side_dish = 0 AND r.is_baking = 0 AND r.is_advent = 0 AND r.archived_at IS NULL
        GROUP BY r.id
    """).fetchall()

    scored = []
    for row in rows:
        r = dict(row)
        if r["id"] in skip:
            continue
        score = r["avg_stars"] or 3.0
        if r["rating_count"] == 0:
            score += 0.5  # boost unrated (try new dishes)
        last_activity = max(
            (v for v in (r["last_cooked"], recent_planned.get(r["id"])) if v),
            default=None,
        )
        if last_activity and last_activity >= cutoff:
            score -= 1.5  # soft cooldown penalty (real cook OR a recent plan entry)
        if r["health_score"] is not None:
            score += ((r["health_score"] - 50) / 50) * HEALTH_WEIGHT  # gentle health nudge
        r["health_grade"] = health_grade(r["health_score"])
        r["score"] = score
        scored.append(r)

    scored.sort(key=lambda x: x["score"], reverse=True)
    return scored


def sync_cooked_meal(conn: Connection, recipe_id: int, when: date) -> Optional[dict]:
    """Reflect a just-cooked or retroactively-logged meal onto that day's dinner.

    - locked dinner, or the dinner already holds this same recipe: no-op -> None
    - empty dinner: fill it -> None
    - a *different* unlocked dinner already planned: leave it, return a
      conflict dict so the caller can ask the user whether to overwrite
    """
    ws = week_start_of(when)
    day = day_key(when)
    row = conn.execute(
        "SELECT recipe_id, locked FROM plan_slots WHERE date=? AND slot='diner'", (when.isoformat(),)
    ).fetchone()
    if row and row["locked"]:
        return None
    if row and row["recipe_id"] == recipe_id:
        return None
    if row and row["recipe_id"] is not None:
        def _name(rid):
            hit = conn.execute("SELECT name FROM recipes WHERE id=?", (rid,)).fetchone()
            return hit["name"] if hit else None
        return {
            "week_start": ws, "day": day,
            "existing_recipe_id": row["recipe_id"], "existing_recipe_name": _name(row["recipe_id"]),
            "cooked_recipe_id": recipe_id, "cooked_recipe_name": _name(recipe_id),
        }
    conn.execute(
        """INSERT INTO plan_slots (date, slot, recipe_id, locked, freezer_item_id)
           VALUES (?, 'diner', ?, 0, NULL)
           ON CONFLICT(date, slot) DO UPDATE SET recipe_id=excluded.recipe_id""",
        (when.isoformat(), recipe_id),
    )
    return None


def _freezer_candidates(conn: Connection, week_start: str) -> list[dict]:
    """Freezer dishes within FREEZER_BOOST_WINDOW_DAYS of expiry (or already
    overdue), soonest first. Deliberately bypasses _score_recipes/cooldown:
    this answers "eat existing leftovers", not "should I cook this again".
    Dishes without a recipe (or with an archived stand-in recipe) come with
    recipe_id None and the item's own name. Items the plan already reserves
    completely are left out."""
    from app import meals
    horizon = (date.fromisoformat(week_start) + timedelta(days=FREEZER_BOOST_WINDOW_DAYS)).isoformat()
    rows = conn.execute(
        """SELECT fi.id AS freezer_item_id, fi.recipe_id, fi.portions_remaining, fi.expires_at,
                  fi.name AS item_name, r.name, r.is_vegetarian, r.archived_at,
                  r.is_side_dish, r.is_baking, r.is_advent
           FROM freezer_items fi
           LEFT JOIN recipes r ON r.id = fi.recipe_id
           WHERE fi.expires_at <= ? AND fi.kind = 'gerecht' AND fi.portions_remaining > 0
           ORDER BY fi.expires_at ASC""",
        (horizon,)
    ).fetchall()
    reserved = meals.reserved_per_item(meals.freezer_allocations(conn))
    out = []
    for r in rows:
        if r["recipe_id"] and (r["is_side_dish"] or r["is_baking"] or r["is_advent"]):
            continue
        if r["portions_remaining"] - reserved.get(r["freezer_item_id"], 0) <= 1e-9:
            continue
        c = {"freezer_item_id": r["freezer_item_id"], "recipe_id": r["recipe_id"],
             "portions_remaining": r["portions_remaining"], "expires_at": r["expires_at"],
             "name": r["name"] or r["item_name"], "is_vegetarian": r["is_vegetarian"] or 0}
        if not r["recipe_id"] or r["archived_at"]:
            c.update(recipe_id=None, name=r["item_name"])
        out.append(c)
    return out


def get_week_data(conn: Connection, ws: str) -> dict:
    """{day: {"date": iso, "ontbijt": slot|None, "lunch": ..., "diner": ..., "snack": ...,
    "totalen": {...}}} in Sunday..Saturday order. A slot is None when it has
    no shared dish, no sides and no person rows.

    Per slot the shared dish keeps its old keys (recipe_id, recipe_name,
    portions_*, freezer_item_id, freezer, sides, locked). Added: "naam" (recipe
    or freezer item name), "personen": {"michael": deviation|None, "rachel": ...}
    (meals.person_out) and "gerechten" (meals.slot_dishes: every dish in the
    slot with portions per person). Per day "totalen": meals.day_totals per
    person plus "tekst"."""
    from app import meals
    start = date.fromisoformat(ws)
    end = (start + timedelta(days=6)).isoformat()
    rows = conn.execute(
        """SELECT ps.*, r.name AS recipe_name FROM plan_slots ps
           LEFT JOIN recipes r ON r.id = ps.recipe_id
           WHERE ps.date BETWEEN ? AND ?""",
        (ws, end),
    ).fetchall()
    side_rows = conn.execute(
        """SELECT pss.date, pss.slot, pss.recipe_id, r.name AS recipe_name
           FROM plan_slot_sides pss JOIN recipes r ON r.id = pss.recipe_id
           WHERE pss.date BETWEEN ? AND ? ORDER BY pss.id""",
        (ws, end),
    ).fetchall()
    slots = {(r["date"], r["slot"]): dict(r) for r in rows}
    sides: dict[tuple, list] = {}
    for s in side_rows:
        sides.setdefault((s["date"], s["slot"]), []).append(
            {"recipe_id": s["recipe_id"], "recipe_name": s["recipe_name"]}
        )
    persons = meals.person_rows(conn, ws, end)
    all_meals = meals.slot_meals(conn, ws, end)
    dishes = meals.dishes_by_slot(conn, ws, end, all_meals)

    result = {}
    for i, day in enumerate(DAYS):
        iso = (start + timedelta(days=i)).isoformat()
        entry_day = {"date": iso}
        for slot in SLOTS:
            entry = slots.get((iso, slot))
            slot_sides = sides.get((iso, slot), [])
            pers = {p: meals.person_out(persons.get((iso, slot, p))) for p in meals.PERSONS}
            if entry is None and not slot_sides and not any(pers.values()):
                entry_day[slot] = None
                continue
            e = entry or {
                "date": iso, "slot": slot, "recipe_id": None, "recipe_name": None,
                "portions_michael": 0 if pers["michael"] else 1, "portions_rachel": 0 if pers["rachel"] else 1,
                "locked": 0, "freezer_item_id": None,
            }
            e.pop("id", None)
            e["locked"] = bool(e["locked"])
            e["sides"] = slot_sides
            e["freezer"] = None
            if e.get("freezer_item_id"):
                fi = conn.execute(
                    """SELECT portions_remaining, portions_total, expires_at, name, unit, kcal_per_portion, recipe_id
                       FROM freezer_items WHERE id = ?""",
                    (e["freezer_item_id"],)
                ).fetchone()
                e["freezer"] = dict(fi) if fi else None
            e["naam"] = e["recipe_name"] or (e["freezer"] or {}).get("name")
            e["personen"] = pers
            e["gerechten"] = meals.dishes_out(dishes.get((iso, slot), []))
            entry_day[slot] = e
        day_meals = [m for m in all_meals if m["date"] == iso]
        totals = meals.day_totals(day_meals)
        totals["tekst"] = meals.totals_text(totals) if day_meals else ""
        entry_day["totalen"] = totals
        result[day] = entry_day
    return result


@router.get("/{week_start}")
def get_week(week_start: str, conn: Connection = Depends(get_db)):
    return get_week_data(conn, _week_start(week_start))


def _week_dinner_state(conn: Connection, ws: str):
    end = (date.fromisoformat(ws) + timedelta(days=6)).isoformat()
    rows = conn.execute(
        "SELECT date, recipe_id, locked FROM plan_slots WHERE slot='diner' AND date BETWEEN ? AND ?",
        (ws, end),
    ).fetchall()
    to_day = {(date.fromisoformat(ws) + timedelta(days=i)).isoformat(): d for i, d in enumerate(DAYS)}
    locked_days = {to_day[r["date"]] for r in rows if r["locked"]}
    filled_days = {to_day[r["date"]] for r in rows if r["recipe_id"] is not None}
    # Everything already on this week's dinner menu (locked or not) is off the
    # table — you don't want the same dish suggested twice in one week.
    planned_recipe_ids = {r["recipe_id"] for r in rows if r["recipe_id"] is not None}
    return locked_days, filled_days, planned_recipe_ids


def _week_freezer_ids(conn: Connection, ws: str) -> set:
    end = (date.fromisoformat(ws) + timedelta(days=6)).isoformat()
    return {r[0] for r in conn.execute(
        """SELECT freezer_item_id FROM plan_slots WHERE freezer_item_id IS NOT NULL AND date BETWEEN ? AND ?
           UNION SELECT freezer_item_id FROM plan_slot_persons WHERE freezer_item_id IS NOT NULL
           AND date BETWEEN ? AND ?""", (ws, end, ws, end))}


@router.post("/suggest/{week_start}")
def suggest_week(
    week_start: str,
    vegetarian_only: bool = False,
    body: Optional[SuggestIn] = None,
    conn: Connection = Depends(get_db),
):
    """Dinner suggestions for every open day of the week."""
    ws = _week_start(week_start)
    exclude_ids = set(body.exclude_recipe_ids) if body else set()
    locked_days, filled_days, planned_recipe_ids = _week_dinner_state(conn, ws)
    # Only suggest for days that are neither locked nor already filled, so
    # re-rolling after applying a few suggestions only touches what's still open.
    open_days = [d for d in DAYS if d not in locked_days and d not in filled_days]

    suggestions: dict = {}
    used_ids: set = set(exclude_ids)  # rejected recipes never come back this round

    # Priority pass: freezer batches nearing expiry get first claim on open
    # days (soonest-expiring -> earliest open day), ahead of normal scoring.
    freezer_candidates = _freezer_candidates(conn, ws)
    if vegetarian_only:
        freezer_candidates = [f for f in freezer_candidates if f["is_vegetarian"]]

    planned_freezer_ids = _week_freezer_ids(conn, ws)
    fc_idx = 0
    for day in open_days:
        while fc_idx < len(freezer_candidates) and (
            (freezer_candidates[fc_idx]["recipe_id"] is not None and (
                freezer_candidates[fc_idx]["recipe_id"] in planned_recipe_ids
                or freezer_candidates[fc_idx]["recipe_id"] in used_ids))
            or freezer_candidates[fc_idx]["freezer_item_id"] in planned_freezer_ids
        ):
            fc_idx += 1
        if fc_idx < len(freezer_candidates):
            f = freezer_candidates[fc_idx]
            suggestions[day] = {
                "id": f["recipe_id"], "name": f["name"],
                "from_freezer": True,
                "freezer_item_id": f["freezer_item_id"],
                "portions_remaining": f["portions_remaining"],
            }
            if f["recipe_id"] is not None:
                used_ids.add(f["recipe_id"])
            planned_freezer_ids.add(f["freezer_item_id"])
            fc_idx += 1

    scored = _score_recipes(conn, ws)
    if vegetarian_only:
        scored = [r for r in scored if r["is_vegetarian"]]
    available = [r for r in scored if r["id"] not in planned_recipe_ids and r["id"] not in used_ids]

    idx = 0
    for day in open_days:
        if day in suggestions:
            continue
        while idx < len(available) and available[idx]["id"] in used_ids:
            idx += 1
        if idx < len(available):
            suggestions[day] = {**available[idx], "from_freezer": False}
            used_ids.add(available[idx]["id"])
            idx += 1
        else:
            suggestions[day] = None
    return suggestions


@router.post("/suggest/{week_start}/{day}")
def suggest_day(
    week_start: str,
    day: str,
    vegetarian_only: bool = False,
    body: Optional[SuggestIn] = None,
    conn: Connection = Depends(get_db),
):
    """Re-roll a single day's dinner — the best-scoring recipe not already on
    this week's menu and not in the caller's reject list. Normal scoring only
    (freezer batches only surface via the full 'Suggesties' run)."""
    ws = _week_start(week_start)
    if day not in DAYS:
        raise HTTPException(404, "Unknown day")
    exclude_ids = set(body.exclude_recipe_ids) if body else set()
    _, _, planned_recipe_ids = _week_dinner_state(conn, ws)

    scored = _score_recipes(conn, ws)
    if vegetarian_only:
        scored = [r for r in scored if r["is_vegetarian"]]
    for r in scored:
        if r["id"] in planned_recipe_ids or r["id"] in exclude_ids:
            continue
        return {**r, "from_freezer": False}
    return None


def check_slot_recipe(conn: Connection, slot: str, recipe_id: Optional[int]) -> Optional[str]:
    """Error message if this recipe can't fill this slot, else None."""
    if recipe_id is None:
        return None
    recipe = conn.execute(
        "SELECT is_side_dish, is_baking, is_advent FROM recipes WHERE id = ?", (recipe_id,)
    ).fetchone()
    if not recipe:
        return "Recept niet gevonden"
    if slot == "diner" and (recipe["is_side_dish"] or recipe["is_baking"] or recipe["is_advent"]):
        return "This recipe is a side dish, baking or Advent recipe and cannot be used as a main dish"
    return None


def upsert_slot(conn: Connection, iso: str, slot: str, body: PlanSlotIn) -> None:
    """Write the shared dish of a slot. A freezer item without recipe_id
    takes the item's recipe (or none: a freezer dish without a recipe).
    A person with a deviation (plan_slot_persons) keeps 0 shared portions."""
    recipe_id = body.recipe_id
    if recipe_id is None and body.freezer_item_id:
        fi = conn.execute("SELECT recipe_id FROM freezer_items WHERE id = ?", (body.freezer_item_id,)).fetchone()
        recipe_id = fi["recipe_id"] if fi else None
    pm, pr = body.portions_michael, body.portions_rachel
    for r in conn.execute("SELECT person FROM plan_slot_persons WHERE date = ? AND slot = ?", (iso, slot)):
        if r["person"] == "michael":
            pm = 0
        else:
            pr = 0
    conn.execute(
        """INSERT INTO plan_slots (date, slot, recipe_id, portions_michael, portions_rachel, locked, freezer_item_id)
           VALUES (?,?,?,?,?,?,?)
           ON CONFLICT(date, slot) DO UPDATE SET recipe_id=excluded.recipe_id,
             portions_michael=excluded.portions_michael, portions_rachel=excluded.portions_rachel,
             locked=excluded.locked, freezer_item_id=excluded.freezer_item_id""",
        (iso, slot, recipe_id, pm, pr, int(body.locked), body.freezer_item_id),
    )


def check_slot_freezer(conn: Connection, freezer_item_id: Optional[int]) -> Optional[str]:
    if freezer_item_id is None:
        return None
    if not conn.execute("SELECT 1 FROM freezer_items WHERE id = ?", (freezer_item_id,)).fetchone():
        return "Vriezeritem niet gevonden"
    return None


@router.put("/{week_start}/{day}/{slot}")
def set_slot(week_start: str, day: str, slot: str, body: PlanSlotIn, conn: Connection = Depends(get_db)):
    ws = _week_start(week_start)
    _check_day_slot(day, slot)
    error = check_slot_recipe(conn, slot, body.recipe_id) or check_slot_freezer(conn, body.freezer_item_id)
    if error:
        raise HTTPException(400, error)
    iso = _day_date(ws, day).isoformat()
    upsert_slot(conn, iso, slot, body)
    conn.commit()
    _sync_freezer_plan(conn)
    row = conn.execute("SELECT recipe_id, portions_michael, portions_rachel FROM plan_slots WHERE date=? AND slot=?",
                       (iso, slot)).fetchone()
    return {"week_start": ws, "day": day, "date": iso, "slot": slot,
            **body.model_dump(), "recipe_id": row["recipe_id"],
            "portions_michael": row["portions_michael"], "portions_rachel": row["portions_rachel"]}


@router.put("/{week_start}/{day}/{slot}/persoon/{person}")
def set_slot_person(week_start: str, day: str, slot: str, person: str, payload: dict = Body(...),
                    conn: Connection = Depends(get_db)):
    """What one person eats in a slot: {"soort": "gedeeld"|"niets"|"recept"|
    "vriezer"|"elders", "recept_id", "vriezer_id", "porties", "label", "kcal",
    "eiwit", "notitie"}. gedeeld = back to the shared dish (with porties).
    Returns the slot as in GET /plan/{week}."""
    from app import meals
    ws = _week_start(week_start)
    _check_day_slot(day, slot)
    if person not in meals.PERSONS:
        raise HTTPException(404, "Onbekende persoon")
    errors: list = []
    choice = meals.validate_person_choice(conn, payload, meals.PERSON_NAMES[person], errors)
    if errors:
        raise HTTPException(400, "; ".join(errors))
    if choice["soort"] == "recept":
        err = check_slot_recipe(conn, slot, choice["recept_id"])
        if err:
            raise HTTPException(400, err)
    iso = _day_date(ws, day).isoformat()
    meals.apply_person_choice(conn, iso, slot, person, choice)
    conn.commit()
    _sync_freezer_plan(conn)
    return {"week_start": ws, "day": day, "date": iso, "slot": slot,
            "vak": get_week_data(conn, ws)[day][slot]}


@router.delete("/{week_start}/{day}/{slot}", status_code=204)
def clear_slot(week_start: str, day: str, slot: str, conn: Connection = Depends(get_db)):
    ws = _week_start(week_start)
    _check_day_slot(day, slot)
    iso = _day_date(ws, day).isoformat()
    conn.execute("DELETE FROM plan_slots WHERE date = ? AND slot = ?", (iso, slot))
    conn.execute("DELETE FROM plan_slot_sides WHERE date = ? AND slot = ?", (iso, slot))
    conn.execute("DELETE FROM plan_slot_persons WHERE date = ? AND slot = ?", (iso, slot))
    conn.commit()
    _sync_freezer_plan(conn)


def _sync_freezer_plan(conn: Connection) -> None:
    """Keep the automatic "uithalen" reminders in step right away (the
    minute loop would also catch it)."""
    from app.routers.freezer_plan import sync_with_planner
    sync_with_planner(conn)


@router.post("/{week_start}/{day}/{slot}/sides", status_code=201)
def add_side_dish(week_start: str, day: str, slot: str, body: SideDishIn, conn: Connection = Depends(get_db)):
    ws = _week_start(week_start)
    _check_day_slot(day, slot)
    iso = _day_date(ws, day).isoformat()
    conn.execute(
        "INSERT OR IGNORE INTO plan_slot_sides (date, slot, recipe_id) VALUES (?,?,?)",
        (iso, slot, body.recipe_id)
    )
    conn.commit()
    recipe = conn.execute("SELECT name FROM recipes WHERE id = ?", (body.recipe_id,)).fetchone()
    return {"week_start": ws, "day": day, "slot": slot, "recipe_id": body.recipe_id, "recipe_name": recipe["name"] if recipe else None}


@router.delete("/{week_start}/{day}/{slot}/sides/{recipe_id}", status_code=204)
def remove_side_dish(week_start: str, day: str, slot: str, recipe_id: int, conn: Connection = Depends(get_db)):
    ws = _week_start(week_start)
    _check_day_slot(day, slot)
    iso = _day_date(ws, day).isoformat()
    conn.execute(
        "DELETE FROM plan_slot_sides WHERE date = ? AND slot = ? AND recipe_id = ?",
        (iso, slot, recipe_id)
    )
    conn.commit()


@router.post("/grocery")
def grocery_list(body: GroceryRequest, conn: Connection = Depends(get_db)):
    """Shopping list for the rest of the week (today onwards), all slots.

    Each recipe is bought in whole batches: the portions planned for it this
    week (Michael + Rachel, summed over all its slots) divided by what one
    batch yields, rounded up. So four meal-prep lunches from one 4-portion
    recipe count once. Recipes without a known yield count once per slot.
    Side dishes count once per slot."""
    ws = _week_start(body.week_start)
    today = _today().isoformat()
    end = (date.fromisoformat(ws) + timedelta(days=6)).isoformat()
    start = max(ws, today)

    # Shared dishes and each person's own recipe (not freezer meals or eating
    # elsewhere), one row per slot and recipe.
    from app import meals
    yields = {r["id"]: r["portions"] for r in conn.execute("SELECT id, portions FROM recipes")}
    per_slot: dict[tuple, dict] = {}
    for m in meals.slot_meals(conn, start, end):
        if m["kind"] != "recept" or not m["recipe_id"]:
            continue
        row = per_slot.setdefault((m["date"], m["slot"], m["recipe_id"]), {
            "recipe_id": m["recipe_id"], "portions_michael": 0, "portions_rachel": 0,
            "portions": yields.get(m["recipe_id"])})
        row[f"portions_{m['person']}"] += m["portions"]
    plan_rows = list(per_slot.values())
    side_rows = conn.execute(
        "SELECT recipe_id FROM plan_slot_sides WHERE date BETWEEN ? AND ?", (start, end)
    ).fetchall()

    per_recipe: dict[int, dict] = {}
    for row in plan_rows:
        p = per_recipe.setdefault(row["recipe_id"], {"portions": 0.0, "slots": 0, "yield": row["portions"]})
        p["portions"] += (row["portions_michael"] or 0) + (row["portions_rachel"] or 0)
        p["slots"] += 1
    counts: dict[int, int] = {}
    for rid, p in per_recipe.items():
        if p["yield"]:
            counts[rid] = max(1, ceil(p["portions"] / p["yield"] - 1e-9)) if p["portions"] > 0 else 0
        else:
            counts[rid] = p["slots"]
    for row in side_rows:
        counts[row["recipe_id"]] = counts.get(row["recipe_id"], 0) + 1

    grocery: dict[str, list] = {}  # recipe_name -> ingredients
    meals: list[tuple[str, list[dict]]] = []  # one entry per batch to cook
    for rid, n in counts.items():
        recipe = conn.execute("SELECT name FROM recipes WHERE id = ?", (rid,)).fetchone()
        if not recipe or n <= 0:
            continue
        ingredients = [dict(i) for i in conn.execute(
            "SELECT name, amount, unit FROM ingredients WHERE recipe_id = ? ORDER BY sort_order",
            (rid,)
        ).fetchall()]
        grocery[recipe["name"]] = ingredients
        meals.extend([(recipe["name"], ingredients)] * n)

    return {"week_start": ws, "by_recipe": grocery, "items": combine_groceries(meals)}
