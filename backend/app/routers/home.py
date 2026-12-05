"""Home page data in one call: points summary, Saturday weigh-in reminder,
today's menu with kcal per person, a fitness summary and the number of open
shopping lines. Read-only apart from what the points overview already does
(unlocking reached milestones). Same trust model as the rest of the app: no
auth here, the whole site sits behind Cloudflare Access.
"""
from datetime import date
from sqlite3 import Connection
from typing import Optional

from fastapi import APIRouter, Depends

from app import shopping as S
from app.database import get_db
from app.routers import cook_plan, fitness, freezer_plan, planner, points, shopping, weight

router = APIRouter(prefix="/home", tags=["home"])

PEOPLE = ("michael", "rachel")
NAMES = {"michael": "Michael", "rachel": "Rachel"}
SATURDAY = 5


def _today() -> date:
    # Same source as the planner, so tests can freeze "today" in one place.
    return planner._today()


def points_block(conn: Connection) -> dict:
    ov = points.build_overview(conn)
    w = ov["week"]
    need = w["weekbonus_nodig_per_persoon"]
    sport = w["sport_invoeren"]
    still = {p: max(0, need - sport[p]) for p in PEOPLE}
    bonus_pts = ov["instellingen"]["regels"]["weekbonus_points"]
    if w["weekbonus_behaald"]:
        text = f"Weekbonus binnen (+{bonus_pts})"
    else:
        text = "Weekbonus: " + ", ".join(f"{NAMES[p]} nog {still[p]}×" for p in PEOPLE if still[p] > 0)
    nxt = ov["volgende_mijlpaal"]
    return {
        "teamtotaal": ov["teamtotaal"],
        "volgende_mijlpaal": None if not nxt else {
            "punten": nxt["punten"], "beloning": nxt["beloning"], "nog_nodig": nxt["nog_nodig"],
            "voortgang_procent": nxt["voortgang_procent"],
        },
        "sport_deze_week": sport,
        "weekbonus": {"behaald": w["weekbonus_behaald"], "nodig_per_persoon": need, "nog": still,
                      "punten": bonus_pts, "tekst": text},
        "activiteiten": [a for a in ov["instellingen"]["activiteiten"] if a["actief"]],
    }


def weigh_reminder(people: list[dict], today: date) -> Optional[dict]:
    """Only on Saturday, and only for whoever has no weigh-in this week (Sun..Sat)."""
    if today.weekday() != SATURDAY:
        return None
    missing = [{"persoon": p["person"], "naam": p["name"]} for p in people if not p["weighed_this_week"]]
    return {"personen": missing} if missing else None


def fitness_block(people: list[dict], conn: Optional[Connection] = None) -> dict:
    out = []
    for p in people:
        s = p["stats"]
        change = s["total_change_kg"]
        out.append({
            "persoon": p["person"], "naam": p["name"],
            "huidig_kg": s["current_weight_kg"], "laatste_weging": s["current_date"],
            "start_kg": s["start_weight_kg"],
            # Positive = kilos lost since the first weigh-in.
            "kwijt_kg": None if change is None else round(-change, 1),
        })
        if conn is not None:
            w = fitness.person_summary(conn, p["person"])
            out[-1]["workout"] = {
                "schema": w["schema"]["naam"] if w["schema"] else None,
                "volgende": None if not w["volgende"] else {"code": w["volgende"]["code"], "naam": w["volgende"]["naam"]},
                "lopend": None if not w["lopend"] else {"id": w["lopend"]["id"], "code": w["lopend"]["code"]},
            }
    return {"personen": out}


def today_menu(conn: Connection, today: date) -> dict:
    """Today's slots. Per slot the shared dish keeps the old keys; kcal_* are
    what that person eats in the slot (shared dish or their own: recipe,
    freezer or an elders estimate). "gerechten"/"personen" as in the planner;
    "totalen" per person: known, estimated and unknown (meals.day_totals)."""
    from app import meals
    ws = planner.week_start_of(today)
    day = planner.get_week_data(conn, ws)[planner.day_key(today)]
    iso = today.isoformat()
    day_meals = meals.slot_meals(conn, iso, iso)
    slots = []
    totals = {"kcal_michael": 0, "kcal_rachel": 0, "onvolledig": False}
    for slot in planner.SLOTS:
        e = day[slot]
        if not e or not (e.get("recipe_id") or e.get("gerechten")):
            continue  # empty slots (also a slot with only side dishes) are left out
        pm, pr = e["portions_michael"], e["portions_rachel"]
        item = {
            "vak": slot, "recept_id": e["recipe_id"], "recept": e.get("naam") or e["recipe_name"],
            "porties_michael": pm, "porties_rachel": pr,
            "bijgerechten": [s["recipe_name"] for s in e["sides"]],
            "uit_vriezer": bool(e.get("freezer_item_id")),
            "gerechten": e.get("gerechten", []), "personen": e.get("personen"),
        }
        for who in PEOPLE:
            mine = [m for m in day_meals if m["slot"] == slot and m["person"] == who]
            if any(m["kcal"] is None for m in mine):
                item[f"kcal_{who}"] = None
                totals["onvolledig"] = True
            else:
                v = round(sum(m["kcal"] for m in mine))
                item[f"kcal_{who}"] = v
                totals[f"kcal_{who}"] += v
        slots.append(item)
    out = {"datum": iso, "vakken": slots, "totaal": totals if slots else None}
    t = meals.day_totals(day_meals)
    t["tekst"] = meals.totals_text(t) if day_meals else ""
    out["totalen"] = t
    return out


def shopping_block(conn: Connection, today: date) -> dict:
    """Open (not ticked) lines on the main list of the week /boodschappen opens
    by default. Never creates a stored list: if none exists yet, the lines are
    computed from the planner and any catalog rows that creates are rolled back."""
    start, end = S.default_week(today)
    row = conn.execute("SELECT id FROM shopping_lists WHERE start_date = ? AND end_date = ?", (start, end)).fetchone()
    if row:
        lines = shopping.list_payload(conn, row["id"])["regels"]
        open_count = sum(1 for l in lines if not l["afgevinkt"] and shopping._to_buy(l))
    else:
        lines = S.compute_lines(conn, start, end)
        catalog = shopping._catalog_rows(conn)
        open_count = sum(1 for l in lines if l.get("quantity") != 0
                         and not (catalog.get(l["catalog_id"]) or {}).get("usually_home"))
        conn.rollback()
    return {"open": open_count, "van": start, "tot": end}


@router.get("")
def home(conn: Connection = Depends(get_db)):
    today = _today()
    people = [weight._person_overview(conn, p, today) for p in PEOPLE]
    return {
        "vandaag": today.isoformat(),
        "punten": points_block(conn),
        "weeg_herinnering": weigh_reminder(people, today),
        "menu": today_menu(conn, today),
        "fitness": fitness_block(people, conn),
        "boodschappen": shopping_block(conn, today),
        "vriezer": freezer_plan.home_block(conn),
        "kookplan": cook_plan.home_block(conn, today),
    }
