"""Opschonen: one-time data work on the real database, always in two steps.

1. GET .../voorstel shows what would change (nothing is written).
2. POST .../uitvoeren does only what was chosen, after a database backup.

* Vriezer-migratie: old stand-in recipes such as "Bami (uit de vriezer)"
  become a freezer stock item. Planned slots from today on point to the item
  (with the real recipe when one with the same name exists), hand-made
  reminders follow, and the stand-in recipe is archived (not deleted), so
  past plans, cook sessions and ratings stay as they are.
* Catalogus: catalog items that are the same ingredient under another name
  (suiker / Zucker / sugar, eieren / ei / Eier, plural forms) are merged via
  the existing aliases (shopping.link_alias). Plus a list of the most used
  products without an AH link, to fill in via /importeren/catalogus.
"""
import re
import unicodedata
from collections import defaultdict
from datetime import date, datetime, timedelta
from sqlite3 import Connection
from typing import Any, Optional

from fastapi import APIRouter, Body, Depends, HTTPException

from app import database, meals
from app.database import get_db

router = APIRouter(prefix="/opschonen", tags=["opschonen"])

FAKE_RE = re.compile(r"\s*[\(\[]?\s*uit\s+(de\s+)?vriezer\s*[\)\]]?\s*$", re.IGNORECASE)


def _norm(t: Optional[str]) -> str:
    return " ".join((t or "").strip().lower().split())


def _plain(t: str) -> str:
    t = unicodedata.normalize("NFKD", t.lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    t = t.replace("ß", "ss")
    return " ".join(re.sub(r"[^a-z ]+", " ", t).split())


# ------------------------------------------------------------------ vriezer

def _fake_recipes(conn: Connection) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM recipes WHERE archived_at IS NULL ORDER BY name COLLATE NOCASE").fetchall()
    return [dict(r) for r in rows if FAKE_RE.search(r["name"] or "") and FAKE_RE.sub("", r["name"]).strip()]


def vriezer_voorstel(conn: Connection) -> dict:
    today = meals.today().isoformat()
    by_name = {}
    for r in conn.execute("SELECT id, name FROM recipes WHERE archived_at IS NULL"):
        if not FAKE_RE.search(r["name"] or ""):
            by_name.setdefault(_norm(r["name"]), r["id"])
    out = []
    for f in _fake_recipes(conn):
        base = FAKE_RE.sub("", f["name"]).strip()
        real_id = by_name.get(_norm(base))
        real = conn.execute("SELECT id, name, kcal_per_portion, protein_per_portion FROM recipes WHERE id = ?",
                            (real_id,)).fetchone() if real_id else None
        existing = None
        if real_id:
            existing = conn.execute(
                """SELECT id, name, portions_remaining FROM freezer_items
                   WHERE recipe_id = ? AND kind = 'gerecht' AND portions_remaining > 0
                   ORDER BY expires_at LIMIT 1""", (real_id,)).fetchone()
        shared = [dict(r) for r in conn.execute(
            """SELECT date, slot, portions_michael, portions_rachel, freezer_item_id FROM plan_slots
               WHERE recipe_id = ? AND date >= ? ORDER BY date, slot""", (f["id"], today))]
        persons = [dict(r) for r in conn.execute(
            """SELECT date, slot, person, portions FROM plan_slot_persons
               WHERE recipe_id = ? AND kind = 'recept' AND date >= ? ORDER BY date, slot""", (f["id"], today))]
        past = conn.execute("SELECT COUNT(*) FROM plan_slots WHERE recipe_id = ? AND date < ?",
                            (f["id"], today)).fetchone()[0]
        planned = sum((s["portions_michael"] or 0) + (s["portions_rachel"] or 0) for s in shared) \
            + sum(p["portions"] or 0 for p in persons)
        reminders = [dict(r) for r in conn.execute(
            """SELECT id, kind, date, time, status, plan_date, plan_slot, auto FROM freezer_reminders
               WHERE deleted = 0 AND (recipe_id = ? OR lower(recipe_name) = lower(?)) ORDER BY date""",
            (f["id"], f["name"]))]
        ratings = conn.execute(
            """SELECT COUNT(*) FROM ratings r JOIN cook_sessions cs ON cs.id = r.cook_session_id
               WHERE cs.recipe_id = ?""", (f["id"],)).fetchone()[0]
        kcal = f["kcal_per_portion"] if f["kcal_per_portion"] is not None else (real["kcal_per_portion"] if real else None)
        prot = f["protein_per_portion"] if f["protein_per_portion"] is not None else (real["protein_per_portion"] if real else None)
        candidates = [{"id": r["id"], "titel": r["name"]} for r in conn.execute(
            "SELECT id, name FROM recipes WHERE archived_at IS NULL AND id != ? AND lower(name) LIKE ? ORDER BY name",
            (f["id"], f"%{_norm(base)}%")) if not FAKE_RE.search(r["name"]) and r["id"] != real_id][:5]
        out.append({
            "recept_id": f["id"], "recept": f["name"], "naam": base,
            "andere_kandidaten": candidates,
            "echt_recept": {"id": real["id"], "titel": real["name"]} if real else None,
            "bestaand_vriezeritem": dict(existing) if existing else None,
            "voorstel_item": None if existing else {
                "naam": base, "soort": "gerecht", "porties": max(planned, 1) if planned else 1,
                "kcal_per_portie": kcal, "eiwit_per_portie": prot, "geschat": True,
                "ingevroren": today, "recept_id": real["id"] if real else None,
            },
            "geplande_vakken": [{"datum": s["date"], "vak": s["slot"], "michael": s["portions_michael"],
                                 "rachel": s["portions_rachel"]} for s in shared],
            "geplande_persoonsvakken": [{"datum": p["date"], "vak": p["slot"], "persoon": p["person"],
                                         "porties": p["portions"]} for p in persons],
            "geplande_porties": planned,
            "vakken_in_het_verleden": past,
            "herinneringen": reminders,
            "beoordelingen": ratings,
            "let_op": ("Hoeveel porties er echt in de vriezer liggen weet de app niet: het voorstel is wat er "
                       "gepland staat. Pas het aan vóór het uitvoeren.") if not existing else None,
        })
    return {"vandaag": today, "recepten": out,
            "uitleg": "Vakken vanaf vandaag gaan naar het vriezeritem; oudere vakken, kooksessies en "
                      "beoordelingen blijven bij het oude recept, dat gearchiveerd wordt (niet verwijderd)."}


def _vriezer_uitvoeren(conn: Connection, keuzes: list[dict]) -> dict:
    from app.routers.freezer_plan import recipe_key, sync_with_planner
    voorstel = {v["recept_id"]: v for v in vriezer_voorstel(conn)["recepten"]}
    errors = []
    todo = []
    for i, k in enumerate(keuzes):
        rid = k.get("recept_id") if isinstance(k, dict) else None
        if rid not in voorstel:
            errors.append(f"Keuze {i + 1}: recept_id {rid} staat niet (meer) in het voorstel")
            continue
        portions = k.get("porties")
        if portions is not None:
            try:
                portions = float(str(portions).replace(",", "."))
            except ValueError:
                errors.append(f"Keuze {i + 1}: porties '{portions}' is geen getal")
                continue
            if portions <= 0 or portions > 100:
                errors.append(f"Keuze {i + 1}: porties moet tussen 0 en 100 liggen")
                continue
        real_override = k.get("echt_recept_id", "")
        if real_override not in ("", None):
            hit = conn.execute("SELECT id, name FROM recipes WHERE id = ?", (real_override,)).fetchone()
            if not hit:
                errors.append(f"Keuze {i + 1}: echt_recept_id {real_override} bestaat niet")
                continue
            voorstel[rid] = {**voorstel[rid], "echt_recept": {"id": hit["id"], "titel": hit["name"]}}
            if voorstel[rid]["voorstel_item"]:
                voorstel[rid]["voorstel_item"] = {**voorstel[rid]["voorstel_item"], "recept_id": hit["id"]}
        elif real_override is None:
            voorstel[rid] = {**voorstel[rid], "echt_recept": None}
        todo.append((voorstel[rid], portions, k.get("ingevroren")))
    if errors or not todo:
        return {"ok": False, "fouten": errors or ["Niets gekozen"], "gedaan": []}

    backup = database.backup_db(conn, "voor-vriezer-migratie")
    now = datetime.now(meals.TZ).strftime("%Y-%m-%d %H:%M:%S")
    done = []
    try:
        for v, portions, frozen in todo:
            real_id = v["echt_recept"]["id"] if v["echt_recept"] else None
            if v["bestaand_vriezeritem"]:
                item_id = v["bestaand_vriezeritem"]["id"]
            else:
                p = v["voorstel_item"]
                qty = portions or p["porties"]
                frozen = frozen or p["ingevroren"]
                try:
                    fdate = date.fromisoformat(str(frozen))
                except ValueError:
                    raise HTTPException(400, f"{v['recept']}: ingevroren '{frozen}' is geen datum")
                expires = (fdate + timedelta(days=91)).isoformat()
                item_id = conn.execute(
                    """INSERT INTO freezer_items (kind, name, recipe_id, portions_total, portions_remaining, unit,
                       kcal_per_portion, protein_per_portion, estimated, frozen_at, expires_at, note)
                       VALUES ('gerecht', ?, ?, ?, ?, 'portie', ?, ?, 1, ?, ?, ?)""",
                    (p["naam"], real_id, qty, qty, p["kcal_per_portie"], p["eiwit_per_portie"],
                     fdate.isoformat(), expires, f"Omgezet uit recept '{v['recept']}'")).lastrowid
            today = meals.today().isoformat()
            n_slots = conn.execute(
                "UPDATE plan_slots SET recipe_id = ?, freezer_item_id = ? WHERE recipe_id = ? AND date >= ?",
                (real_id, item_id, v["recept_id"], today)).rowcount
            n_persons = conn.execute(
                """UPDATE plan_slot_persons SET kind = 'vriezer', recipe_id = NULL, freezer_item_id = ?,
                   updated_at = datetime('now', 'localtime')
                   WHERE recipe_id = ? AND kind = 'recept' AND date >= ?""",
                (item_id, v["recept_id"], today)).rowcount
            # Hand-made reminders that are still planned now name the freezer item.
            n_rem = 0
            new_key = recipe_key(real_id, v["naam"])
            for r in conn.execute(
                    """SELECT * FROM freezer_reminders WHERE status = 'gepland' AND sent_count = 0 AND deleted = 0
                       AND auto = 0 AND (recipe_id = ? OR lower(recipe_name) = lower(?))""",
                    (v["recept_id"], v["recept"])).fetchall():
                clash = conn.execute("SELECT 1 FROM freezer_reminders WHERE kind = ? AND recipe_key = ? AND date = ? AND id != ?",
                                     (r["kind"], new_key, r["date"], r["id"])).fetchone()
                if clash:
                    continue
                text_sql = ", text = replace(text, ?, ?)" if r["text_is_default"] else ""
                args = [real_id, v["naam"], new_key, real_id, item_id, f"naam:{_norm(v['naam'])}"]
                if text_sql:
                    args += [v["recept"], v["naam"]]
                conn.execute(
                    f"""UPDATE freezer_reminders SET recipe_id = ?, recipe_name = ?, recipe_key = ?,
                        link_recipe_id = ?, link_freezer_item_id = ?, link_key = ?,
                        link_status = CASE WHEN plan_date IS NOT NULL THEN 'gekoppeld' ELSE link_status END,
                        updated_at = datetime('now', 'localtime'){text_sql} WHERE id = ?""",
                    (*args, r["id"]))
                n_rem += 1
            conn.execute("UPDATE recipes SET archived_at = ? WHERE id = ?", (now, v["recept_id"]))
            done.append({"recept": v["recept"], "vriezer_id": item_id, "vakken": n_slots,
                         "persoonsvakken": n_persons, "herinneringen": n_rem, "gearchiveerd": True})
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    sync_with_planner(conn)
    return {"ok": True, "fouten": [], "gedaan": done, "backup": backup.name if backup else None}


@router.get("/vriezer/voorstel")
def get_vriezer_voorstel(conn: Connection = Depends(get_db)):
    return vriezer_voorstel(conn)


@router.post("/vriezer/uitvoeren")
def post_vriezer_uitvoeren(payload: Any = Body(...), conn: Connection = Depends(get_db)):
    """{"keuzes": [{"recept_id": 12, "porties": 3, "ingevroren": "2026-11-20"}]}"""
    keuzes = payload.get("keuzes") if isinstance(payload, dict) else None
    if not isinstance(keuzes, list):
        raise HTTPException(400, "Verwacht {\"keuzes\": [...]}")
    return _vriezer_uitvoeren(conn, keuzes)


# ------------------------------------------------------------------ catalogus

# Plain (accent-free, lower case) names that are the same ingredient. The
# first word is the group name; only exact name matches are merged.
SYNONYMS = [
    ["suiker", "zucker", "sugar", "witte suiker", "kristalsuiker", "white sugar"],
    ["ei", "eieren", "eier", "egg", "eggs", "eitje", "eitjes", "ei eren", "eieren m", "eieren l", "eier m", "eier l"],
    ["ui", "uien", "zwiebel", "zwiebeln", "onion", "onions", "gele ui", "gele uien"],
    ["rode ui", "rode uien", "rote zwiebel", "rote zwiebeln", "red onion", "red onions"],
    ["knoflook", "knoflookteen", "knoflookteentje", "knoflookteentjes", "teen knoflook", "teentjes knoflook",
     "teentje knoflook", "knoblauch", "knoblauchzehe", "knoblauchzehen", "garlic", "garlic clove", "garlic cloves"],
    ["zout", "salz", "salt"],
    ["peper", "pfeffer", "pepper"],
    ["zwarte peper", "schwarzer pfeffer", "black pepper"],
    ["boter", "roomboter", "butter"],
    ["bloem", "tarwebloem", "mehl", "weizenmehl", "flour", "all purpose flour"],
    ["melk", "milch", "milk"],
    ["water", "wasser"],
    ["olijfolie", "olivenol", "olive oil"],
    ["honing", "honig", "honey"],
    ["citroen", "citroenen", "zitrone", "zitronen", "lemon", "lemons"],
    ["limoen", "limoenen", "limette", "limetten", "lime", "limes"],
    ["tomaat", "tomaten", "tomate", "tomato", "tomatoes"],
    ["wortel", "wortels", "wortelen", "karotte", "karotten", "mohre", "mohren", "carrot", "carrots"],
    ["aardappel", "aardappelen", "aardappels", "kartoffel", "kartoffeln", "potato", "potatoes"],
    ["paprika", "paprikas", "paprikaschote", "paprikaschoten", "bell pepper"],
    ["rijst", "reis", "rice"],
    ["kipfilet", "kipfilets", "hahnchenbrust", "hahnchenbrustfilet", "chicken breast"],
    ["gehakt", "rundergehakt", "hackfleisch", "rinderhack", "ground beef", "minced meat"],
    ["bakpoeder", "backpulver", "baking powder"],
    ["vanillesuiker", "vanillezucker"],
    ["kaneel", "zimt", "cinnamon"],
    ["havermout", "haferflocken", "oats", "rolled oats"],
]
_SYN = {_plain(name): group[0] for group in SYNONYMS for name in group}


def _canon(name: str) -> str:
    p = _plain(name)
    return _SYN.get(p, p)


def _usage(conn: Connection) -> dict[int, int]:
    from app.shopping import resolve_catalog_id
    counts: dict[int, int] = defaultdict(int)
    cache: dict[str, Optional[int]] = {}
    for r in conn.execute("SELECT name FROM ingredients"):
        n = _norm(r["name"])
        if n not in cache:
            cache[n] = resolve_catalog_id(conn, r["name"])
        if cache[n]:
            counts[cache[n]] += 1
    return counts


def catalogus_voorstel(conn: Connection, top: int = 40) -> dict:
    usage = _usage(conn)
    items = [dict(r) for r in conn.execute("SELECT * FROM ingredient_catalog ORDER BY id")]
    aliases = defaultdict(list)
    for a in conn.execute("SELECT name, catalog_id FROM ingredient_aliases"):
        aliases[a["catalog_id"]].append(a["name"])
    groups: dict[str, list[dict]] = defaultdict(list)
    for it in items:
        groups[_canon(it["name"])].append(it)
    # Plural forms: "tomaten" next to "tomaat" is handled by SYNONYMS; here
    # only the regular endings when the shorter form exists as a group.
    for key in list(groups):
        for suffix in ("en", "s"):
            if key.endswith(suffix) and len(key) > len(suffix) + 2 and key[:-len(suffix)] in groups and key in groups:
                groups[key[:-len(suffix)]].extend(groups.pop(key))
                break
    merge = []
    for key, its in sorted(groups.items()):
        if len(its) < 2:
            continue
        its.sort(key=lambda it: (it["ah_id"] is None, -usage.get(it["id"], 0), len(it["name"]), it["id"]))
        target, rest = its[0], its[1:]
        merge.append({
            "groep": key,
            "doel": {"id": target["id"], "naam": target["name"], "gebruik": usage.get(target["id"], 0),
                     "ah": target["ah_name"], "namen": aliases.get(target["id"], [])},
            "samenvoegen": [{"id": it["id"], "naam": it["name"], "gebruik": usage.get(it["id"], 0),
                             "ah": it["ah_name"], "namen": aliases.get(it["id"], [])} for it in rest],
        })
    merged_away = {s["id"] for g in merge for s in g["samenvoegen"]}
    total_use = defaultdict(int)
    for g in merge:
        total_use[g["doel"]["id"]] = g["doel"]["gebruik"] + sum(s["gebruik"] for s in g["samenvoegen"])
    ah = []
    for it in items:
        if it["ah_id"] or it["id"] in merged_away:
            continue
        n = total_use.get(it["id"]) or usage.get(it["id"], 0)
        if n:
            ah.append({"id": it["id"], "naam": it["name"], "gebruik": n, "meestal_in_huis": bool(it["usually_home"])})
    ah.sort(key=lambda x: (-x["gebruik"], x["naam"].lower()))
    return {
        "samenvoegen": merge,
        "ah_koppelen": ah[:top],
        "uitleg": "Samenvoegen gebruikt de bestaande aliassen: de andere namen wijzen daarna naar het doel-item, "
                  "AH-gegevens van het doel blijven, ontbrekende velden worden aangevuld. AH-koppelen is een "
                  "werklijst (meest gebruikt eerst) voor /importeren/catalogus met ah_id, ah_naam, ah_hoeveelheid, "
                  "ah_eenheid en ah_prijs; daar verandert hier niets aan.",
    }


@router.get("/catalogus/voorstel")
def get_catalogus_voorstel(top: int = 40, conn: Connection = Depends(get_db)):
    return catalogus_voorstel(conn, top)


@router.post("/catalogus/uitvoeren")
def post_catalogus_uitvoeren(payload: Any = Body(...), conn: Connection = Depends(get_db)):
    """{"groepen": [{"doel": 3, "samenvoegen": [17, 42]}]} (ids from the voorstel)."""
    from app.shopping import link_alias
    groepen = payload.get("groepen") if isinstance(payload, dict) else None
    if not isinstance(groepen, list) or not groepen:
        raise HTTPException(400, "Verwacht {\"groepen\": [...]}")
    names = {r["id"]: r["name"] for r in conn.execute("SELECT id, name FROM ingredient_catalog")}
    errors = []
    todo = []
    for i, g in enumerate(groepen):
        if not isinstance(g, dict) or g.get("doel") not in names:
            errors.append(f"Groep {i + 1}: doel bestaat niet")
            continue
        others = g.get("samenvoegen") or []
        bad = [o for o in others if o not in names or o == g["doel"]]
        if bad or not others:
            errors.append(f"Groep {i + 1}: ongeldige ids in 'samenvoegen': {bad or 'leeg'}")
            continue
        todo.append((g["doel"], others))
    seen = [o for _, others in todo for o in others] + [d for d, _ in todo]
    if len(seen) != len(set(seen)):
        errors.append("Een item staat in meer dan één groep")
    if errors:
        return {"ok": False, "fouten": errors, "gedaan": []}
    backup = database.backup_db(conn, "voor-catalogus-opschonen")
    done = []
    try:
        for target, others in todo:
            for o in others:
                link_alias(conn, target, names[o])
            done.append({"doel": names[target], "samengevoegd": [names[o] for o in others]})
        conn.commit()
    except Exception as e:
        conn.rollback()
        return {"ok": False, "fouten": [f"Niets gewijzigd: {e}"], "gedaan": []}
    return {"ok": True, "fouten": [], "gedaan": done, "backup": backup.name if backup else None}
