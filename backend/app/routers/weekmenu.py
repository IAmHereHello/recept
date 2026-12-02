"""One-shot JSON import and a read-out overview, built for the weekly
weekmenu skill (Claude in Chrome pastes JSON on the Importeren pages and reads
the Overzicht page / the /export JSON).

Every import is validated completely first. If anything is wrong, nothing is
written and the response lists every problem, so a retry starts clean.
"""
import re
from datetime import date, datetime, timedelta
from sqlite3 import Connection
from typing import Any, Optional

from fastapi import APIRouter, Body, Depends, HTTPException

from app.database import get_db
from app.models import IngredientIn, PlanSlotIn, RecipeIn, StepIn
from app.routers import beoordelen, planner
from app.routers.preferences import list_preferences
from app.routers.recipes import insert_recipe, normalize_tag, recipe_tags, save_tags

router = APIRouter(tags=["weekmenu"])

DAY_NAMES_NL = ["zondag", "maandag", "dinsdag", "woensdag", "donderdag", "vrijdag", "zaterdag"]
USERS = ["michael", "rachel"]

RECIPE_KEYS = {
    "titel", "beschrijving", "porties", "kcal_per_portie", "eiwit_per_portie", "tijd_min",
    "actieve_tijd_min", "tags", "bron_url", "vegetarisch", "veganistisch", "invriesbaar",
    "bijgerecht", "bakken", "advent", "ingredienten", "ingrediënten", "stappen", "aanvullen_als_bestaat",
}


STEP_TAG_RE = re.compile(r"@\[([^\]|\n]+)(?:\|[^\]\n]*)?\]")


def _norm_title(t: str) -> str:
    return " ".join((t or "").strip().lower().split())


def _result() -> dict:
    return {"ok": True, "samenvatting": "", "aangemaakt": [], "bestaand": [], "bijgewerkt": [],
            "overgeslagen": [], "waarschuwingen": [], "fouten": [], "items": []}


def _num(value, label: str, errors: list, integer=False, maximum=None) -> Optional[float]:
    if value is None or value == "":
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        try:
            value = float(str(value).replace(",", "."))
        except ValueError:
            errors.append(f"{label}: '{value}' is geen getal")
            return None
    if value < 0 or (maximum is not None and value > maximum):
        errors.append(f"{label}: {value} valt buiten het toegestane bereik")
        return None
    if integer:
        return int(round(value))
    return float(value)


def _amount_str(v) -> Optional[str]:
    if v is None or v == "":
        return None
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return str(v).strip()


def _existing_by_title(conn: Connection) -> dict[str, int]:
    return {_norm_title(r["name"]): r["id"] for r in conn.execute("SELECT id, name FROM recipes ORDER BY id")}


# ---------------------------------------------------------------- recipes

def _parse_recipe(raw: Any, label: str, errors: list, warnings: list) -> Optional[tuple[RecipeIn, bool]]:
    if not isinstance(raw, dict):
        errors.append(f"{label}: moet een object {{...}} zijn")
        return None
    unknown = sorted(set(raw) - RECIPE_KEYS)
    if unknown:
        warnings.append(f"{label}: onbekende velden genegeerd: {', '.join(unknown)}")
    title = (raw.get("titel") or "").strip() if isinstance(raw.get("titel"), str) else ""
    if not title:
        errors.append(f"{label}: 'titel' ontbreekt")
        return None
    label = f"{label} ({title})"
    n_err = len(errors)

    ingredients = []
    raw_ings = raw.get("ingredienten", raw.get("ingrediënten", []))
    if not isinstance(raw_ings, list):
        errors.append(f"{label}: 'ingredienten' moet een lijst zijn")
        raw_ings = []
    for i, ing in enumerate(raw_ings):
        if isinstance(ing, str):
            ing = {"naam": ing}
        if not isinstance(ing, dict) or not str(ing.get("naam") or "").strip():
            errors.append(f"{label}: ingrediënt {i + 1} heeft geen 'naam'")
            continue
        ingredients.append(IngredientIn(
            name=str(ing["naam"]).strip(), amount=_amount_str(ing.get("hoeveelheid")),
            unit=_amount_str(ing.get("eenheid")), sort_order=i,
        ))

    steps = []
    raw_steps = raw.get("stappen", [])
    if not isinstance(raw_steps, list):
        errors.append(f"{label}: 'stappen' moet een lijst zijn")
        raw_steps = []
    for i, st in enumerate(raw_steps):
        if isinstance(st, str):
            st = {"tekst": st}
        if not isinstance(st, dict) or not str(st.get("tekst") or "").strip():
            errors.append(f"{label}: stap {i + 1} heeft geen 'tekst'")
            continue
        wait = _num(st.get("wachttijd_min"), f"{label}: stap {i + 1} wachttijd_min", errors, integer=True, maximum=24 * 60)
        steps.append(StepIn(sort_order=i + 1, description=str(st["tekst"]).strip(), wait_time_minutes=wait))

    # Ingredient tags in step text ("@[rode ui]" or "@[suiker|100 g]") should
    # name an ingredient of this recipe, else the cooking screen shows no amount.
    known = {" ".join(i.name.lower().split()) for i in ingredients}
    missing = []
    for st in steps:
        for m in STEP_TAG_RE.finditer(st.description):
            name = " ".join(m.group(1).split())
            if name.lower() not in known and name not in missing:
                missing.append(name)
    if missing:
        warnings.append(f"{label}: tag in stappen staat niet bij de ingrediënten: {', '.join(missing)}")

    tags = raw.get("tags", [])
    if not isinstance(tags, list) or not all(isinstance(t, str) for t in tags):
        errors.append(f"{label}: 'tags' moet een lijst met teksten zijn")
        tags = []
    tags = [normalize_tag(t) for t in tags if normalize_tag(t)]

    portions = _num(raw.get("porties"), f"{label}: porties", errors, integer=True, maximum=100)
    kcal = _num(raw.get("kcal_per_portie"), f"{label}: kcal_per_portie", errors, maximum=10000)
    protein = _num(raw.get("eiwit_per_portie"), f"{label}: eiwit_per_portie", errors, maximum=1000)
    total = _num(raw.get("tijd_min"), f"{label}: tijd_min", errors, integer=True, maximum=7 * 24 * 60)
    active = _num(raw.get("actieve_tijd_min"), f"{label}: actieve_tijd_min", errors, integer=True, maximum=7 * 24 * 60)
    url = raw.get("bron_url")
    if url is not None and not isinstance(url, str):
        errors.append(f"{label}: 'bron_url' moet tekst zijn")
        url = None
    if len(errors) > n_err:
        return None

    def flag(key, default=False):
        v = raw.get(key)
        return bool(v) if v is not None else default

    recipe = RecipeIn(
        name=title, description=raw.get("beschrijving") or None,
        cook_time=total, prep_time=active, portions=portions,
        kcal_per_portion=kcal, protein_per_portion=protein,
        source_url=(url or "").strip() or None, tags=tags,
        is_vegetarian=flag("vegetarisch") or flag("veganistisch"), is_vegan=flag("veganistisch"),
        is_side_dish=flag("bijgerecht"), is_baking=flag("bakken"), is_advent=flag("advent"),
        is_freezable=flag("invriesbaar", True),
        ingredients=ingredients, steps=steps,
    )
    return recipe, bool(raw.get("aanvullen_als_bestaat"))


def _fill_existing(conn: Connection, recipe_id: int, r: RecipeIn) -> list[str]:
    """Fill only EMPTY fields of an existing recipe and add missing tags."""
    row = conn.execute("SELECT * FROM recipes WHERE id = ?", (recipe_id,)).fetchone()
    filled = []
    for col, value, label in [
        ("kcal_per_portion", r.kcal_per_portion, "kcal"),
        ("protein_per_portion", r.protein_per_portion, "eiwit"),
        ("portions", r.portions, "porties"),
        ("cook_time", r.cook_time, "tijd"),
        ("prep_time", r.prep_time, "actieve tijd"),
        ("source_url", r.source_url, "bron-URL"),
    ]:
        if value is not None and row[col] is None:
            conn.execute(f"UPDATE recipes SET {col} = ? WHERE id = ?", (value, recipe_id))
            filled.append(label)
    current = recipe_tags(conn, recipe_id)
    new_tags = [t for t in (r.tags or []) if t not in current]
    if new_tags:
        save_tags(conn, recipe_id, current + new_tags)
        filled.append("tags " + ", ".join(new_tags))
    return filled


def _import_recipes(conn: Connection, raw_list: list, res: dict, default_fill=False) -> dict[str, int]:
    """Validate + write recipes. Returns normalized title -> id for all of them.
    Caller commits. Raises nothing; on validation errors writes nothing."""
    parsed = []
    for i, raw in enumerate(raw_list):
        p = _parse_recipe(raw, f"Recept {i + 1}", res["fouten"], res["waarschuwingen"])
        if p:
            parsed.append(p)
    if res["fouten"]:
        return {}
    existing = _existing_by_title(conn)
    ids: dict[str, int] = {}
    for recipe, fill in parsed:
        key = _norm_title(recipe.name)
        if key in ids:
            res["waarschuwingen"].append(f"'{recipe.name}' staat twee keer in de invoer; één keer aangemaakt")
            continue
        if key in existing:
            rid = existing[key]
            ids[key] = rid
            msg = f"'{recipe.name}' bestond al (recept {rid}), bestaande versie gebruikt"
            if fill or default_fill:
                filled = _fill_existing(conn, rid, recipe)
                if filled:
                    res["bijgewerkt"].append(f"'{recipe.name}' (recept {rid}): lege velden aangevuld: {', '.join(filled)}")
            res["bestaand"].append(msg)
            res["items"].append({"titel": recipe.name, "id": rid, "status": "bestaand", "url": f"/recipes/{rid}"})
        else:
            rid = insert_recipe(conn, recipe)
            ids[key] = rid
            res["aangemaakt"].append(f"'{recipe.name}' (recept {rid})")
            res["items"].append({"titel": recipe.name, "id": rid, "status": "aangemaakt", "url": f"/recipes/{rid}"})
    return ids


def _recipe_list(payload: Any) -> Optional[list]:
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict) and isinstance(payload.get("recepten"), list):
        return payload["recepten"]
    if isinstance(payload, dict) and "titel" in payload:
        return [payload]
    return None


# ---------------------------------------------------------------- week plan

def _resolve_date(raw_day: dict, ws: Optional[str], label: str, errors: list) -> Optional[str]:
    if raw_day.get("datum"):
        try:
            return date.fromisoformat(str(raw_day["datum"])).isoformat()
        except ValueError:
            errors.append(f"{label}: datum '{raw_day['datum']}' is geen geldige datum (JJJJ-MM-DD)")
            return None
    name = str(raw_day.get("dag") or "").strip().lower()
    if name in DAY_NAMES_NL and ws:
        return (date.fromisoformat(ws) + timedelta(days=DAY_NAMES_NL.index(name))).isoformat()
    errors.append(f"{label}: geef 'datum' (JJJJ-MM-DD) of 'dag' (zondag t/m zaterdag)")
    return None


def _import_week(conn: Connection, payload: Any, res: dict) -> None:
    errors, warnings = res["fouten"], res["waarschuwingen"]
    if not isinstance(payload, dict) or not isinstance(payload.get("dagen"), list):
        errors.append("Verwacht een object met een lijst 'dagen'")
        return
    ws = None
    if payload.get("week_start"):
        try:
            ws = planner._week_start(str(payload["week_start"]))
        except HTTPException as e:
            errors.append(e.detail)
            return
        if ws != str(payload["week_start"]):
            warnings.append(f"week_start {payload['week_start']} is geen zondag; week van zondag {ws} gebruikt")

    # Dates first, so the week is known.
    days = []
    for i, raw_day in enumerate(payload["dagen"]):
        label = f"Dag {i + 1}"
        if not isinstance(raw_day, dict):
            errors.append(f"{label}: moet een object zijn")
            continue
        iso = _resolve_date(raw_day, ws, label, errors)
        if iso:
            days.append((label, iso, raw_day))
    if errors:
        return
    if not days:
        errors.append("'dagen' is leeg")
        return
    if ws is None:
        ws = planner._week_start(days[0][1])
    week_end = (date.fromisoformat(ws) + timedelta(days=6)).isoformat()
    for label, iso, _ in days:
        if not ws <= iso <= week_end:
            errors.append(f"{label}: {iso} valt buiten de week {ws} t/m {week_end}")

    # Recipes to create in the same go.
    savepoint_ids: dict[str, int] = {}
    new_recipes = payload.get("recepten") or []
    if new_recipes and not isinstance(new_recipes, list):
        errors.append("'recepten' moet een lijst zijn")
        new_recipes = []
    # Validate recipes without writing: parse only.
    for i, raw in enumerate(new_recipes):
        _parse_recipe(raw, f"Recept {i + 1}", errors, warnings)
    pending_titles = {
        _norm_title(r.get("titel")): None for r in new_recipes if isinstance(r, dict) and isinstance(r.get("titel"), str)
    }
    existing = _existing_by_title(conn)
    existing_ids = {rid for rid in existing.values()}

    def resolve(ref: dict, label: str):
        if ref.get("recept_id") is not None:
            try:
                rid = int(ref["recept_id"])
            except (TypeError, ValueError):
                errors.append(f"{label}: recept_id '{ref['recept_id']}' is geen getal")
                return None
            if rid not in existing_ids:
                errors.append(f"{label}: recept_id {rid} bestaat niet")
                return None
            return ("id", rid)
        title = ref.get("recept")
        if not isinstance(title, str) or not title.strip():
            errors.append(f"{label}: geef 'recept' (titel) of 'recept_id'")
            return None
        key = _norm_title(title)
        if key in existing:
            return ("id", existing[key])
        if key in pending_titles:
            return ("new", key)
        errors.append(f"{label}: recept '{title}' bestaat niet (importeer het eerst, of zet het in 'recepten')")
        return None

    plan = []  # (label, iso, slot, recipe_ref, michael, rachel, sides_refs)
    for label, iso, raw_day in days:
        unknown = sorted(set(raw_day) - {"datum", "dag", *planner.SLOTS})
        if unknown:
            warnings.append(f"{label} ({iso}): onbekende velden genegeerd: {', '.join(unknown)}")
        for slot in planner.SLOTS:
            ref = raw_day.get(slot)
            if ref is None:
                continue
            slabel = f"{label} ({iso}) {slot}"
            if isinstance(ref, str):
                ref = {"recept": ref}
            if not isinstance(ref, dict):
                errors.append(f"{slabel}: moet een object zijn")
                continue
            recipe_ref = resolve(ref, slabel)
            pm = _num(ref.get("michael", 1), f"{slabel}: michael", errors, maximum=20)
            pr = _num(ref.get("rachel", 1), f"{slabel}: rachel", errors, maximum=20)
            sides = []
            raw_sides = ref.get("bijgerechten") or []
            if not isinstance(raw_sides, list):
                errors.append(f"{slabel}: 'bijgerechten' moet een lijst zijn")
                raw_sides = []
            for j, side in enumerate(raw_sides):
                side_ref = resolve(side if isinstance(side, dict) else {"recept": side}, f"{slabel} bijgerecht {j + 1}")
                if side_ref:
                    sides.append(side_ref)
            if recipe_ref and recipe_ref[0] == "id":
                err = planner.check_slot_recipe(conn, slot, recipe_ref[1])
                if err:
                    errors.append(f"{slabel}: dit recept is een bijgerecht of bakrecept en kan geen diner zijn")
            plan.append((slabel, iso, slot, recipe_ref, pm if pm is not None else 1, pr if pr is not None else 1, sides))
    if errors:
        return

    # ---- all valid: write.
    if new_recipes:
        savepoint_ids = _import_recipes(conn, new_recipes, res)
        if res["fouten"]:
            return

    def rid_of(ref):
        return ref[1] if ref[0] == "id" else savepoint_ids[ref[1]]

    locked = {(r["date"], r["slot"]) for r in conn.execute(
        "SELECT date, slot FROM plan_slots WHERE locked = 1 AND date BETWEEN ? AND ?", (ws, week_end)
    )}
    if payload.get("leegmaken"):
        cur = conn.execute(
            "DELETE FROM plan_slots WHERE locked = 0 AND date BETWEEN ? AND ?", (ws, week_end))
        conn.execute(
            """DELETE FROM plan_slot_sides WHERE date BETWEEN ? AND ?
               AND (date, slot) NOT IN (SELECT date, slot FROM plan_slots WHERE locked = 1)""",
            (ws, week_end))
        res["bijgewerkt"].append(f"Week {ws} t/m {week_end} eerst leeggemaakt ({cur.rowcount} vakken, vastgezette vakken behouden)")

    names = {r["id"]: r["name"] for r in conn.execute("SELECT id, name FROM recipes")}
    for slabel, iso, slot, ref, pm, pr, sides in plan:
        if (iso, slot) in locked:
            res["overgeslagen"].append(f"{slabel}: vastgezet in de planner, niet aangepast")
            continue
        rid = rid_of(ref)
        if slot == "diner" and planner.check_slot_recipe(conn, slot, rid):
            res["fouten"].append(f"{slabel}: '{names.get(rid)}' is een bijgerecht of bakrecept en kan geen diner zijn")
            return
        before = conn.execute("SELECT recipe_id FROM plan_slots WHERE date=? AND slot=?", (iso, slot)).fetchone()
        planner.upsert_slot(conn, iso, slot, PlanSlotIn(recipe_id=rid, portions_michael=pm, portions_rachel=pr))
        conn.execute("DELETE FROM plan_slot_sides WHERE date=? AND slot=?", (iso, slot))
        for sref in sides:
            conn.execute("INSERT OR IGNORE INTO plan_slot_sides (date, slot, recipe_id) VALUES (?,?,?)",
                         (iso, slot, rid_of(sref)))
        text = f"{slabel}: {names.get(rid)} (Michael {_fmt(pm)}, Rachel {_fmt(pr)})"
        if before and before["recipe_id"] and before["recipe_id"] != rid:
            text += f", verving {names.get(before['recipe_id'])}"
        res["aangemaakt"].append(text)
        res["items"].append({"datum": iso, "vak": slot, "recept_id": rid, "recept": names.get(rid),
                             "michael": pm, "rachel": pr})
    res["week_start"] = ws


def _fmt(x: float) -> str:
    return (f"{x:g}").replace(".", ",")


# ---------------------------------------------------------------- ratings

def _import_ratings(conn: Connection, payload: Any, res: dict) -> None:
    from app.routers.sessions import _parse_aware

    errors = res["fouten"]
    items = payload.get("beoordelingen") if isinstance(payload, dict) else payload
    if not isinstance(items, list) or not items:
        errors.append("Verwacht een object met een lijst 'beoordelingen'")
        return
    existing = _existing_by_title(conn)
    todo = []
    for i, it in enumerate(items):
        label = f"Beoordeling {i + 1}"
        if not isinstance(it, dict):
            errors.append(f"{label}: moet een object zijn")
            continue
        rid = None
        if it.get("recept_id") is not None:
            row = conn.execute("SELECT id FROM recipes WHERE id = ?", (it["recept_id"],)).fetchone()
            rid = row["id"] if row else None
            if rid is None:
                errors.append(f"{label}: recept_id {it['recept_id']} bestaat niet")
        else:
            rid = existing.get(_norm_title(str(it.get("recept") or "")))
            if rid is None:
                errors.append(f"{label}: recept '{it.get('recept')}' bestaat niet")
        try:
            day = date.fromisoformat(str(it.get("datum"))).isoformat()
        except ValueError:
            errors.append(f"{label}: 'datum' ontbreekt of is ongeldig (JJJJ-MM-DD)")
            day = None
        stars = {}
        for user in USERS:
            v = it.get(user)
            if v is None:
                continue
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not 1 <= v <= 5 or (v * 2) % 1 != 0:
                errors.append(f"{label}: {user} moet 1 t/m 5 zijn, in stappen van 0,5 (kreeg {v!r})")
                continue
            stars[user] = float(v)
        if not stars and not any(it.get(u) is not None for u in USERS):
            errors.append(f"{label}: geef sterren voor 'michael' en/of 'rachel'")
        if rid and day:
            todo.append((label, rid, day, stars))
    if errors:
        return
    for label, rid, day, stars in todo:
        name = conn.execute("SELECT name FROM recipes WHERE id = ?", (rid,)).fetchone()["name"]
        sess = conn.execute(
            """SELECT id FROM cook_sessions WHERE recipe_id = ? AND substr(cooked_at, 1, 10) = ?
               ORDER BY id DESC LIMIT 1""",
            (rid, day),
        ).fetchone()
        if sess:
            sid = sess["id"]
            conn.execute("UPDATE cook_sessions SET finished_at = COALESCE(finished_at, cooked_at) WHERE id = ?", (sid,))
        else:
            when = _parse_aware(f"{day}T18:00:00").isoformat()
            sid = conn.execute(
                """INSERT INTO cook_sessions
                   (recipe_id, cooked_at, cooked_by, cooking_mode, current_step, finished_at, last_activity_at)
                   VALUES (?,?,NULL,1,0,?,?)""",
                (rid, when, when, when),
            ).lastrowid
        for user, s in stars.items():
            conn.execute(
                """INSERT INTO ratings (cook_session_id, user, stars) VALUES (?,?,?)
                   ON CONFLICT(cook_session_id, user) DO UPDATE SET stars=excluded.stars, rated_at=datetime('now')""",
                (sid, user, s),
            )
            beoordelen.mark_rated(conn, sid, user)  # status "beoordeeld": no later push or pop-up
        text = f"{name} op {day}: " + ", ".join(f"{u.capitalize()} {_fmt(s)}" for u, s in stars.items())
        (res["bijgewerkt"] if sess else res["aangemaakt"]).append(
            text + (" (bestaande kooksessie)" if sess else " (nieuwe kooksessie)"))
        res["items"].append({"recept_id": rid, "recept": name, "datum": day, "sessie_id": sid, **stars})


# ---------------------------------------------------------------- preferences

def _import_preferences(conn: Connection, payload: Any, res: dict) -> None:
    errors = res["fouten"]
    items = payload.get("voorkeuren") if isinstance(payload, dict) else payload
    if not isinstance(items, list) or not items:
        errors.append("Verwacht een object met een lijst 'voorkeuren'")
        return
    todo = []
    for i, it in enumerate(items):
        label = f"Voorkeur {i + 1}"
        if not isinstance(it, dict):
            errors.append(f"{label}: moet een object zijn")
            continue
        kind = str(it.get("soort") or "").strip().lower().replace(" ", "_")
        if kind not in ("niet_eten", "geleerd"):
            errors.append(f"{label}: 'soort' moet 'niet_eten' of 'geleerd' zijn")
        text = str(it.get("tekst") or "").strip()
        if not text:
            errors.append(f"{label}: 'tekst' ontbreekt")
        who = it.get("wie")
        who = str(who).strip().lower() if who else None
        if who not in (None, "michael", "rachel", "beiden"):
            errors.append(f"{label}: 'wie' moet michael, rachel of beiden zijn")
        noted = it.get("datum") or date.today().isoformat()
        try:
            noted = date.fromisoformat(str(noted)).isoformat()
        except ValueError:
            errors.append(f"{label}: datum '{noted}' is ongeldig (JJJJ-MM-DD)")
        todo.append((kind, text, who, noted))
    if errors:
        return
    for kind, text, who, noted in todo:
        dup = conn.execute(
            "SELECT id FROM preferences WHERE kind = ? AND lower(trim(text)) = lower(?)", (kind, text)
        ).fetchone()
        if dup:
            res["bestaand"].append(f"'{text}' stond al in {kind.replace('_', ' ')}")
            continue
        pid = conn.execute(
            "INSERT INTO preferences (kind, text, who, noted_on) VALUES (?,?,?,?)", (kind, text, who, noted)
        ).lastrowid
        res["aangemaakt"].append(f"{kind.replace('_', ' ')}: '{text}'" + (f" ({who})" if who else ""))
        res["items"].append({"id": pid, "soort": kind, "tekst": text, "wie": who, "datum": noted})


# ---------------------------------------------------------------- endpoint

@router.post("/import/json/{soort}")
def import_json(soort: str, payload: Any = Body(...), conn: Connection = Depends(get_db)):
    res = _result()
    try:
        if soort == "recept":
            raw_list = _recipe_list(payload)
            if raw_list is None or not raw_list:
                res["fouten"].append("Verwacht één recept-object met 'titel', een lijst recepten, of {\"recepten\": [...]}")
            else:
                fill = isinstance(payload, dict) and bool(payload.get("aanvullen_als_bestaat")) and "titel" not in payload
                _import_recipes(conn, raw_list, res, default_fill=fill)
        elif soort == "planning":
            _import_week(conn, payload, res)
        elif soort == "beoordelingen":
            _import_ratings(conn, payload, res)
        elif soort == "voorkeuren":
            _import_preferences(conn, payload, res)
        elif soort == "punten":
            from app.routers.points import import_points
            import_points(conn, payload, res)
        elif soort == "catalogus":
            from app.routers.shopping import import_catalog
            import_catalog(conn, payload, res)
        elif soort == "schema":
            from app.routers.fitness import import_schema
            import_schema(conn, payload, res)
        elif soort == "oefenvoorkeuren":
            from app.routers.fitness import import_fit_preferences
            import_fit_preferences(conn, payload, res)
        elif soort == "kookplan":
            from app.routers.cook_plan import import_cook_plan
            import_cook_plan(conn, payload, res)
        elif soort == "vriezerplan":
            from app.routers.freezer_plan import import_freezer_plan
            import_freezer_plan(conn, payload, res)
        else:
            raise HTTPException(404, "Onbekend importtype (recept, planning, beoordelingen, voorkeuren, punten, "
                                     "catalogus, schema, oefenvoorkeuren, vriezerplan, kookplan)")
        if res["fouten"]:
            conn.rollback()
            res["ok"] = False
            res["aangemaakt"], res["bestaand"], res["bijgewerkt"], res["overgeslagen"], res["items"] = [], [], [], [], []
            res.pop("mijlpalen_ontgrendeld", None)
            res["samenvatting"] = f"Niets geïmporteerd: {len(res['fouten'])} fout(en) gevonden."
        else:
            conn.commit()
            if soort == "planning":
                from app.routers.freezer_plan import sync_with_planner
                sync_with_planner(conn)
            parts = [f"{len(res[k])} {w}" for k, w in [
                ("aangemaakt", "aangemaakt"), ("bestaand", "bestond al"), ("bijgewerkt", "bijgewerkt"),
                ("overgeslagen", "overgeslagen")] if res[k]]
            res["samenvatting"] = "Gelukt: " + (", ".join(parts) if parts else "niets te doen") + "."
    except HTTPException:
        conn.rollback()
        raise
    except Exception as e:  # never leave half an import behind
        conn.rollback()
        res["ok"] = False
        res["fouten"].append(f"Onverwachte fout, niets geïmporteerd: {e}")
        res["samenvatting"] = "Niets geïmporteerd."
    return res


# ---------------------------------------------------------------- export

def _rating_summary(conn: Connection, recipe_id: int) -> dict:
    out = {}
    for user in USERS:
        row = conn.execute(
            """SELECT AVG(r.stars) AS a, COUNT(*) AS n FROM ratings r
               JOIN cook_sessions cs ON cs.id = r.cook_session_id
               WHERE cs.recipe_id = ? AND r.user = ?""",
            (recipe_id, user),
        ).fetchone()
        out[user] = round(row["a"], 2) if row["a"] is not None else None
        out[f"aantal_{user}"] = row["n"]
    vals = [out[u] for u in USERS if out[u] is not None]
    out["gemiddeld"] = round(sum(vals) / len(vals), 2) if vals else None
    return out


def _week_export(conn: Connection, ws: str, recipes: dict[int, dict]) -> dict:
    data = planner.get_week_data(conn, ws)
    week_end = (date.fromisoformat(ws) + timedelta(days=6)).isoformat()
    days = []
    for i, day in enumerate(planner.DAYS):
        d = data[day]
        out_day = {"datum": d["date"], "dag": DAY_NAMES_NL[i]}
        totals = {"kcal_michael": 0.0, "kcal_rachel": 0.0, "eiwit_michael": 0.0, "eiwit_rachel": 0.0,
                  "onvolledig": False}
        for slot in planner.SLOTS:
            e = d[slot]
            if not e or not e.get("recipe_id"):
                out_day[slot] = None if not e else {"recept": None, "bijgerechten": [s["recipe_name"] for s in e["sides"]]}
                continue
            r = recipes.get(e["recipe_id"], {})
            pm, pr = e["portions_michael"], e["portions_rachel"]
            kcal, eiwit = r.get("kcal_per_portie"), r.get("eiwit_per_portie")
            item = {
                "recept": e["recipe_name"], "recept_id": e["recipe_id"],
                "michael": pm, "rachel": pr, "vastgezet": e["locked"],
                "bijgerechten": [s["recipe_name"] for s in e["sides"]],
                "kcal_michael": round(kcal * pm) if kcal is not None else None,
                "kcal_rachel": round(kcal * pr) if kcal is not None else None,
                "eiwit_michael": round(eiwit * pm, 1) if eiwit is not None else None,
                "eiwit_rachel": round(eiwit * pr, 1) if eiwit is not None else None,
            }
            for k in ("kcal_michael", "kcal_rachel", "eiwit_michael", "eiwit_rachel"):
                if item[k] is None:
                    totals["onvolledig"] = True
                else:
                    totals[k] += item[k]
            out_day[slot] = item
        out_day["totaal"] = {k: (round(v, 1) if isinstance(v, float) else v) for k, v in totals.items()}
        days.append(out_day)

    eaten = []
    for s in conn.execute(
        """SELECT cs.id, cs.recipe_id, substr(cs.cooked_at, 1, 10) AS datum, r.name
           FROM cook_sessions cs JOIN recipes r ON r.id = cs.recipe_id
           WHERE substr(cs.cooked_at, 1, 10) BETWEEN ? AND ? AND cs.finished_at IS NOT NULL
           ORDER BY cs.cooked_at""",
        (ws, week_end),
    ).fetchall():
        stars = {r["user"]: r["stars"] for r in conn.execute(
            "SELECT user, stars FROM ratings WHERE cook_session_id = ?", (s["id"],))}
        eaten.append({"datum": s["datum"], "recept": s["name"], "recept_id": s["recipe_id"],
                      "michael": stars.get("michael"), "rachel": stars.get("rachel")})
    return {"week_start": ws, "week_eind": week_end, "dagen": days, "gegeten_en_beoordeeld": eaten,
            "kooksessies": beoordelen.export_sessions(conn, ws, week_end)}


def build_export(conn: Connection, week: Optional[str]) -> dict:
    from app.routers.points import build_overview
    from app.routers.shopping import export_catalog, export_shopping
    from app.routers.fitness import export_fitness
    from app.routers.freezer_plan import export_part as export_freezer_plan
    from app.routers.cook_plan import export_part as export_cook_plan
    ws = planner._week_start(week or planner._today().isoformat())
    beoordelen.sync(conn)
    recipes = {}
    for r in conn.execute("SELECT * FROM recipes ORDER BY name COLLATE NOCASE").fetchall():
        stats = conn.execute(
            """SELECT COUNT(*) AS n, MAX(substr(cooked_at, 1, 10)) AS last FROM cook_sessions
               WHERE recipe_id = ? AND finished_at IS NOT NULL""",
            (r["id"],),
        ).fetchone()
        recipes[r["id"]] = {
            "id": r["id"], "titel": r["name"], "url": f"/recipes/{r['id']}",
            "tags": recipe_tags(conn, r["id"]),
            "porties": r["portions"], "kcal_per_portie": r["kcal_per_portion"],
            "eiwit_per_portie": r["protein_per_portion"], "tijd_min": r["cook_time"],
            "actieve_tijd_min": r["prep_time"], "vegetarisch": bool(r["is_vegetarian"]),
            "bijgerecht": bool(r["is_side_dish"]), "bakken": bool(r["is_baking"]), "advent": bool(r["is_advent"]),
            "bron_url": r["source_url"], "beoordeling": _rating_summary(conn, r["id"]),
            "aantal_keer_gegeten": stats["n"], "laatst_gegeten": stats["last"],
        }
    prev = (date.fromisoformat(ws) - timedelta(days=7)).isoformat()
    return {
        "gegenereerd_op": datetime.now().astimezone().isoformat(timespec="seconds"),
        "uitleg": "Weken lopen van zondag t/m zaterdag. Beoordelingen: 1 t/m 5 sterren in stappen van 0,5, "
                  "per persoon gemiddeld over alle keren gegeten. Porties per vak per persoon. "
                  + beoordelen.EXPORT_UITLEG,
        "week": _week_export(conn, ws, recipes),
        "vorige_week": _week_export(conn, prev, recipes),
        "voorkeuren": {k: [{"tekst": p["text"], "wie": p["who"], "datum": p["noted_on"]} for p in v]
                       for k, v in list_preferences(conn).items()},
        "recepten": list(recipes.values()),
        "punten": build_overview(conn, ws, "week"),
        "boodschappen": export_shopping(conn, ws),
        "catalogus": export_catalog(conn),
        "fitness": export_fitness(conn, ws),
        "vriezerplan": export_freezer_plan(conn, ws),
        "kookplan": export_cook_plan(conn, ws),
    }


@router.get("/export")
def export(week: Optional[str] = None, conn: Connection = Depends(get_db)):
    return build_export(conn, week)
