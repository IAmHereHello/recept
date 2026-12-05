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

from app import meals
from app.database import get_db
from app.meals import clear_slot_persons, set_person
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

def _freezer_lookup(conn: Connection) -> tuple[dict[int, dict], dict[str, list[int]]]:
    """All freezer items by id, and normalized name -> ids of items that still have stock."""
    by_id = {r["id"]: dict(r) for r in conn.execute(
        "SELECT id, kind, name, recipe_id, unit, portions_remaining FROM freezer_items ORDER BY expires_at, id")}
    by_name: dict[str, list[int]] = {}
    for fid, it in by_id.items():
        if it["portions_remaining"] > 0:
            by_name.setdefault(_norm_title(it["name"]), []).append(fid)
    return by_id, by_name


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

    freezer_by_id, freezer_by_name = _freezer_lookup(conn)
    freezer_wanted: dict[int, float] = {}

    def resolve_freezer(ref: dict, label: str) -> Optional[int]:
        if ref.get("vriezer_id") is not None:
            try:
                fid = int(ref["vriezer_id"])
            except (TypeError, ValueError):
                errors.append(f"{label}: vriezer_id '{ref['vriezer_id']}' is geen getal")
                return None
            if fid not in freezer_by_id:
                errors.append(f"{label}: vriezer_id {fid} bestaat niet")
                return None
            if freezer_by_id[fid]["portions_remaining"] <= 0:
                warnings.append(f"{label}: vriezeritem {fid} ({freezer_by_id[fid]['name']}) is op")
            return fid
        name = ref.get("vriezer")
        if not isinstance(name, str) or not name.strip():
            errors.append(f"{label}: geef bij 'vriezer' de naam van een vriezeritem, of 'vriezer_id'")
            return None
        hits = freezer_by_name.get(_norm_title(name), [])
        if not hits:
            errors.append(f"{label}: geen vriezervoorraad met de naam '{name}' (zie vriezervoorraad in de export)")
            return None
        if len(hits) > 1:
            errors.append(f"{label}: meerdere vriezeritems heten '{name}' (id {', '.join(str(h) for h in hits)}); "
                          f"geef 'vriezer_id'")
            return None
        return hits[0]

    def parse_who(raw, label: str) -> Optional[list[str]]:
        who = str(raw).strip().lower()
        if who in USERS:
            return [who]
        if who == "beiden":
            return list(USERS)
        errors.append(f"{label}: 'wie' moet michael, rachel of beiden zijn")
        return None

    def parse_entry(ent: Any, slot: str, slabel: str, persons_done: set, out: dict) -> None:
        """One entry of the new format: shared dish (no 'wie') or a deviation."""
        if isinstance(ent, str):
            ent = {"recept": ent}
        if not isinstance(ent, dict):
            errors.append(f"{slabel}: elk gerecht moet een object zijn")
            return
        kinds = [k for k in ("elders", "vriezer", "recept") if
                 ent.get(k) not in (None, False, "") or (k == "vriezer" and ent.get("vriezer_id") is not None)
                 or (k == "recept" and ent.get("recept_id") is not None)]
        if len(kinds) > 1:
            errors.append(f"{slabel}: geef per gerecht één van 'recept', 'vriezer' of 'elders' (kreeg {', '.join(kinds)})")
            return
        kind = kinds[0] if kinds else "recept"
        if kind == "elders" and ent.get("wie") is None:
            ent = {**ent, "wie": "beiden"}
        if ent.get("wie") is None:
            if out["shared"] is not None:
                errors.append(f"{slabel}: er kan maar één gedeeld gerecht zijn; geef bij de andere gerechten 'wie'")
                return
            shared = {"kind": kind, "ref": None, "freezer_id": None, "sides": []}
            if kind == "vriezer":
                shared["freezer_id"] = resolve_freezer(ent, slabel)
            else:
                shared["ref"] = resolve(ent, slabel)
            pm = _num(ent.get("michael", 1), f"{slabel}: michael", errors, maximum=20)
            pr = _num(ent.get("rachel", 1), f"{slabel}: rachel", errors, maximum=20)
            shared["pm"] = pm if pm is not None else 1
            shared["pr"] = pr if pr is not None else 1
            raw_sides = ent.get("bijgerechten") or []
            if not isinstance(raw_sides, list):
                errors.append(f"{slabel}: 'bijgerechten' moet een lijst zijn")
                raw_sides = []
            for j, side in enumerate(raw_sides):
                side_ref = resolve(side if isinstance(side, dict) else {"recept": side}, f"{slabel} bijgerecht {j + 1}")
                if side_ref:
                    shared["sides"].append(side_ref)
            if shared["ref"] and shared["ref"][0] == "id" and planner.check_slot_recipe(conn, slot, shared["ref"][1]):
                errors.append(f"{slabel}: dit recept is een bijgerecht of bakrecept en kan geen diner zijn")
            out["shared"] = shared
            return
        who = parse_who(ent["wie"], slabel)
        if not who:
            return
        for person in who:
            plabel = f"{slabel} {person}"
            if person in persons_done:
                errors.append(f"{plabel}: staat twee keer in dit vak (één afwijking per persoon)")
                continue
            persons_done.add(person)
            dev = {"person": person, "kind": kind, "ref": None, "freezer_id": None, "portions": 0.0,
                   "label": None, "kcal": None, "protein": None}
            if kind == "elders":
                label_text = ent.get("elders")
                dev["label"] = label_text.strip() if isinstance(label_text, str) and label_text.strip() else "Elders"
                dev["kcal"] = _num(ent.get("kcal"), f"{plabel}: kcal", errors, maximum=10000)
                dev["protein"] = _num(ent.get("eiwit"), f"{plabel}: eiwit", errors, maximum=1000)
            else:
                if kind == "vriezer":
                    dev["freezer_id"] = resolve_freezer(ent, plabel)
                else:
                    dev["ref"] = resolve(ent, plabel)
                    if dev["ref"] and dev["ref"][0] == "id" and planner.check_slot_recipe(conn, slot, dev["ref"][1]):
                        errors.append(f"{plabel}: dit recept is een bijgerecht of bakrecept en kan geen diner zijn")
                raw_p = ent.get("porties", ent.get(person, 1))
                p = _num(raw_p, f"{plabel}: porties", errors, maximum=20)
                dev["portions"] = p if p is not None else 1
                if isinstance(ent.get("notitie"), str):
                    dev["label"] = ent["notitie"].strip() or None
            out["persons"].append(dev)

    NEW_KEYS = ("wie", "vriezer", "vriezer_id", "elders")
    plan = []  # dicts: label, iso, slot, legacy, shared, persons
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
            if isinstance(ref, dict) and not any(ref.get(k) is not None for k in NEW_KEYS):
                # The original format: one shared dish per slot.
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
                plan.append({"label": slabel, "iso": iso, "slot": slot, "legacy": True, "persons": [],
                             "shared": {"kind": "recept", "ref": recipe_ref, "freezer_id": None,
                                        "pm": pm if pm is not None else 1, "pr": pr if pr is not None else 1,
                                        "sides": sides}})
                continue
            entries = ref if isinstance(ref, list) else [ref] if isinstance(ref, dict) else None
            if entries is None:
                errors.append(f"{slabel}: moet een object of een lijst gerechten zijn")
                continue
            if not entries:
                errors.append(f"{slabel}: lege lijst; laat het vak weg of gebruik 'leegmaken'")
                continue
            out = {"label": slabel, "iso": iso, "slot": slot, "legacy": False, "shared": None, "persons": []}
            done: set = set()
            for ent in entries:
                parse_entry(ent, slot, slabel, done, out)
            for dev in out["persons"]:
                if out["shared"] and out["shared"][f"p{dev['person'][0]}"] and not errors:
                    warnings.append(f"{slabel}: {dev['person'].capitalize()} heeft een eigen gerecht; "
                                    f"die porties van het gedeelde gerecht worden 0")
            for item in ([out["shared"]] if out["shared"] else []) + out["persons"]:
                if item.get("freezer_id"):
                    n = (item["pm"] + item["pr"]) if "pm" in item else item["portions"]
                    freezer_wanted[item["freezer_id"]] = freezer_wanted.get(item["freezer_id"], 0) + n
            plan.append(out)
    for fid, n in freezer_wanted.items():
        it = freezer_by_id[fid]
        if it["unit"] == "portie" and n > it["portions_remaining"] + 1e-9:
            warnings.append(f"Vriezer: {_fmt(n)} porties {it['name']} gepland, er liggen er {_fmt(it['portions_remaining'])}")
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
        conn.execute(
            """DELETE FROM plan_slot_persons WHERE date BETWEEN ? AND ?
               AND (date, slot) NOT IN (SELECT date, slot FROM plan_slots WHERE locked = 1)""",
            (ws, week_end))
        res["bijgewerkt"].append(f"Week {ws} t/m {week_end} eerst leeggemaakt ({cur.rowcount} vakken, vastgezette vakken behouden)")

    names = {r["id"]: r["name"] for r in conn.execute("SELECT id, name FROM recipes")}
    for entry in plan:
        slabel, iso, slot, shared = entry["label"], entry["iso"], entry["slot"], entry["shared"]
        if (iso, slot) in locked:
            res["overgeslagen"].append(f"{slabel}: vastgezet in de planner, niet aangepast")
            continue
        before = conn.execute("SELECT recipe_id, freezer_item_id FROM plan_slots WHERE date=? AND slot=?",
                              (iso, slot)).fetchone()
        item: dict = {"datum": iso, "vak": slot}
        text = f"{slabel}: "
        if shared is not None:
            fid = shared["freezer_id"]
            if shared["kind"] == "vriezer":
                rid = freezer_by_id[fid]["recipe_id"]
                dish = freezer_by_id[fid]["name"]
            else:
                rid = rid_of(shared["ref"])
                dish = names.get(rid)
            if slot == "diner" and planner.check_slot_recipe(conn, slot, rid):
                res["fouten"].append(f"{slabel}: '{names.get(rid)}' is een bijgerecht of bakrecept en kan geen diner zijn")
                return
            pm, pr = shared["pm"], shared["pr"]
            clear_slot_persons(conn, iso, slot)
            planner.upsert_slot(conn, iso, slot, PlanSlotIn(recipe_id=rid, portions_michael=pm, portions_rachel=pr,
                                                            freezer_item_id=fid))
            conn.execute("DELETE FROM plan_slot_sides WHERE date=? AND slot=?", (iso, slot))
            for sref in shared["sides"]:
                conn.execute("INSERT OR IGNORE INTO plan_slot_sides (date, slot, recipe_id) VALUES (?,?,?)",
                             (iso, slot, rid_of(sref)))
            text += f"{dish}{' (uit de vriezer)' if fid else ''} (Michael {_fmt(pm)}, Rachel {_fmt(pr)})"
            if before and before["recipe_id"] and before["recipe_id"] != rid:
                text += f", verving {names.get(before['recipe_id'])}"
            elif before and not before["recipe_id"] and before["freezer_item_id"] and before["freezer_item_id"] != fid:
                old = freezer_by_id.get(before["freezer_item_id"])
                text += f", verving {old['name'] if old else 'vriezergerecht'}"
            item.update({"recept_id": rid, "recept": dish, "michael": pm, "rachel": pr})
            if fid:
                item["vriezer_id"] = fid
        persons_out = {}
        for dev in entry["persons"]:
            person = dev["person"]
            if dev["kind"] == "elders":
                set_person(conn, iso, slot, person, "elders", label=dev["label"], kcal=dev["kcal"], protein=dev["protein"])
                desc = f"elders ({dev['label']}" + (f", ca. {_fmt(dev['kcal'])} kcal" if dev["kcal"] is not None else "") + ")"
                persons_out[person] = {"soort": "elders", "label": dev["label"], "kcal": dev["kcal"]}
            elif dev["kind"] == "vriezer":
                fid = dev["freezer_id"]
                set_person(conn, iso, slot, person, "vriezer", freezer_item_id=fid, portions=dev["portions"],
                           label=dev["label"])
                fname = freezer_by_id[fid]["name"]
                desc = f"{fname} uit de vriezer ({_fmt(dev['portions'])})"
                persons_out[person] = {"soort": "vriezer", "vriezer_id": fid, "naam": fname, "porties": dev["portions"]}
            else:
                rid = rid_of(dev["ref"])
                if slot == "diner" and planner.check_slot_recipe(conn, slot, rid):
                    res["fouten"].append(f"{slabel}: '{names.get(rid)}' is een bijgerecht of bakrecept en kan geen diner zijn")
                    return
                set_person(conn, iso, slot, person, "recept", recipe_id=rid, portions=dev["portions"], label=dev["label"])
                desc = f"{names.get(rid)} ({_fmt(dev['portions'])})"
                persons_out[person] = {"soort": "recept", "recept_id": rid, "recept": names.get(rid),
                                       "porties": dev["portions"]}
            if shared is not None:
                item[person] = 0
            text += ("; " if text[-2:] != ": " else "") + f"{person.capitalize()}: {desc}"
        if persons_out:
            item["personen"] = persons_out
        res["aangemaakt"].append(text)
        res["items"].append(item)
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


# ---------------------------------------------------------------- freezer stock

FREEZER_KINDS = ("gerecht", "ingredient")
FREEZER_STOCK_KEYS = {
    "naam", "soort", "porties", "hoeveelheid", "eenheid", "kcal_per_portie", "eiwit_per_portie", "geschat",
    "ingevroren", "houdbaar_tot", "recept", "recept_id", "notitie", "automatisch_gebruiken", "verwijderen", "id",
}


def _date_field(value, label: str, errors: list) -> Optional[str]:
    if value in (None, ""):
        return None
    try:
        return date.fromisoformat(str(value)).isoformat()
    except ValueError:
        errors.append(f"{label}: '{value}' is geen geldige datum (JJJJ-MM-DD)")
        return None


def _insert_or_update_freezer_item(conn: Connection, it: dict, existing_id: Optional[int]) -> int:
    """Write one freezer stock item. Plain SQL against freezer_items, private to
    this import until meals.py / freezer.py offer a shared helper. An update
    only changes the fields given in the import (it["given"])."""
    if existing_id:
        cols = {"recipe_id": "recipe_id", "unit": "unit", "kcal": "kcal_per_portion", "protein": "protein_per_portion",
                "estimated": "estimated", "auto_use": "auto_use", "note": "note", "expires_at": "expires_at"}
        sets, args = [], []
        for key, col in cols.items():
            if key in it["given"]:
                sets.append(f"{col} = ?")
                args.append(int(it[key]) if isinstance(it[key], bool) else it[key])
        if it["amount"] is not None:
            sets += ["portions_remaining = ?", "portions_total = max(portions_total, ?)"]
            args += [it["amount"], it["amount"]]
        if it["catalog_id"]:
            sets.append("catalog_id = ?")
            args.append(it["catalog_id"])
        sets.append("updated_at = datetime('now', 'localtime')")
        conn.execute(f"UPDATE freezer_items SET {', '.join(sets)} WHERE id = ?", (*args, existing_id))
        return existing_id
    return conn.execute(
        """INSERT INTO freezer_items
           (kind, name, recipe_id, portions_total, portions_remaining, unit, kcal_per_portion, protein_per_portion,
            estimated, catalog_id, auto_use, note, frozen_at, expires_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (it["kind"], it["name"], it["recipe_id"], it["amount"], it["amount"], it["unit"], it["kcal"], it["protein"],
         int(it["estimated"]), it["catalog_id"], int(it["auto_use"]), it["note"], it["frozen_at"],
         it["expires_at"])).lastrowid


def _import_freezer_stock(conn: Connection, payload: Any, res: dict) -> None:
    """{"vriezervoorraad": [...]}: add, update (same naam + soort + ingevroren) or
    remove ("verwijderen": true) freezer stock items. Validates everything first."""
    from app.routers.freezer import DEFAULT_FREEZER_MONTHS, _add_months
    from app.shopping import create_catalog_item, resolve_catalog_id

    errors, warnings = res["fouten"], res["waarschuwingen"]
    raw_list = payload.get("vriezervoorraad") if isinstance(payload, dict) else payload
    if not isinstance(raw_list, list) or not raw_list:
        errors.append('Verwacht {"vriezervoorraad": [...]} met minstens één item')
        return
    existing_titles = _existing_by_title(conn)
    recipes = {r["id"]: dict(r) for r in conn.execute(
        "SELECT id, name, freezer_months, kcal_per_portion, protein_per_portion FROM recipes")}
    today = meals.today()
    todo, seen = [], {}
    for i, raw in enumerate(raw_list):
        label = f"Item {i + 1}"
        if not isinstance(raw, dict):
            errors.append(f"{label}: moet een object zijn")
            continue
        unknown = sorted(set(raw) - FREEZER_STOCK_KEYS)
        if unknown:
            warnings.append(f"{label}: onbekende velden genegeerd: {', '.join(unknown)}")
        n_err = len(errors)
        recipe_id = None
        if raw.get("recept_id") is not None:
            try:
                recipe_id = int(raw["recept_id"])
            except (TypeError, ValueError):
                recipe_id = -1
            if recipe_id not in recipes:
                errors.append(f"{label}: recept_id {raw['recept_id']} bestaat niet")
                recipe_id = None
        elif raw.get("recept") not in (None, ""):
            recipe_id = existing_titles.get(_norm_title(str(raw["recept"])))
            if recipe_id is None:
                errors.append(f"{label}: recept '{raw['recept']}' bestaat niet")
        recipe = recipes.get(recipe_id)
        name = raw.get("naam")
        name = " ".join(name.split()) if isinstance(name, str) else ""
        if not name and recipe:
            name = recipe["name"]
        if not name:
            errors.append(f"{label}: 'naam' ontbreekt")
            continue
        label = f"{label} ({name})"
        kind = str(raw.get("soort") or "gerecht").strip().lower().replace("ë", "e")
        if kind not in FREEZER_KINDS:
            errors.append(f"{label}: 'soort' moet gerecht of ingredient zijn")
            continue
        frozen = _date_field(raw.get("ingevroren"), f"{label}: ingevroren", errors) or today.isoformat()
        key = (_norm_title(name), kind, frozen)
        match = conn.execute(
            """SELECT id FROM freezer_items WHERE lower(trim(name)) = ? AND kind = ? AND frozen_at = ?
               ORDER BY id LIMIT 1""", (key[0], kind, frozen)).fetchone()
        if raw.get("verwijderen"):
            if len(errors) == n_err:
                todo.append({"label": label, "delete": True, "existing_id": match["id"] if match else None,
                             "name": name, "kind": kind, "frozen_at": frozen})
            continue
        given = set()
        if raw.get("porties") is not None:
            amount = _num(raw.get("porties"), f"{label}: porties", errors, maximum=10000)
            unit = str(raw.get("eenheid") or "portie").strip().lower()
            given.add("unit")
        else:
            amount = _num(raw.get("hoeveelheid"), f"{label}: hoeveelheid", errors, maximum=100000)
            unit = str(raw.get("eenheid") or ("portie" if kind == "gerecht" else "")).strip().lower()
            if raw.get("eenheid"):
                given.add("unit")
        unit = {"porties": "portie", "gram": "g", "stuks": "stuk"}.get(unit, unit)
        if (not match or "unit" in given) and unit not in meals.FREEZER_UNITS:
            errors.append(f"{label}: 'eenheid' moet portie, g, ml of stuk zijn")
        if amount is None and not match and len(errors) == n_err:
            errors.append(f"{label}: geef 'porties' (gerecht) of 'hoeveelheid' + 'eenheid'")
        elif amount is not None and amount <= 0 and not match:
            errors.append(f"{label}: hoeveelheid moet groter dan 0 zijn")
        kcal = _num(raw.get("kcal_per_portie"), f"{label}: kcal_per_portie", errors, maximum=10000)
        protein = _num(raw.get("eiwit_per_portie"), f"{label}: eiwit_per_portie", errors, maximum=1000)
        expires = _date_field(raw.get("houdbaar_tot"), f"{label}: houdbaar_tot", errors)
        if len(errors) > n_err:
            continue
        for k, field in (("kcal", "kcal_per_portie"), ("protein", "eiwit_per_portie"), ("estimated", "geschat"),
                         ("auto_use", "automatisch_gebruiken"), ("note", "notitie"), ("expires_at", "houdbaar_tot")):
            if field in raw:
                given.add(k)
        if "recept" in raw or "recept_id" in raw:
            given.add("recipe_id")
        if not match:
            if recipe and kcal is None and protein is None and raw.get("geschat") is None:
                kcal, protein = recipe["kcal_per_portion"], recipe["protein_per_portion"]
            if not expires:
                months = (recipe or {}).get("freezer_months") or DEFAULT_FREEZER_MONTHS
                expires = _add_months(date.fromisoformat(frozen), months).isoformat()
        if expires and expires < today.isoformat():
            warnings.append(f"{label}: houdbaar tot {expires} ligt in het verleden")
        note = raw.get("notitie")
        item = {"label": label, "delete": False, "existing_id": match["id"] if match else None, "given": given,
                "kind": kind, "name": name, "recipe_id": recipe_id, "amount": amount, "unit": unit,
                "kcal": kcal, "protein": protein, "estimated": bool(raw.get("geschat")),
                "auto_use": raw.get("automatisch_gebruiken") is not False,
                "note": note.strip() if isinstance(note, str) and note.strip() else None,
                "frozen_at": frozen, "expires_at": expires, "catalog_id": None}
        if key in seen:
            warnings.append(f"{label}: zelfde naam, soort en ingevroren-datum als item {seen[key] + 1}; de laatste telt")
            todo[seen[key]] = None
        seen[key] = len(todo)
        todo.append(item)
    if errors:
        return
    for it in todo:
        if it is None:
            continue
        if it["delete"]:
            if it["existing_id"] is None:
                res["overgeslagen"].append(f"{it['label']}: niet gevonden (ingevroren {it['frozen_at']}), niets verwijderd")
                continue
            conn.execute("DELETE FROM freezer_items WHERE id = ?", (it["existing_id"],))
            res["bijgewerkt"].append(f"{it['label']}: verwijderd uit de vriezer")
            res["items"].append({"id": it["existing_id"], "naam": it["name"], "soort": it["kind"],
                                 "status": "verwijderd"})
            continue
        if it["kind"] == "ingredient":
            it["catalog_id"] = resolve_catalog_id(conn, it["name"]) or create_catalog_item(conn, it["name"])
        fid = _insert_or_update_freezer_item(conn, it, it["existing_id"])
        row = conn.execute("SELECT * FROM freezer_items WHERE id = ?", (fid,)).fetchone()
        unit = "porties" if row["unit"] == "portie" else row["unit"]
        text = (f"{row['name']} ({row['kind']}, {_fmt(row['portions_remaining'])} {unit}, ingevroren {row['frozen_at']}, "
                f"houdbaar tot {row['expires_at']})")
        status = "bijgewerkt" if it["existing_id"] else "aangemaakt"
        res[status].append(f"{text} (vriezer {fid})")
        res["items"].append({"id": fid, "naam": row["name"], "soort": row["kind"],
                             "hoeveelheid": row["portions_remaining"], "eenheid": row["unit"],
                             "ingevroren": row["frozen_at"], "houdbaar_tot": row["expires_at"],
                             "recept_id": row["recipe_id"], "status": status})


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
        elif soort == "vriezervoorraad":
            _import_freezer_stock(conn, payload, res)
        else:
            raise HTTPException(404, "Onbekend importtype (recept, planning, beoordelingen, voorkeuren, punten, "
                                     "catalogus, schema, oefenvoorkeuren, vriezerplan, kookplan, vriezervoorraad)")
        if res["fouten"]:
            conn.rollback()
            res["ok"] = False
            res["aangemaakt"], res["bestaand"], res["bijgewerkt"], res["overgeslagen"], res["items"] = [], [], [], [], []
            res.pop("mijlpalen_ontgrendeld", None)
            res["samenvatting"] = f"Niets geïmporteerd: {len(res['fouten'])} fout(en) gevonden."
        else:
            conn.commit()
            if soort in ("planning", "vriezervoorraad"):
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


def _slot_meal_index(conn: Connection, ws: str, week_end: str) -> dict[tuple, list[dict]]:
    out: dict[tuple, list[dict]] = {}
    for m in meals.slot_meals(conn, ws, week_end):
        out.setdefault((m["date"], m["slot"]), []).append(m)
    return out


def _person_info(m: dict) -> dict:
    """A person's own entry in a slot (export, full format)."""
    if m["kind"] == "elders":
        return {"soort": "elders", "label": m["label"], "kcal": m["kcal"], "geschat": m["kcal"] is not None}
    out = {"soort": m["kind"], "recept": m["name"], "recept_id": m["recipe_id"], "porties": m["portions"],
           "kcal": round(m["kcal"]) if m["kcal"] is not None else None,
           "eiwit": round(m["protein"], 1) if m["protein"] is not None else None}
    if m["freezer_item_id"]:
        out["vriezer_id"] = m["freezer_item_id"]
    if m["label"]:
        out["notitie"] = m["label"]
    return out


def _dish_info(d: dict) -> dict:
    return {"soort": d["kind"], "naam": d["name"], "recept_id": d["recipe_id"], "vriezer_id": d["freezer_item_id"],
            "label": d["label"], "bron": d["source"], "michael": d["michael"], "rachel": d["rachel"],
            "kcal_michael": None if d["kcal_michael"] is None else round(d["kcal_michael"]),
            "kcal_rachel": None if d["kcal_rachel"] is None else round(d["kcal_rachel"]),
            "kcal_geschat": d["kcal_geschat"]}


def _week_export(conn: Connection, ws: str, recipes: dict[int, dict]) -> dict:
    data = planner.get_week_data(conn, ws)
    week_end = (date.fromisoformat(ws) + timedelta(days=6)).isoformat()
    by_slot = _slot_meal_index(conn, ws, week_end)
    freezer, _ = _freezer_lookup(conn)
    fi_nutrition = {r["id"]: dict(r) for r in conn.execute(
        "SELECT id, kcal_per_portion, protein_per_portion FROM freezer_items")}
    days = []
    for i, day in enumerate(planner.DAYS):
        d = data[day]
        out_day = {"datum": d["date"], "dag": DAY_NAMES_NL[i]}
        totals = {"kcal_michael": 0.0, "kcal_rachel": 0.0, "eiwit_michael": 0.0, "eiwit_rachel": 0.0,
                  "onvolledig": False}
        day_meals = []
        for slot in planner.SLOTS:
            e = d[slot]
            slot_meals = by_slot.get((d["date"], slot), [])
            day_meals += slot_meals
            own = [m for m in slot_meals if m["source"] == "eigen"]
            fid = e.get("freezer_item_id") if e else None
            if e and (e.get("recipe_id") or (fid and fid in freezer)):
                pm, pr = e["portions_michael"], e["portions_rachel"]
                if e.get("recipe_id"):
                    r = recipes.get(e["recipe_id"], {})
                    name, kcal, eiwit = e["recipe_name"], r.get("kcal_per_portie"), r.get("eiwit_per_portie")
                else:
                    name = freezer[fid]["name"]
                    kcal, eiwit = fi_nutrition[fid]["kcal_per_portion"], fi_nutrition[fid]["protein_per_portion"]
                item = {
                    "recept": name, "recept_id": e.get("recipe_id"),
                    "michael": pm, "rachel": pr, "vastgezet": e["locked"],
                    "bijgerechten": [s["recipe_name"] for s in e["sides"]],
                    "kcal_michael": round(kcal * pm) if kcal is not None else None,
                    "kcal_rachel": round(kcal * pr) if kcal is not None else None,
                    "eiwit_michael": round(eiwit * pm, 1) if eiwit is not None else None,
                    "eiwit_rachel": round(eiwit * pr, 1) if eiwit is not None else None,
                }
                if fid:
                    item["vriezer_id"] = fid
                for k in ("kcal_michael", "kcal_rachel", "eiwit_michael", "eiwit_rachel"):
                    if item[k] is None:
                        totals["onvolledig"] = True
                    else:
                        totals[k] += item[k]
            elif e:
                item = {"recept": None, "bijgerechten": [s["recipe_name"] for s in e["sides"]]}
            else:
                item = None
            if own:
                # Per-person deviations: the keys above keep describing the shared dish.
                item = item or {"recept": None, "bijgerechten": []}
                item["personen"] = {m["person"]: _person_info(m) for m in own}
                item["gerechten"] = [_dish_info(x) for x in meals.slot_dishes(conn, d["date"], slot)]
            out_day[slot] = item
        out_day["totaal"] = {k: (round(v, 1) if isinstance(v, float) else v) for k, v in totals.items()}
        out_day["dagtotaal"] = meals.day_totals(day_meals)
        days.append(out_day)

    return {"week_start": ws, "week_eind": week_end, "dagen": days, "gegeten_en_beoordeeld": _eaten(conn, ws, week_end),
            "kooksessies": beoordelen.export_sessions(conn, ws, week_end)}


def _eaten(conn: Connection, ws: str, week_end: str) -> list[dict]:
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
    return eaten


def _recipe_stats(conn: Connection) -> dict[int, dict]:
    return {r["recipe_id"]: dict(r) for r in conn.execute(
        """SELECT recipe_id, COUNT(*) AS n, MAX(substr(cooked_at, 1, 10)) AS last FROM cook_sessions
           WHERE finished_at IS NOT NULL GROUP BY recipe_id""")}


def _full_recipes(conn: Connection) -> dict[int, dict]:
    recipes = {}
    stats = _recipe_stats(conn)
    for r in conn.execute("SELECT * FROM recipes ORDER BY name COLLATE NOCASE").fetchall():
        st = stats.get(r["id"], {"n": 0, "last": None})
        recipes[r["id"]] = {
            "id": r["id"], "titel": r["name"], "url": f"/recipes/{r['id']}",
            "tags": recipe_tags(conn, r["id"]),
            "porties": r["portions"], "kcal_per_portie": r["kcal_per_portion"],
            "eiwit_per_portie": r["protein_per_portion"], "tijd_min": r["cook_time"],
            "actieve_tijd_min": r["prep_time"], "vegetarisch": bool(r["is_vegetarian"]),
            "bijgerecht": bool(r["is_side_dish"]), "bakken": bool(r["is_baking"]), "advent": bool(r["is_advent"]),
            "bron_url": r["source_url"], "beoordeling": _rating_summary(conn, r["id"]),
            "aantal_keer_gegeten": st["n"], "laatst_gegeten": st["last"],
            "gearchiveerd": r["archived_at"] is not None,
        }
    return recipes


def _stock_part(conn: Connection) -> list[dict]:
    out = []
    for it in meals.stock_overview(conn):
        out.append({
            "id": it["id"], "naam": it["name"], "soort": it["kind"], "recept_id": it["recipe_id"],
            "hoeveelheid": it["portions_remaining"], "eenheid": it["unit"],
            "kcal_per_portie": it["kcal_per_portion"], "eiwit_per_portie": it["protein_per_portion"],
            "geschat": bool(it["estimated"]), "ingevroren": it["frozen_at"], "houdbaar_tot": it["expires_at"],
            "gereserveerd": it["gereserveerd"], "vrij": it["vrij"], "notitie": it["note"],
        })
    return out


def _weight_part(conn: Connection, full: bool = False) -> dict:
    from app.routers import weight
    today = weight._today()
    people = {}
    for person in USERS:
        p = weight._person_overview(conn, person, today)
        prof, st = p["profile"], p["stats"]
        people[person] = {
            "gewicht_kg": st["current_weight_kg"], "gewogen_op": st["current_date"],
            "gewogen_deze_week": p["weighed_this_week"], "doel_kg": prof["goal_weight_kg"],
            "nog_te_gaan_kg": st["to_go_kg"], "kcal_doel": prof["kcal_target"],
            "kcal_doel_notitie": prof["kcal_target_note"], "kcal_doel_bijgewerkt": prof["kcal_target_updated_at"],
            "tempo_kg_per_week_4w": st["pace_kg_per_week_4w"], "trend_kg_per_week_8w": st["trend_kg_per_week_8w"],
            "start_kg": st["start_weight_kg"], "bmi": st["bmi"],
            "lengte_cm": prof["height_cm"], "leeftijd": prof["age"], "geslacht": prof["sex"],
            "activiteit": prof["activity_level"],
            "laatste_metingen": [[m["measured_on"], m["weight_kg"]] for m in p["measurements"][-(12 if full else 4):]],
        }
    return {"uitleg": "Gewicht in kg; tempo en trend in kg per week, negatief = afvallen. "
                      "laatste_metingen: [datum, kg]. kcal_doel per dag.", **people}


def build_export(conn: Connection, week: Optional[str]) -> dict:
    from app.routers.points import build_overview
    from app.routers.shopping import export_catalog, export_shopping
    from app.routers.fitness import export_fitness
    from app.routers.freezer_plan import export_part as export_freezer_plan
    from app.routers.cook_plan import export_part as export_cook_plan
    ws = planner._week_start(week or planner._today().isoformat())
    beoordelen.sync(conn)
    recipes = _full_recipes(conn)
    prev = (date.fromisoformat(ws) - timedelta(days=7)).isoformat()
    return {
        "gegenereerd_op": datetime.now().astimezone().isoformat(timespec="seconds"),
        "uitleg": "Weken lopen van zondag t/m zaterdag. Beoordelingen: 1 t/m 5 sterren in stappen van 0,5, "
                  "per persoon gemiddeld over alle keren gegeten. Porties per vak per persoon. "
                  + beoordelen.EXPORT_UITLEG + " " + FULL_EXPORT_UITLEG_EXTRA,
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
        "vriezervoorraad": _stock_part(conn),
        "gewicht": _weight_part(conn, full=True),
    }


FULL_EXPORT_UITLEG_EXTRA = (
    "Per vak beschrijven recept/recept_id/michael/rachel/kcal_* het gedeelde gerecht (een vriezergerecht zonder "
    "recept: recept = naam van het vriezeritem, recept_id null, vriezer_id gezet). Eet iemand iets anders, dan "
    "staan er ook 'personen' (per persoon: soort recept, vriezer of elders, met porties of geschatte kcal) en "
    "'gerechten' (alle gerechten in het vak); die persoon heeft dan 0 porties van het gedeelde gerecht. "
    "dagtotaal per persoon: kcal_bekend (recept/vriezer), kcal_geschat (elders en geschatte vriezeritems), "
    "onbekend (vakken zonder kcal). gearchiveerd: true = verborgen recept, niet meer inplannen. "
    "Korte versie: /api/export?week=...&compact=1.")


# ---------------------------------------------------------------- compact export

COMPACT_EXTRAS = ("catalogus", "boodschappen", "fitness", "recepten_volledig", "punten", "vriezerplan", "kookplan",
                  "kooksessies", "gewicht")

IMPORT_SOORTEN = ("recept", "planning", "beoordelingen", "voorkeuren", "punten", "catalogus", "schema",
                  "oefenvoorkeuren", "kookplan", "vriezerplan", "vriezervoorraad")

COMPACT_UITLEG = (
    "Compacte export (compact=1). Weken lopen van zondag t/m zaterdag. Velden zonder waarde (null, false, leeg) "
    "zijn weggelaten. "
    "week/vorige_week.dagen: per vak (ontbijt, lunch, diner, snack) een lijst gerechten in hetzelfde formaat als "
    "de planning-import: het eerste gerecht zonder 'wie' is het gedeelde gerecht met porties michael/rachel "
    "(ontbrekende porties = 1, zoals bij de import) "
    "({recept} of {vriezer, vriezer_id}); gerechten met 'wie' zijn afwijkingen van één persoon "
    "({recept, wie, porties}, {vriezer, vriezer_id, wie, porties} of {elders, wie, kcal = schatting}). "
    "vast = vastgezet in de planner. totaal per persoon per dag: bekend (kcal uit recepten/vriezer), "
    "geschat (elders en geschatte vriezeritems), eiwit (g), onbekend (vakken zonder kcal). "
    "vorige_week.kooksessies: per kooksessie per persoon de sterren (1-5) of de status van de vraag (open, "
    "niet_gegeten_doorgeschoven, vervallen, niet_van_toepassing). "
    "recepten: tabel met 'kolommen' en 'rijen'; tags als kommalijst, met de vlaggen veg, bijgerecht (geen "
    "diner), bakken, advent en niet-invriesbaar; "
    "sterren = gemiddelde per persoon; gearchiveerde recepten ontbreken. "
    "vriezervoorraad: hoeveelheid in eenheid (g, ml, stuk; ontbreekt = porties), soort ontbreekt = gerecht, "
    "gereserveerd = door de planning (ontbreekt = 0), vrij = rest. "
    "kookplan: kookmomenten; verdeling per bestemming als 'bestemming [datum] [vak] porties michael/rachel' "
    "(bestemming vandaag, bakje, vriezer of over; datum ontbreekt = kookdatum). "
    "Meer detail: &met= kommalijst uit " + ", ".join(COMPACT_EXTRAS) + " (volledige onderdelen zoals in de "
    "gewone export). "
    "Schrijven: POST /api/import/json/{soort} met JSON-body, soort is " + ", ".join(IMPORT_SOORTEN) + ". "
    "Dezelfde validatie en hetzelfde antwoord als de Importeren-pagina's: {ok, samenvatting, aangemaakt, bestaand, "
    "bijgewerkt, overgeslagen, waarschuwingen, fouten, items}. Alles of niets: bij één fout wordt niets "
    "opgeslagen en staan alle fouten in 'fouten'. "
    "planning: {week_start, dagen: [{datum of dag, <vak>: object of lijst gerechten}], leegmaken?, recepten?}; "
    "een vak opnieuw importeren met een gedeeld gerecht vervangt ook de afwijkingen; alleen 'wie'-gerechten "
    "wijzigen alleen die personen; vastgezette vakken worden overgeslagen. "
    "vriezervoorraad: {vriezervoorraad: [{naam, soort gerecht|ingredient, porties of hoeveelheid+eenheid, "
    "kcal_per_portie, eiwit_per_portie, geschat, ingevroren, houdbaar_tot, recept}]}; zelfde naam+soort+"
    "ingevroren = bijwerken; verwijderen: true haalt weg.")


def _clean(x):
    """Drop None / False / empty values (keep 0) to keep the compact export small."""
    if isinstance(x, dict):
        out = {}
        for k, v in x.items():
            v = _clean(v)
            if v is None or v is False or v == "" or v == [] or v == {}:
                continue
            out[k] = v
        return out
    if isinstance(x, list):
        return [_clean(v) for v in x]
    if isinstance(x, float) and x.is_integer():
        return int(x)
    if isinstance(x, float):
        return round(x, 2)
    return x


def _not_one(x):
    """Portions of 1 are left out (1 is also the import default)."""
    return None if x == 1 else x


def _compact_week(conn: Connection, ws: str) -> dict:
    week_end = (date.fromisoformat(ws) + timedelta(days=6)).isoformat()
    by_slot = _slot_meal_index(conn, ws, week_end)
    freezer, _ = _freezer_lookup(conn)
    names = {r["id"]: r["name"] for r in conn.execute("SELECT id, name FROM recipes")}
    shared = {(r["date"], r["slot"]): dict(r) for r in conn.execute(
        "SELECT * FROM plan_slots WHERE date BETWEEN ? AND ?", (ws, week_end))}
    sides: dict[tuple, list] = {}
    for r in conn.execute(
            """SELECT pss.date, pss.slot, r.name FROM plan_slot_sides pss JOIN recipes r ON r.id = pss.recipe_id
               WHERE pss.date BETWEEN ? AND ? ORDER BY pss.id""", (ws, week_end)):
        sides.setdefault((r["date"], r["slot"]), []).append(r["name"])
    days = []
    for i in range(7):
        iso = (date.fromisoformat(ws) + timedelta(days=i)).isoformat()
        out_day: dict = {"datum": iso, "dag": DAY_NAMES_NL[i]}
        day_meals = []
        for slot in planner.SLOTS:
            slot_meals = by_slot.get((iso, slot), [])
            day_meals += slot_meals
            dishes = []
            ps = shared.get((iso, slot))
            if ps and (ps["recipe_id"] or ps["freezer_item_id"]):
                fid = ps["freezer_item_id"] if ps["freezer_item_id"] in freezer else None
                if fid:
                    dish = {"vriezer": freezer[fid]["name"], "vriezer_id": fid}
                else:
                    dish = {"recept": names.get(ps["recipe_id"])}
                dish.update({"michael": _not_one(ps["portions_michael"]), "rachel": _not_one(ps["portions_rachel"]),
                             "vast": bool(ps["locked"]), "bijgerechten": sides.get((iso, slot))})
                dishes.append(dish)
            elif sides.get((iso, slot)):
                dishes.append({"bijgerechten": sides[(iso, slot)]})
            for m in slot_meals:
                if m["source"] != "eigen":
                    continue
                if m["kind"] == "elders":
                    dishes.append({"elders": m["label"] or "Elders", "wie": m["person"], "kcal": m["kcal"]})
                elif m["kind"] == "vriezer":
                    dishes.append({"vriezer": m["name"], "vriezer_id": m["freezer_item_id"], "wie": m["person"],
                                   "porties": _not_one(m["portions"])})
                else:
                    dishes.append({"recept": m["name"], "wie": m["person"],
                                   "porties": _not_one(m["portions"])})
            if dishes:
                out_day[slot] = dishes
        tot = meals.day_totals(day_meals)
        out_day["totaal"] = {p: {"bekend": t["kcal_bekend"], "geschat": t["kcal_geschat"] or None,
                                 "eiwit": round(t["eiwit"]), "onbekend": t["onbekend"]} for p, t in tot.items()}
        days.append(out_day)
    return {"week_start": ws, "dagen": days}


def _compact_recipes(conn: Connection) -> dict:
    stats = _recipe_stats(conn)
    tags: dict[int, list] = {}
    for r in conn.execute("SELECT recipe_id, tag FROM recipe_tags ORDER BY rowid"):
        tags.setdefault(r["recipe_id"], []).append(r["tag"])
    stars = {(r["recipe_id"], r["user"]): r["a"] for r in conn.execute(
        """SELECT cs.recipe_id, r.user, AVG(r.stars) AS a FROM ratings r
           JOIN cook_sessions cs ON cs.id = r.cook_session_id GROUP BY cs.recipe_id, r.user""")}
    rows = []
    for r in conn.execute(
            "SELECT * FROM recipes WHERE archived_at IS NULL ORDER BY name COLLATE NOCASE").fetchall():
        flags = [f for f, on in (("veg", r["is_vegetarian"]), ("bijgerecht", r["is_side_dish"]),
                                 ("bakken", r["is_baking"]), ("advent", r["is_advent"]),
                                 ("niet-invriesbaar", not r["is_freezable"])) if on]
        st = stats.get(r["id"], {"n": 0, "last": None})

        def star(user):
            v = stars.get((r["id"], user))
            return None if v is None else round(v, 1)
        rows.append([r["id"], r["name"], r["portions"], r["kcal_per_portion"], r["protein_per_portion"],
                     ",".join(tags.get(r["id"], []) + flags), star("michael"), star("rachel"),
                     st["n"], st["last"]])
    return {"kolommen": ["id", "titel", "porties", "kcal", "eiwit", "tags", "sterren_michael",
                         "sterren_rachel", "keer_gegeten", "laatst_gegeten"], "rijen": rows}


def _compact_cook_plan(conn: Connection, ws: str) -> list[dict]:
    """Cook moments; each destination as one line "bestemming [datum] [vak] michael/rachel"."""
    from app.routers.cook_plan import list_between
    end = (date.fromisoformat(ws) + timedelta(days=6)).isoformat()
    out = []
    for i in list_between(conn, ws, end):
        parts = []
        for p in i["verdeling"]:
            bits = [p["bestemming"]]
            if p["datum"] and p["datum"] != i["datum"]:
                bits.append(p["datum"])
            if p["vak"]:
                bits.append(p["vak"])
            if p["bestemming"] == "over":
                bits.append(f"{p['porties']:g}")
            else:
                bits.append(f"{p['michael']:g}/{p['rachel']:g}")
            parts.append(" ".join(bits))
        out.append({"datum": i["datum"], "soort": i["soort"], "recept": i["recept"], "porties": i["porties"],
                    "verdeling": parts, "over": i["over"] or None, "notitie": i["notitie"], "klaar": i["klaar"]})
    return out


def _compact_freezer_plan(conn: Connection, ws: str) -> list[dict]:
    from app.routers.freezer_plan import list_between, sync_with_planner
    sync_with_planner(conn)
    end = (date.fromisoformat(ws) + timedelta(days=13)).isoformat()
    return [{"soort": r["soort"], "recept": r["recept"], "porties": r["porties"], "datum": r["datum"],
             "tijd": r["tijd"], "voor": r["voor"], "status": r["status"], "gemist": r["gemist"]}
            for r in list_between(conn, ws, end)]


def _compact_points(conn: Connection, ws: str) -> dict:
    from app.routers.points import build_overview
    p = build_overview(conn, ws, "week")
    nxt = p.get("volgende_mijlpaal")
    return {
        "teamtotaal": p["teamtotaal"],
        "week": {k: v for k, v in p["week"].items() if k not in ("start", "eind")},
        "vorige_week": {k: v for k, v in p["vorige_week"].items() if k not in ("start", "eind")},
        "streak_weken": p["streak"]["huidig_weken"],
        "volgende_mijlpaal": {k: nxt.get(k) for k in ("punten", "beloning", "nog_nodig")} if nxt else None,
        "deze_week": [{"soort": t.get("activiteit") or t.get("soort"), "persoon": t.get("persoon"),
                       "datum": t.get("datum"), "punten": t.get("punten")}
                      for t in p["tijdlijn"] if t.get("week_start") == ws],
    }


def _compact_sessions(conn: Connection, ws: str) -> list[dict]:
    """Cook sessions of a week with per person the stars, or the open status."""
    week_end = (date.fromisoformat(ws) + timedelta(days=6)).isoformat()
    out = []
    for s in beoordelen.export_sessions(conn, ws, week_end):
        em = s["eetmoment"]
        item = {"recept": s["recept"], "gekookt": s["kookdatum"],
                "eetmoment": f"{em['datum']} {em['vak']}" if em else None}
        for p, v in s["personen"].items():
            item[p] = v.get("rating") if v.get("rating") is not None else v.get("status")
        out.append(item)
    return out


def build_compact_export(conn: Connection, week: Optional[str], extras: Optional[str] = None) -> dict:
    ws = planner._week_start(week or planner._today().isoformat())
    beoordelen.sync(conn)
    prev = (date.fromisoformat(ws) - timedelta(days=7)).isoformat()
    wanted = [x.strip().lower() for x in (extras or "").split(",") if x.strip()]
    unknown = [x for x in wanted if x not in COMPACT_EXTRAS]

    this_week = _compact_week(conn, ws)
    last_week = _compact_week(conn, prev)
    last_week["kooksessies"] = _compact_sessions(conn, prev)
    weight = _weight_part(conn)
    weight.pop("uitleg")
    out = {
        "formaat": "compact",
        "gegenereerd_op": datetime.now().astimezone().isoformat(timespec="seconds"),
        "vandaag": planner._today().isoformat(),
        "uitleg": COMPACT_UITLEG,
        "week": this_week,
        "vorige_week": last_week,
        "gewicht": {p: {k: v for k, v in w.items() if k not in ("kcal_doel_bijgewerkt", "start_kg", "bmi")}
                    for p, w in weight.items()},
        "kookplan": {"deze_week": _compact_cook_plan(conn, ws), "vorige_week": _compact_cook_plan(conn, prev)},
        "vriezervoorraad": [{k: v for k, v in it.items() if k != "recept_id" and not (
                             (k == "gereserveerd" and not v) or (k == "soort" and v == "gerecht")
                             or (k == "eenheid" and v == "portie"))} for it in _stock_part(conn)],
        "vriezerplan": _compact_freezer_plan(conn, ws),
        "voorkeuren": {k: [{"tekst": p["text"], "wie": p["who"]} for p in v]
                       for k, v in list_preferences(conn).items()},
        "punten": _compact_points(conn, ws),
        "recepten": _compact_recipes(conn),
    }
    out = _clean(out)
    full_parts = {}
    if wanted:
        from app.routers.shopping import export_catalog, export_shopping
        from app.routers.fitness import export_fitness
        from app.routers.freezer_plan import export_part as export_freezer_plan
        from app.routers.cook_plan import export_part as export_cook_plan
        from app.routers.points import build_overview
        makers = {
            "catalogus": lambda: export_catalog(conn),
            "boodschappen": lambda: export_shopping(conn, ws),
            "fitness": lambda: export_fitness(conn, ws),
            "recepten_volledig": lambda: list(_full_recipes(conn).values()),
            "punten": lambda: build_overview(conn, ws, "week"),
            "vriezerplan": lambda: export_freezer_plan(conn, ws),
            "kookplan": lambda: export_cook_plan(conn, ws),
            "kooksessies": lambda: {"week": beoordelen.export_sessions(
                conn, ws, (date.fromisoformat(ws) + timedelta(days=6)).isoformat()),
                "vorige_week": beoordelen.export_sessions(
                conn, prev, (date.fromisoformat(prev) + timedelta(days=6)).isoformat()),
                "uitleg": beoordelen.EXPORT_UITLEG},
            "gewicht": lambda: _weight_part(conn, full=True),
        }
        for x in wanted:
            if x in makers and x not in full_parts:
                full_parts[x] = makers[x]()
        out["volledig"] = full_parts
    if unknown:
        out["waarschuwingen"] = [f"Onbekend in met=: {', '.join(unknown)} (kies uit {', '.join(COMPACT_EXTRAS)})"]
    return out


@router.get("/export")
def export(week: Optional[str] = None, compact: Optional[str] = None, met: Optional[str] = None,
           conn: Connection = Depends(get_db)):
    if compact not in (None, "", "0", "false", "nee"):
        return build_compact_export(conn, week, met)
    return build_export(conn, week)
