"""Shopping list (Boodschappen page): turn the planner into a store list.

Pure calculation lives here so it can be tested without HTTP:

* ``recipe_entries``: what to cook in a period, as an exact factor per
  recipe (meals.recipe_needs: planned portions incl. per-person deviations,
  or the kookplan when it cooks more; freezer meals and "elders" are not
  bought) plus side dishes once per slot. No rounding to whole recipes.
* ``build_lines``: sum ingredients per catalog item and unit. Only the same
  unit is summed; kg/g and l/dl/cl/ml are converted. Pieces are rounded up.
  Amounts without a number ("snufje") become a line without a quantity.
* ``compute_lines``: build_lines on the exact sums, minus loose freezer
  ingredients the plan reserves (meals.freezer_allocations), then rounded
  once per line to a sensible unit step (``neat_quantity``).
* ``planned_batches``: the old whole-batch rule (kept for old callers only).
* ``packages_needed`` / ``split_links``: AH package counts and the links.

The ingredient catalog (one row per unique normalized name, plus aliases that
point to it) gives each ingredient a department, a "usually at home" flag and
an optional AH product.
"""
import json
import re
from datetime import date, timedelta
from fractions import Fraction
from math import ceil
from sqlite3 import Connection
from typing import Optional

from app.grocery import _UNITS, _parse_amount

DEFAULT_DEPARTMENTS = [
    "Groente en fruit", "Verse kruiden", "Vlees en vis", "Vega en tofu", "Zuivel en eieren", "Kaas",
    "Vleeswaren en spreads", "Brood en ontbijt", "Pasta rijst en granen", "Conserven en sauzen",
    "Kruiden en specerijen", "Olie azijn en bakken", "Snacks en noten", "Diepvries", "Dranken",
    "Huishouden", "Overig",
]

AH_LINK_BASE = "https://www.ah.nl/mijnlijst/add-multiple"
AH_MAX_PER_LINK = 80

# Units allowed for an AH package size, mapped to (canonical unit, factor).
PACK_UNITS = {
    "g": ("g", 1), "gram": ("g", 1), "kg": ("g", 1000), "kilo": ("g", 1000),
    "ml": ("ml", 1), "cl": ("ml", 10), "dl": ("ml", 100), "l": ("ml", 1000), "liter": ("ml", 1000),
    "stuks": ("", 1), "stuk": ("", 1), "st": ("", 1), "per stuk": ("", 1), "": ("", 1),
    "el": ("el", 1), "tl": ("tl", 1), "teen": ("teen", 1),
}

# ------------------------------------------------------------------ names

def norm_name(text: Optional[str]) -> str:
    """Catalog key: lower case, surrounding spaces removed, inner spaces collapsed."""
    return re.sub(r"\s+", " ", (text or "").strip().lower())


# Department guess by keyword. The longest matching keyword wins (so
# "paprikapoeder" beats "paprika", "pindakaas" beats "kaas"); keywords of 3
# letters or fewer must match as a whole word ("ui" does not match "fruit").
DEPARTMENT_KEYWORDS: dict[str, list[str]] = {
    "Groente en fruit": [
        "ui", "uien", "rode ui", "sjalot", "sjalotten", "knoflook", "prei", "wortel", "wortels", "winterpeen",
        "paprika", "tomaat", "tomaten", "cherrytomaten", "snoeptomaten", "komkommer", "courgette", "aubergine",
        "broccoli", "bloemkool", "spinazie", "sla", "ijsbergsla", "rucola", "veldsla", "andijvie", "boerenkool",
        "spitskool", "rode kool", "witte kool", "savooiekool", "paksoi", "champignon", "champignons",
        "paddenstoelen", "aardappel", "aardappelen", "krieltjes", "zoete aardappel", "pompoen", "biet", "bietjes",
        "selderij", "bleekselderij", "knolselderij", "venkel", "asperge", "asperges", "sperziebonen", "snijbonen",
        "peultjes", "avocado", "citroen", "limoen", "sinaasappel", "appel", "appels", "peer", "banaan", "bananen",
        "aardbeien", "frambozen", "blauwe bessen", "bessen", "mango", "ananas", "druiven", "kiwi", "meloen",
        "gember", "rode peper", "chilipeper", "spaanse peper", "lente-ui", "lente ui", "bosui", "radijs",
        "taugé", "tauge", "groente", "groenten", "salade", "spruitjes", "granaatappel", "mais kolf",
    ],
    "Verse kruiden": [
        "peterselie", "koriander", "basilicum", "munt", "bieslook", "dille", "kervel", "dragon",
        "verse kruiden", "verse tijm", "verse rozemarijn", "citroengras",
    ],
    "Vlees en vis": [
        "kip", "kipfilet", "kipdij", "kipdijfilet", "kippendij", "kippenbouten", "drumsticks", "gehakt",
        "rundergehakt", "half-om-half", "rund", "rundvlees", "biefstuk", "entrecote", "varkensvlees",
        "varkenshaas", "speklappen", "spek", "spekjes", "bacon", "hamblokjes", "rookworst", "worst", "worstjes",
        "chorizo", "lamsvlees", "lam", "kalkoen", "zalm", "zalmfilet", "kabeljauw", "koolvis", "tonijn", "vis",
        "visfilet", "pangasius", "tilapia", "makreel", "hamburger", "hamburgers", "shoarma", "gyros", "slavink",
        "schnitzel", "vlees", "stoofvlees", "sucadelappen", "draadjesvlees", "procureur", "ribs", "pulled pork",
    ],
    "Vega en tofu": [
        "tofu", "tempeh", "seitan", "vegetarisch", "vegetarische", "vega", "falafel", "vegaburger",
        "vegetarisch gehakt", "quorn", "plantaardig", "plantaardige", "vegakip",
    ],
    "Zuivel en eieren": [
        "melk", "halfvolle melk", "volle melk", "karnemelk", "yoghurt", "griekse yoghurt", "kwark", "skyr",
        "room", "slagroom", "kookroom", "crème fraîche", "creme fraiche", "zure room", "boter", "roomboter",
        "ei", "eieren", "eidooier", "mascarpone", "vla", "havermelk", "sojamelk", "amandelmelk",
    ],
    "Kaas": [
        "kaas", "geraspte kaas", "parmezaan", "parmezaanse kaas", "parmigiano", "pecorino", "mozzarella", "feta",
        "geitenkaas", "cheddar", "gouda", "brie", "camembert", "halloumi", "ricotta", "roomkaas", "philadelphia",
        "cottage cheese", "hüttenkäse", "huttenkase", "burrata", "gorgonzola",
    ],
    "Vleeswaren en spreads": [
        "ham", "beenham", "salami", "rookvlees", "filet americain", "kipfilet beleg", "hummus", "pindakaas",
        "jam", "hagelslag", "smeerkaas", "beleg", "chocopasta", "notenpasta", "pesto spread",
    ],
    "Brood en ontbijt": [
        "brood", "volkorenbrood", "stokbrood", "ciabatta", "wrap", "wraps", "tortilla", "tortilla's", "pita",
        "pitabroodjes", "naan", "bolletjes", "broodjes", "croissant", "beschuit", "crackers", "knäckebröd",
        "rijstwafels", "havermout", "muesli", "granola", "cornflakes", "ontbijtkoek", "hamburgerbroodjes",
    ],
    "Pasta rijst en granen": [
        "pasta", "spaghetti", "penne", "macaroni", "fusilli", "farfalle", "tagliatelle", "linguine", "lasagne",
        "lasagnebladen", "noedels", "mie", "mienestjes", "rijstnoedels", "udon", "rijst", "basmatirijst",
        "zilvervliesrijst", "jasmijnrijst", "risottorijst", "sushirijst", "couscous", "bulgur", "quinoa",
        "parelgort", "orzo", "gnocchi", "tortellini", "ravioli",
    ],
    "Conserven en sauzen": [
        "blik", "gepelde tomaten", "tomatenblokjes", "passata", "tomatenpuree", "kokosmelk", "bonen",
        "kidneybonen", "zwarte bonen", "witte bonen", "bruine bonen", "kikkererwten", "linzen", "mais",
        "sojasaus", "ketjap", "sambal", "ketchup", "mayonaise", "mosterd", "pesto", "currypasta", "curry pasta",
        "sriracha", "worcestershiresaus", "bouillon", "bouillonblokje", "bouillonblokjes", "fond", "saus",
        "tomatensaus", "pastasaus", "teriyakisaus", "teriyaki", "oestersaus", "vissaus", "hoisinsaus", "tahin",
        "tahini", "pindasaus", "augurk", "augurken", "kappertjes", "olijven", "zongedroogde tomaten",
        "rijstazijn", "sweet chili", "chilisaus", "salsa",
    ],
    "Kruiden en specerijen": [
        "zout", "zeezout", "peper", "zwarte peper", "paprikapoeder", "gerookt paprikapoeder", "kerriepoeder",
        "kerrie", "komijn", "komijnzaad", "kurkuma", "kaneel", "nootmuskaat", "oregano", "tijm", "laurier",
        "laurierblad", "laurierblaadjes", "chilivlokken", "chilipoeder", "cayennepeper", "gemberpoeder",
        "knoflookpoeder", "uienpoeder", "garam masala", "ras el hanout", "specerijen", "kruidenmix",
        "italiaanse kruiden", "provençaalse kruiden", "provencaalse kruiden", "gyroskruiden", "tacokruiden",
        "kipkruiden", "vanille", "saffraan", "steranijs", "kardemom", "korianderzaad", "venkelzaad",
        "kruidnagel", "piment", "rozemarijn", "salie", "gedroogde kruiden",
    ],
    "Olie azijn en bakken": [
        "olie", "olijfolie", "zonnebloemolie", "sesamolie", "kokosolie", "arachideolie", "bakolie", "azijn",
        "balsamico", "balsamicoazijn", "wijnazijn", "appelazijn", "bloem", "tarwebloem", "meel", "bakmeel",
        "zelfrijzend bakmeel", "bakpoeder", "baking soda", "gist", "suiker", "basterdsuiker", "poedersuiker",
        "rietsuiker", "vanillesuiker", "honing", "ahornsiroop", "siroop", "maizena", "maïzena", "cacao",
        "cacaopoeder", "chocolade", "pure chocolade", "paneermeel", "panko", "bakspray", "agave",
    ],
    "Snacks en noten": [
        "noten", "walnoten", "cashewnoten", "amandelen", "pinda", "pinda's", "pindas", "hazelnoten",
        "pecannoten", "pijnboompitten", "zonnebloempitten", "pompoenpitten", "chips", "tortillachips",
        "tortilla chips", "nachos", "rozijnen", "cranberries", "dadels", "koekjes", "popcorn", "sesamzaad",
        "chiazaad", "lijnzaad", "studentenhaver", "gedroogde abrikozen",
    ],
    "Diepvries": [
        "diepvries", "bevroren", "doperwten", "erwten", "erwtjes", "edamame", "ijs", "bladerdeeg",
        "diepvriesgroente", "wokgroente diepvries",
    ],
    "Dranken": [
        "wijn", "witte wijn", "rode wijn", "bier", "sap", "sinaasappelsap", "appelsap", "water", "bruiswater",
        "spa", "cola", "frisdrank", "koffie", "thee", "limonade", "kokoswater",
    ],
    "Huishouden": [
        "wc-papier", "wc papier", "toiletpapier", "keukenpapier", "afwasmiddel", "wasmiddel",
        "vaatwastabletten", "aluminiumfolie", "bakpapier", "vershoudfolie", "vuilniszakken",
        "diepvrieszakjes", "schoonmaakmiddel", "allesreiniger", "handzeep", "zeep", "tandpasta", "shampoo",
        "sponsjes", "theedoek",
    ],
    "Overig": [],
}

# Herbs that are fresh by default, but dried when the name says so.
_DRIED_MARKERS = ("gedroogd", "gemalen")

# Guess "usually at home" for these (plus everything in Kruiden en specerijen).
USUALLY_HOME_KEYWORDS = [
    "zout", "zeezout", "peper", "zwarte peper", "water", "olie", "olijfolie", "zonnebloemolie", "bakolie",
    "azijn", "suiker", "bloem", "bakpoeder", "kraanwater", "heet water", "koud water",
]


def _kw_hit(name: str, kw: str) -> bool:
    if len(kw) <= 3:
        return re.search(rf"(?<![\wà-ÿ]){re.escape(kw)}(?![\wà-ÿ])", name) is not None
    return kw in name


def guess_department(name: str) -> Optional[str]:
    """Best guess for a department name, or None when nothing matches."""
    n = norm_name(name)
    if not n:
        return None
    if any(m in n for m in _DRIED_MARKERS) and any(
        _kw_hit(n, kw) for kw in DEPARTMENT_KEYWORDS["Verse kruiden"] + ["tijm", "rozemarijn", "oregano", "salie"]
    ):
        return "Kruiden en specerijen"
    best, best_len = None, 0
    for dept in DEFAULT_DEPARTMENTS:
        for kw in DEPARTMENT_KEYWORDS.get(dept, []):
            if len(kw) > best_len and _kw_hit(n, kw):
                best, best_len = dept, len(kw)
    return best


def guess_usually_home(name: str, department: Optional[str]) -> bool:
    n = norm_name(name)
    if department == "Kruiden en specerijen":
        return True
    if n in USUALLY_HOME_KEYWORDS:
        return True
    # "olijfolie extra vierge", "witte wijnazijn": the item itself is a staple
    return any(n.endswith(" " + kw) or n.startswith(kw + " ") for kw in ("olie", "olijfolie", "zout", "azijn", "peper"))


# ------------------------------------------------------------------ catalog

def department_ids(conn: Connection) -> dict[str, int]:
    return {r["name"].lower(): r["id"] for r in conn.execute("SELECT id, name FROM shop_departments")}


def resolve_catalog_id(conn: Connection, name: str) -> Optional[int]:
    """Catalog item for a name: its own row, or the item an alias points to."""
    n = norm_name(name)
    row = conn.execute("SELECT id FROM ingredient_catalog WHERE norm_name = ?", (n,)).fetchone()
    if row:
        return row[0]
    row = conn.execute("SELECT catalog_id FROM ingredient_aliases WHERE norm_name = ?", (n,)).fetchone()
    return row[0] if row else None


def create_catalog_item(conn: Connection, name: str, guess=True) -> int:
    n = norm_name(name)
    dept_id, home = None, 0
    if guess:
        dept = guess_department(n)
        if dept:
            dept_id = department_ids(conn).get(dept.lower())
        home = 1 if guess_usually_home(n, dept) else 0
    return conn.execute(
        """INSERT INTO ingredient_catalog (name, norm_name, department_id, department_guessed, usually_home)
           VALUES (?,?,?,?,?)""",
        (re.sub(r"\s+", " ", name.strip()), n, dept_id, 1 if dept_id else 0, home),
    ).lastrowid


def sync_catalog(conn: Connection) -> int:
    """Add a catalog item (with a guessed department) for every ingredient
    name that has neither its own item nor an alias. Returns how many."""
    known = {r[0] for r in conn.execute("SELECT norm_name FROM ingredient_catalog")}
    known |= {r[0] for r in conn.execute("SELECT norm_name FROM ingredient_aliases")}
    added = 0
    for r in conn.execute("SELECT name FROM ingredients ORDER BY id").fetchall():
        n = norm_name(r[0])
        if n and n not in known:
            create_catalog_item(conn, r[0])
            known.add(n)
            added += 1
    return added


def link_alias(conn: Connection, catalog_id: int, name: str) -> dict:
    """Make `name` point to catalog item `catalog_id`. If `name` had its own
    item, that item is merged into the target: its aliases move along, list
    lines move along (and duplicate lines are summed), and its AH/department
    data is only used to fill fields the target is missing."""
    n = norm_name(name)
    target = conn.execute("SELECT * FROM ingredient_catalog WHERE id = ?", (catalog_id,)).fetchone()
    if target is None:
        raise ValueError("Catalogus-item bestaat niet")
    if not n:
        raise ValueError("Naam ontbreekt")
    if n == target["norm_name"]:
        raise ValueError("Dat is de naam van dit item zelf")
    existing_alias = conn.execute("SELECT catalog_id FROM ingredient_aliases WHERE norm_name = ?", (n,)).fetchone()
    if existing_alias and existing_alias[0] == catalog_id:
        return {"merged": False}
    own = conn.execute("SELECT * FROM ingredient_catalog WHERE norm_name = ?", (n,)).fetchone()
    merged = False
    if own is not None:
        merged = True
        fill = {}
        for col in ("department_id", "ah_id", "ah_name", "ah_amount", "ah_unit", "ah_price", "ah_price_updated_at"):
            if target[col] is None and own[col] is not None:
                fill[col] = own[col]
        if "ah_id" in fill:  # take the whole AH link, not half of it
            for col in ("ah_name", "ah_amount", "ah_unit", "ah_price", "ah_price_updated_at"):
                fill[col] = own[col]
        if "department_id" in fill:
            fill["department_guessed"] = own["department_guessed"]
        if fill:
            sets = ", ".join(f"{k} = ?" for k in fill)
            conn.execute(f"UPDATE ingredient_catalog SET {sets}, updated_at = datetime('now') WHERE id = ?",
                         (*fill.values(), catalog_id))
        conn.execute("UPDATE ingredient_aliases SET catalog_id = ? WHERE catalog_id = ?", (catalog_id, own["id"]))
        conn.execute("UPDATE shopping_lines SET catalog_id = ? WHERE catalog_id = ?", (catalog_id, own["id"]))
        conn.execute("DELETE FROM ingredient_catalog WHERE id = ?", (own["id"],))
        _merge_duplicate_lines(conn, catalog_id)
    conn.execute(
        "INSERT INTO ingredient_aliases (norm_name, name, catalog_id) VALUES (?,?,?) "
        "ON CONFLICT(norm_name) DO UPDATE SET catalog_id = excluded.catalog_id",
        (n, re.sub(r"\s+", " ", name.strip()), catalog_id),
    )
    return {"merged": merged}


def _merge_duplicate_lines(conn: Connection, catalog_id: int) -> None:
    rows = conn.execute(
        """SELECT * FROM shopping_lines WHERE kind = 'recept' AND catalog_id = ?
           ORDER BY list_id, id""", (catalog_id,)
    ).fetchall()
    seen: dict[tuple, dict] = {}
    for r in rows:
        key = (r["list_id"], r["unit"])
        if key not in seen:
            seen[key] = dict(r)
            continue
        keep = seen[key]
        qty = None if keep["quantity"] is None and r["quantity"] is None else (keep["quantity"] or 0) + (r["quantity"] or 0)
        recipes = list(dict.fromkeys(json.loads(keep["recipes_json"]) + json.loads(r["recipes_json"])))
        checked = 1 if keep["checked"] and r["checked"] else 0
        needed = 1 if keep["needed"] or r["needed"] else 0
        ff = None if not keep["from_freezer"] and not r["from_freezer"] else \
            (keep["from_freezer"] or 0) + (r["from_freezer"] or 0)
        # Manual values: "nodig" adds up (the other line's computed quantity
        # when it had none), "al in huis" adds up.
        manual = have = at = None
        if any(x[k] is not None for x in (keep, r) for k in ("manual_quantity", "have_quantity")):
            if keep["manual_quantity"] is not None or r["manual_quantity"] is not None:
                manual = sum((x["manual_quantity"] if x["manual_quantity"] is not None else (x["quantity"] or 0))
                             for x in (keep, r))
            if keep["have_quantity"] is not None or r["have_quantity"] is not None:
                have = (keep["have_quantity"] or 0) + (r["have_quantity"] or 0)
            at = qty
        conn.execute(
            """UPDATE shopping_lines SET quantity = ?, recipes_json = ?, checked = ?, needed = ?, from_freezer = ?,
               manual_quantity = ?, have_quantity = ?, computed_at_manual = ? WHERE id = ?""",
            (qty, json.dumps(recipes), checked, needed, ff, manual, have, at, keep["id"]),
        )
        keep.update(quantity=qty, recipes_json=json.dumps(recipes), checked=checked, needed=needed,
                    from_freezer=ff, manual_quantity=manual, have_quantity=have, computed_at_manual=at)
        conn.execute("DELETE FROM shopping_lines WHERE id = ?", (r["id"],))


# ------------------------------------------------------------------ period

def default_week(today: date) -> tuple[str, str]:
    """The Sunday..Saturday week running now; on Saturday the next one."""
    start = today - timedelta(days=(today.weekday() + 1) % 7)
    if today.weekday() == 5:  # Saturday: shopping for the coming week
        start += timedelta(days=7)
    return start.isoformat(), (start + timedelta(days=6)).isoformat()


# ------------------------------------------------------------------ quantities

def planned_batches(conn: Connection, start: str, end: str) -> dict[int, int]:
    """recipe_id -> number of whole batches for the period (old rule, rounded
    up to whole recipes). The shopping list no longer uses this (see
    recipe_entries); kept for old callers."""
    plan_rows = conn.execute(
        """SELECT ps.recipe_id, ps.portions_michael, ps.portions_rachel, r.portions
           FROM plan_slots ps JOIN recipes r ON r.id = ps.recipe_id
           WHERE ps.date BETWEEN ? AND ? AND ps.freezer_item_id IS NULL""",
        (start, end),
    ).fetchall()
    side_rows = conn.execute(
        """SELECT s.recipe_id FROM plan_slot_sides s
           LEFT JOIN plan_slots ps ON ps.date = s.date AND ps.slot = s.slot
           WHERE s.date BETWEEN ? AND ? AND ps.freezer_item_id IS NULL""",
        (start, end),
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
    return {rid: n for rid, n in counts.items() if n > 0}


def _parse_qty(text: Optional[str]) -> Optional[Fraction]:
    """Like grocery._parse_amount, but a range "2-3" counts as its upper end."""
    s = (text or "").strip()
    m = re.fullmatch(r"([\d.,/½¼¾⅓⅔ ]+)\s*(?:-|–|tot)\s*([\d.,/½¼¾⅓⅔ ]+)", s)
    if m:
        return _parse_amount(m.group(2))
    return _parse_amount(s)


def split_unit(unit: Optional[str]) -> tuple[str, int]:
    """Recipe unit -> (canonical unit, factor). Unknown units stay as typed
    (lower case), so "blik" only adds up with "blik"."""
    u = norm_name(unit)
    known = _UNITS.get(u)
    if known:
        return known
    return u, 1


def build_lines(entries: list[tuple[str, int, list[dict]]], resolve, exact: bool = False) -> list[dict]:
    """entries: (recipe_name, batches, ingredient rows with name/amount/unit).
    batches may be a Fraction. resolve(name) -> catalog_id.

    Returns lines {catalog_id, unit, quantity, recipes}: one per catalog item
    and unit. unit '' means pieces (rounded up), unit None means no number
    (only kept when the item has no line with a number). exact=True leaves
    every quantity as an unrounded Fraction (compute_lines rounds later)."""
    sums: dict[tuple[int, str], dict] = {}
    no_number: dict[int, dict] = {}
    for recipe_name, batches, ingredients in entries:
        for ing in ingredients:
            if not norm_name(ing.get("name")):
                continue
            cid = resolve(ing["name"])
            amount = _parse_qty(ing.get("amount"))
            if amount is None:
                line = no_number.setdefault(cid, {"catalog_id": cid, "unit": None, "quantity": None, "recipes": []})
                if recipe_name not in line["recipes"]:
                    line["recipes"].append(recipe_name)
                continue
            unit, factor = split_unit(ing.get("unit"))
            line = sums.setdefault((cid, unit), {"catalog_id": cid, "unit": unit, "quantity": Fraction(0), "recipes": []})
            line["quantity"] += amount * factor * batches
            if recipe_name not in line["recipes"]:
                line["recipes"].append(recipe_name)
    out = []
    with_number = {cid for cid, _ in sums}
    for line in sums.values():
        q = line["quantity"]
        if exact:
            out.append(line)
            continue
        if line["unit"] == "":
            q = Fraction(ceil(q))
        line["quantity"] = float(q)
        out.append(line)
    for cid, line in no_number.items():
        if cid in with_number:
            # "200 g" and "snufje" of the same thing: the number covers it,
            # but keep the recipe name visible on the numbered line.
            for l in out:
                if l["catalog_id"] == cid:
                    l["recipes"] = list(dict.fromkeys(l["recipes"] + line["recipes"]))
                    break
            continue
        out.append(line)
    return out


def neat_quantity(q, unit: Optional[str]) -> Optional[float]:
    """Round a summed need up once, to a step that fits the unit, so the list
    never asks for a whole extra recipe:

    * g / ml: whole below 10, steps of 5 below 100, 10 below 1000, 25 from
      1000 (62 g becomes 65 g, 425 g becomes 430 g, 1062,5 g becomes 1075 g)
    * el / tl: halves (1,1 el becomes 1,5 el)
    * pieces ('') and every other unit (teen, blik, zakje): whole, up
      (2,1 eieren become 3)
    unit None (no number) stays None; 0 or less becomes 0."""
    if q is None or unit is None:
        return None if q is None else float(q)
    q = float(q)
    if q <= 1e-9:
        return 0.0
    if unit in ("g", "ml"):
        step = 1 if q < 10 else 5 if q < 100 else 10 if q < 1000 else 25
    elif unit in ("el", "tl"):
        step = 0.5
    else:
        step = 1
    return round(ceil(q / step - 1e-9) * step, 6)


def recipe_entries(conn: Connection, start: str, end: str) -> list[tuple[str, Fraction, list[dict]]]:
    """(recipe name, exact factor, ingredient rows) for everything to cook in
    the period. Main dishes from meals.recipe_needs (exact portions / yield,
    per-person deviations included, freezer meals and eating elsewhere not,
    kookplan when it cooks more). Side dishes keep the old rule: once per
    slot, skipped when the slot's shared dish comes from the freezer or
    nobody eats the shared dish any more."""
    from app import meals

    factors: dict[int, Fraction] = {rid: n["factor"] for rid, n in meals.recipe_needs(conn, start, end).items()}
    for s in conn.execute(
        """SELECT s.recipe_id, ps.recipe_id AS main_id, ps.freezer_item_id, ps.portions_michael, ps.portions_rachel,
                  ps.date AS ps_date
           FROM plan_slot_sides s
           LEFT JOIN plan_slots ps ON ps.date = s.date AND ps.slot = s.slot
           WHERE s.date BETWEEN ? AND ?""", (start, end)):
        if s["ps_date"] is not None:
            if s["freezer_item_id"] is not None:
                continue
            if s["main_id"] is not None and (s["portions_michael"] or 0) + (s["portions_rachel"] or 0) <= 0:
                continue
        factors[s["recipe_id"]] = factors.get(s["recipe_id"], Fraction(0)) + 1
    entries = []
    for rid, factor in factors.items():
        if factor <= 0:
            continue
        recipe = conn.execute("SELECT name FROM recipes WHERE id = ?", (rid,)).fetchone()
        if not recipe:
            continue
        ings = [dict(i) for i in conn.execute(
            "SELECT name, amount, unit FROM ingredients WHERE recipe_id = ? ORDER BY sort_order", (rid,))]
        entries.append((recipe["name"], factor, ings))
    return entries


def freezer_cover(conn: Connection, start: str, end: str) -> dict[tuple[int, str], float]:
    """(catalog_id, recipe unit) -> amount of loose freezer ingredients used for
    planned recipes in the period: what the plan reserves (meals.freezer_allocations,
    FIFO week by week from today or the period start if that is earlier) plus
    what was already booked out for days in the period. Stock is never changed here."""
    from app import meals

    frm = min(start, meals.today().isoformat())
    out: dict[tuple[int, str], float] = {}
    for a in meals.freezer_allocations(conn, frm):
        if a["kind"] != "ingredient" or not a.get("catalog_id") or not (start <= a["date"] <= end):
            continue
        unit = meals.FREEZER_TO_RECIPE_UNIT.get(a["unit"])
        if unit is None:
            continue
        key = (a["catalog_id"], unit)
        out[key] = out.get(key, 0.0) + a["amount"]
    for r in conn.execute(
        """SELECT fi.catalog_id, u.unit, SUM(u.amount) AS amount FROM freezer_usage u
           JOIN freezer_items fi ON fi.id = u.item_id
           WHERE u.usage_key LIKE 'i:%' AND fi.catalog_id IS NOT NULL AND u.date BETWEEN ? AND ?
           GROUP BY fi.catalog_id, u.unit""", (start, end)):
        unit = meals.FREEZER_TO_RECIPE_UNIT.get(r["unit"])
        if unit is None:
            continue
        key = (r["catalog_id"], unit)
        out[key] = out.get(key, 0.0) + r["amount"]
    return out


def compute_lines(conn: Connection, start: str, end: str) -> list[dict]:
    """Lines for a period straight from the planner (nothing is stored).

    {catalog_id, unit, quantity, from_freezer, recipes}: quantity is what to
    buy (exact need minus freezer stock, then neat_quantity), from_freezer the
    amount taken from loose freezer stock (None when nothing)."""
    sync_catalog(conn)
    entries = recipe_entries(conn, start, end)
    cache: dict[str, int] = {}

    def resolve(name):
        n = norm_name(name)
        if n not in cache:
            cache[n] = resolve_catalog_id(conn, name) or create_catalog_item(conn, name)
        return cache[n]

    lines = build_lines(entries, resolve, exact=True)
    cover = freezer_cover(conn, start, end) if any(l["unit"] is not None for l in lines) else {}
    for line in lines:
        line["from_freezer"] = None
        if line["unit"] is None:
            continue
        need = float(line["quantity"])
        have = min(cover.get((line["catalog_id"], line["unit"]), 0.0), need)
        if have > 1e-9:
            line["from_freezer"] = round(have, 2)
            need = 0.0 if need - have < 1e-6 else need - have
        line["quantity"] = neat_quantity(need, line["unit"])
    return lines


# ------------------------------------------------------------------ formatting

def fmt_number(x: float) -> str:
    if abs(x - round(x)) < 1e-9:
        return str(int(round(x)))
    return f"{x:.2f}".rstrip("0").rstrip(".").replace(".", ",")


def fmt_quantity(quantity: Optional[float], unit: Optional[str]) -> str:
    if quantity is None or unit is None:
        return ""
    if unit == "g" and quantity >= 1000:
        return f"{fmt_number(quantity / 1000)} kg"
    if unit == "ml" and quantity >= 1000:
        return f"{fmt_number(quantity / 1000)} l"
    return f"{fmt_number(quantity)} {unit}".strip()


# ------------------------------------------------------------------ AH

def pack_unit(unit: Optional[str]) -> Optional[tuple[str, int]]:
    return PACK_UNITS.get(norm_name(unit)) if unit is not None else None


def packages_needed(lines: list[dict], ah_amount: Optional[float], ah_unit: Optional[str]) -> dict:
    """How many AH packages cover these lines of one catalog item.

    Lines whose unit matches the package (or converts: kg/g, l/ml) are summed
    and divided by the package size, rounded up. A line that does not fit
    (another unit, or no number) still needs the product, so it counts as at
    least 1 package. Returns {aantal, exact} where exact is False when that
    "at least 1" fallback was used."""
    pu = pack_unit(ah_unit)
    size = (ah_amount or 0) * (pu[1] if pu else 1)
    need, fits, misfit = 0.0, False, False
    for l in lines:
        if pu and size > 0 and l["unit"] is not None and l["quantity"] is not None and l["unit"] == pu[0]:
            need += l["quantity"]
            fits = True
        else:
            misfit = True
    count = ceil(need / size - 1e-9) if fits and need > 0 else 0
    if misfit or count == 0:
        count = max(count, 1)
    return {"aantal": count, "exact": not misfit}


def split_links(pairs: list[tuple[int, int]], max_per_link: int = AH_MAX_PER_LINK) -> list[str]:
    """[(ah_id, aantal)] -> AH links, split evenly once over max_per_link."""
    if not pairs:
        return []
    n_links = ceil(len(pairs) / max_per_link)
    per = ceil(len(pairs) / n_links)
    links = []
    for i in range(0, len(pairs), per):
        chunk = pairs[i:i + per]
        links.append(AH_LINK_BASE + "?" + "&".join(f"p={pid}:{cnt}" for pid, cnt in chunk))
    return links
