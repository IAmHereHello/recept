"""Boodschappen: the stored shopping list per period, the ingredient catalog,
the departments, the AH links, the catalog import and the export parts.

The list lives on the server so Michael and Rachel see the same list and
ticks on their own phones. Every change is a plain "set this value" with no
merge logic, so the last change wins.
"""
import json
from datetime import date, datetime
from sqlite3 import Connection
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app import shopping as S
from app.database import get_db
from app.routers import planner

router = APIRouter(prefix="/shopping", tags=["shopping"])

MAX_PERIOD_DAYS = 31


# ------------------------------------------------------------------ helpers

def _iso(value: str, label: str) -> str:
    try:
        return date.fromisoformat(value).isoformat()
    except (TypeError, ValueError):
        raise HTTPException(400, f"Ongeldige datum voor {label}: {value!r} (gebruik JJJJ-MM-DD)")


def resolve_period(van: Optional[str], tot: Optional[str]) -> tuple[str, str]:
    if not van and not tot:
        return S.default_week(planner._today())
    if not van or not tot:
        raise HTTPException(400, "Geef zowel 'van' als 'tot' op, of geen van beide")
    start, end = _iso(van, "van"), _iso(tot, "tot")
    if end < start:
        raise HTTPException(400, "'tot' ligt voor 'van'")
    if (date.fromisoformat(end) - date.fromisoformat(start)).days >= MAX_PERIOD_DAYS:
        raise HTTPException(400, f"Kies een periode van hoogstens {MAX_PERIOD_DAYS} dagen")
    return start, end


def _departments(conn: Connection) -> list[dict]:
    return [{"id": r["id"], "naam": r["name"], "volgorde": r["sort_order"]}
            for r in conn.execute("SELECT * FROM shop_departments ORDER BY sort_order, id")]


def _catalog_rows(conn: Connection) -> dict[int, dict]:
    return {r["id"]: dict(r) for r in conn.execute(
        """SELECT c.*, d.name AS department_name FROM ingredient_catalog c
           LEFT JOIN shop_departments d ON d.id = c.department_id""")}


def _ah_of(c: Optional[dict]) -> Optional[dict]:
    if not c or c.get("ah_id") is None:
        return None
    return {"id": c["ah_id"], "naam": c["ah_name"], "hoeveelheid": c["ah_amount"], "eenheid": c["ah_unit"],
            "prijs": c["ah_price"]}


def _store_lines(conn: Connection, list_id: int, start: str, end: str) -> None:
    """(Re)build the planner lines of a list. Ticks and "needed" marks are
    kept per catalog item + unit; typed-in lines are not touched. Manual
    quantities ("nodig", "al in huis") and the computed quantity at the time
    of that change are kept per catalog item + same unit, so the list can
    show when the calculation changed since (berekend_gewijzigd)."""
    old, manual = {}, {}
    for r in conn.execute(
            """SELECT catalog_id, unit, checked, needed, updated_at, manual_quantity, have_quantity, computed_at_manual
               FROM shopping_lines WHERE list_id = ? AND kind = 'recept'""", (list_id,)):
        old[(r["catalog_id"], r["unit"])] = (r["checked"], r["needed"], r["updated_at"])
        if r["manual_quantity"] is not None or r["have_quantity"] is not None:
            manual[(r["catalog_id"], r["unit"])] = (r["manual_quantity"], r["have_quantity"], r["computed_at_manual"])
    # The same item may already be ticked under a numbered unit; a line that
    # moves from "snufje" to "1 tl" keeps its tick too.
    old_by_item = {}
    for (cid, _unit), v in old.items():
        old_by_item.setdefault(cid, v)
    conn.execute("DELETE FROM shopping_lines WHERE list_id = ? AND kind = 'recept'", (list_id,))
    for line in S.compute_lines(conn, start, end):
        key = (line["catalog_id"], line["unit"])
        checked, needed, updated = old.get(key) or old_by_item.get(line["catalog_id"]) or (0, 0, None)
        man, have, at = manual.get(key) if line["unit"] is not None and key in manual else (None, None, None)
        conn.execute(
            """INSERT INTO shopping_lines (list_id, kind, catalog_id, unit, quantity, recipes_json, checked, needed,
                                           updated_at, manual_quantity, have_quantity, computed_at_manual, from_freezer)
               VALUES (?, 'recept', ?, ?, ?, ?, ?, ?, COALESCE(?, datetime('now')), ?, ?, ?, ?)""",
            (list_id, line["catalog_id"], line["unit"], line["quantity"], json.dumps(line["recipes"]),
             checked, needed, updated, man, have, at, line.get("from_freezer")),
        )
    conn.execute("UPDATE shopping_lists SET generated_at = datetime('now') WHERE id = ?", (list_id,))


def get_or_create_list(conn: Connection, start: str, end: str) -> int:
    row = conn.execute("SELECT id FROM shopping_lists WHERE start_date = ? AND end_date = ?", (start, end)).fetchone()
    if row:
        return row["id"]
    list_id = conn.execute("INSERT INTO shopping_lists (start_date, end_date) VALUES (?, ?)", (start, end)).lastrowid
    _store_lines(conn, list_id, start, end)
    conn.commit()
    return list_id


def _quantities(r: dict) -> dict:
    """New per-line fields for computed / manual / freezer quantities.

    berekend: the computed quantity to buy (after freezer stock). te_kopen:
    effective quantity = (aangepast if set else berekend) minus in_huis, at
    least 0; None for lines without a number and typed-in lines."""
    unit = r["unit"]
    computed = r["quantity"] if r["kind"] == "recept" else None
    manual, have = r.get("manual_quantity"), r.get("have_quantity")
    ff = r.get("from_freezer")
    effective = None
    if computed is not None and unit is not None:
        base = manual if manual is not None else computed
        effective = round(max(0.0, base - (have or 0)), 3)
    changed = None
    at = r.get("computed_at_manual")
    if (manual is not None or have is not None) and at is not None and computed is not None \
            and abs(at - computed) > 1e-6:
        changed = {"was": at, "nu": computed,
                   "tekst": f"Berekend is nu {S.fmt_quantity(computed, unit)} (was {S.fmt_quantity(at, unit)})"}
    return {
        "berekend": S.fmt_quantity(computed, unit) if computed is not None else "",
        "berekend_aantal": computed,
        "aangepast": manual, "in_huis": have,
        "te_kopen": effective,
        "uit_vriezer": ff if ff else None,
        "uit_vriezer_tekst": f"{S.fmt_quantity(ff, unit)} uit de vriezer" if ff and unit is not None else None,
        "gedekt": effective is not None and effective <= 0,
        "berekend_gewijzigd": changed,
        "bewerkbaar": r["kind"] == "recept" and unit is not None and computed is not None,
    }


def _line_out(r: dict, catalog: dict[int, dict]) -> dict:
    q = _quantities(r)
    if r["kind"] == "recept":
        c = catalog.get(r["catalog_id"]) or {}
        dept_id, dept = c.get("department_id"), c.get("department_name")
        name = c.get("name") or "?"
        home = bool(c.get("usually_home"))
    else:
        c = catalog.get(r["catalog_id"]) if r["catalog_id"] else None
        name = r["text"]
        dept_id = r["department_id"] if r["department_id"] is not None else (c or {}).get("department_id")
        dept = None
        home = False
    # hoeveelheid / aantal: what to buy (after freezer stock and manual edits).
    amount = q["te_kopen"] if q["te_kopen"] is not None else r["quantity"]
    return {
        "id": r["id"], "soort": r["kind"], "naam": name,
        "hoeveelheid": S.fmt_quantity(amount, r["unit"]),
        "aantal": amount, "eenheid": r["unit"],
        "recepten": json.loads(r["recipes_json"] or "[]"),
        "afdeling_id": dept_id, "afdeling": dept,
        "meestal_in_huis": home, "afgevinkt": bool(r["checked"]), "nodig": bool(r["needed"]),
        "catalogus_id": r["catalog_id"], "ah": _ah_of(c),
        "bijgewerkt_op": r["updated_at"],
        **q,
    }


def _on_list(line: dict) -> bool:
    """Part of the main list (not the "usually at home" block)?"""
    return not line["meestal_in_huis"] or line["nodig"]


def _to_buy(line: dict) -> bool:
    """On the main list and not fully covered by the freezer or "al in huis"."""
    return _on_list(line) and not line.get("gedekt")


def _pack_label(amount, unit) -> Optional[str]:
    if not amount:
        return None
    if (unit or "stuks") == "stuks":
        return "per stuk" if amount == 1 else f"{S.fmt_number(amount)} stuks"
    return f"{S.fmt_number(amount)} {unit}"


def build_ah(lines: list[dict], raw: dict[int, dict]) -> dict:
    """What goes to the AH list: every not-ticked line on the main list with
    an AH product. Lines of the same catalog item are counted together."""
    groups: dict[Any, dict] = {}
    not_linked = []
    for line in lines:
        if line["afgevinkt"] or not _to_buy(line):
            continue
        if not line["ah"]:
            not_linked.append({"naam": line["naam"], "hoeveelheid": line["hoeveelheid"], "regel_id": line["id"]})
            continue
        key = ("c", line["catalogus_id"])
        g = groups.setdefault(key, {"line": line, "rows": []})
        if line["soort"] == "handmatig":
            g["rows"].append({"unit": None, "quantity": None})
        else:  # effective quantity: after freezer stock and manual edits
            g["rows"].append({"unit": line["eenheid"], "quantity": line["aantal"]})
    items = []
    for g in groups.values():
        line, ah = g["line"], g["line"]["ah"]
        res = S.packages_needed(g["rows"], ah["hoeveelheid"], ah["eenheid"])
        price = round(res["aantal"] * ah["prijs"], 2) if ah["prijs"] is not None else None
        need = [l["hoeveelheid"] for l in lines if l["catalogus_id"] == line["catalogus_id"]
                and not l["afgevinkt"] and _to_buy(l) and l["hoeveelheid"]]
        items.append({
            "naam": line["naam"], "nodig": " + ".join(need), "ah_id": ah["id"], "ah_naam": ah["naam"],
            "catalogus_id": line["catalogus_id"],
            "verpakking": _pack_label(ah["hoeveelheid"], ah["eenheid"]),
            "verpakkingen": res["aantal"], "aantal_zeker": res["exact"], "prijs_per_stuk": ah["prijs"],
            "geschatte_prijs": price,
        })
    # The same AH product for two catalog items: one entry on the link.
    per_id: dict[int, int] = {}
    for it in items:
        per_id[it["ah_id"]] = per_id.get(it["ah_id"], 0) + it["verpakkingen"]
    links = S.split_links(list(per_id.items()))
    total = round(sum(i["geschatte_prijs"] or 0 for i in items), 2)
    return {
        "meegaan": items, "niet_mee": not_linked, "links": links, "aantal_producten": len(per_id),
        "geschatte_totaalprijs": total, "prijs_onvolledig": any(i["geschatte_prijs"] is None for i in items),
    }


def price_estimate(lines: list[dict]) -> dict:
    """Estimated price of the whole list (ticked lines too, since those are
    bought as well): per catalog item the AH packages for the effective
    quantities times ah_price. "Meestal in huis" lines that are not needed and
    fully covered lines do not count. regels_zonder_prijs: lines to buy
    without an AH link or without a price. benadering: false only when every
    line has a price and every package count is exact."""
    groups: dict[Any, dict] = {}
    without = 0
    for line in lines:
        if not _to_buy(line):
            continue
        ah = line["ah"]
        if not ah or ah["prijs"] is None:
            without += 1
            continue
        g = groups.setdefault(line["catalogus_id"], {"ah": ah, "rows": []})
        if line["soort"] == "handmatig":
            g["rows"].append({"unit": None, "quantity": None})
        else:
            g["rows"].append({"unit": line["eenheid"], "quantity": line["aantal"]})
    total, exact, priced = 0.0, True, 0
    for g in groups.values():
        res = S.packages_needed(g["rows"], g["ah"]["hoeveelheid"], g["ah"]["eenheid"])
        total += res["aantal"] * g["ah"]["prijs"]
        exact = exact and res["exact"]
        priced += len(g["rows"])
    total = round(total, 2)
    text = f"Geschatte prijs: € {total:.2f}".replace(".", ",")
    if without:
        text += f" · {without} {'regel' if without == 1 else 'regels'} zonder prijs"
    return {"totaal": total, "regels_met_prijs": priced, "regels_zonder_prijs": without,
            "benadering": bool(without) or not exact, "tekst": text}


def list_payload(conn: Connection, list_id: int) -> dict:
    lst = conn.execute("SELECT * FROM shopping_lists WHERE id = ?", (list_id,)).fetchone()
    if not lst:
        raise HTTPException(404, "Lijst bestaat niet")
    catalog = _catalog_rows(conn)
    depts = _departments(conn)
    dept_names = {d["id"]: d["naam"] for d in depts}
    raw = {r["id"]: dict(r) for r in conn.execute(
        "SELECT * FROM shopping_lines WHERE list_id = ? ORDER BY id", (list_id,))}
    lines = []
    for r in raw.values():
        line = _line_out(r, catalog)
        line["afdeling"] = dept_names.get(line["afdeling_id"])
        if line["afdeling"] is None:
            line["afdeling_id"] = None
        lines.append(line)
    order = {d["id"]: d["volgorde"] for d in depts}
    lines.sort(key=lambda l: (order.get(l["afdeling_id"], 10**6), l["naam"].lower(), l["eenheid"] or ""))
    default_start, default_end = S.default_week(planner._today())
    return {
        "id": lst["id"], "van": lst["start_date"], "tot": lst["end_date"], "gemaakt_op": lst["generated_at"],
        "standaardweek": {"van": default_start, "tot": default_end},
        "afdelingen": depts, "regels": lines, "ah": build_ah(lines, raw),
        "prijsschatting": price_estimate(lines),
    }


def _touch_list(conn: Connection, line_id: int) -> int:
    row = conn.execute("SELECT list_id FROM shopping_lines WHERE id = ?", (line_id,)).fetchone()
    if not row:
        raise HTTPException(404, "Regel bestaat niet (misschien is de lijst net opnieuw gemaakt; ververs de pagina)")
    return row["list_id"]


# ------------------------------------------------------------------ list endpoints

class LineUpdate(BaseModel):
    afgevinkt: Optional[bool] = None
    nodig: Optional[bool] = None
    tekst: Optional[str] = None
    afdeling_id: Optional[int] = None
    # Planner lines with a number only. aangepast: quantity to buy instead of
    # the computed one; in_huis: amount already at home. null clears one;
    # terugzetten: true clears both (back to the computed quantity).
    aangepast: Optional[float] = None
    in_huis: Optional[float] = None
    terugzetten: Optional[bool] = None


class ManualLineIn(BaseModel):
    tekst: str
    afdeling_id: Optional[int] = None


@router.get("/list")
def get_list(van: Optional[str] = None, tot: Optional[str] = None, conn: Connection = Depends(get_db)):
    start, end = resolve_period(van, tot)
    return list_payload(conn, get_or_create_list(conn, start, end))


@router.post("/lists/{list_id}/regenerate")
def regenerate(list_id: int, conn: Connection = Depends(get_db)):
    lst = conn.execute("SELECT * FROM shopping_lists WHERE id = ?", (list_id,)).fetchone()
    if not lst:
        raise HTTPException(404, "Lijst bestaat niet")
    _store_lines(conn, list_id, lst["start_date"], lst["end_date"])
    conn.commit()
    return list_payload(conn, list_id)


def _manual_catalog_id(conn: Connection, text: str) -> Optional[int]:
    return S.resolve_catalog_id(conn, text)


def _check_department(conn: Connection, dept_id: Optional[int]) -> None:
    if dept_id is not None and not conn.execute("SELECT 1 FROM shop_departments WHERE id = ?", (dept_id,)).fetchone():
        raise HTTPException(400, "Onbekende afdeling")


@router.post("/lists/{list_id}/lines", status_code=201)
def add_manual_line(list_id: int, body: ManualLineIn, conn: Connection = Depends(get_db)):
    if not conn.execute("SELECT 1 FROM shopping_lists WHERE id = ?", (list_id,)).fetchone():
        raise HTTPException(404, "Lijst bestaat niet")
    text = " ".join(body.tekst.split())
    if not text:
        raise HTTPException(400, "Typ eerst wat je nodig hebt")
    _check_department(conn, body.afdeling_id)
    dept_id = body.afdeling_id
    cid = _manual_catalog_id(conn, text)
    if dept_id is None and cid is None:
        guess = S.guess_department(text)  # "wc-papier" -> Huishouden
        dept_id = S.department_ids(conn).get(guess.lower()) if guess else None
    conn.execute(
        "INSERT INTO shopping_lines (list_id, kind, text, department_id, catalog_id) VALUES (?, 'handmatig', ?, ?, ?)",
        (list_id, text, dept_id, cid),
    )
    conn.commit()
    return list_payload(conn, list_id)


@router.put("/lines/{line_id}")
def update_line(line_id: int, body: LineUpdate, conn: Connection = Depends(get_db)):
    list_id = _touch_list(conn, line_id)
    row = conn.execute("SELECT * FROM shopping_lines WHERE id = ?", (line_id,)).fetchone()
    sets, vals = [], []
    fields = body.model_dump(exclude_unset=True)
    if "afgevinkt" in fields and fields["afgevinkt"] is not None:
        sets.append("checked = ?")
        vals.append(1 if fields["afgevinkt"] else 0)
    if "nodig" in fields and fields["nodig"] is not None:
        sets.append("needed = ?")
        vals.append(1 if fields["nodig"] else 0)
    if row["kind"] == "handmatig":
        if fields.get("tekst") is not None:
            text = " ".join(fields["tekst"].split())
            if not text:
                raise HTTPException(400, "Tekst mag niet leeg zijn")
            sets += ["text = ?", "catalog_id = ?"]
            vals += [text, _manual_catalog_id(conn, text)]
        if "afdeling_id" in fields:
            _check_department(conn, fields["afdeling_id"])
            sets.append("department_id = ?")
            vals.append(fields["afdeling_id"])
    if fields.get("terugzetten"):
        sets += ["manual_quantity = NULL", "have_quantity = NULL", "computed_at_manual = NULL"]
    elif "aangepast" in fields or "in_huis" in fields:
        if row["kind"] != "recept" or row["unit"] is None or row["quantity"] is None:
            raise HTTPException(400, "Bij deze regel kun je geen hoeveelheid aanpassen")
        manual = fields["aangepast"] if "aangepast" in fields else row["manual_quantity"]
        have = fields["in_huis"] if "in_huis" in fields else row["have_quantity"]
        for v in (manual, have):
            if v is not None and v < 0:
                raise HTTPException(400, "Een hoeveelheid kan niet negatief zijn")
        have = have or None  # 0 at home = nothing at home
        sets += ["manual_quantity = ?", "have_quantity = ?", "computed_at_manual = ?"]
        vals += [manual, have, row["quantity"] if manual is not None or have is not None else None]
    if sets:
        conn.execute(f"UPDATE shopping_lines SET {', '.join(sets)}, updated_at = datetime('now') WHERE id = ?",
                     (*vals, line_id))
        conn.commit()
    return list_payload(conn, list_id)


@router.delete("/lines/{line_id}")
def delete_line(line_id: int, conn: Connection = Depends(get_db)):
    list_id = _touch_list(conn, line_id)
    row = conn.execute("SELECT kind FROM shopping_lines WHERE id = ?", (line_id,)).fetchone()
    if row["kind"] != "handmatig":
        raise HTTPException(400, "Alleen zelf toegevoegde regels kun je verwijderen; vink deze regel af")
    conn.execute("DELETE FROM shopping_lines WHERE id = ?", (line_id,))
    conn.commit()
    return list_payload(conn, list_id)


@router.post("/lists/{list_id}/uncheck-all")
def uncheck_all(list_id: int, conn: Connection = Depends(get_db)):
    conn.execute("UPDATE shopping_lines SET checked = 0, updated_at = datetime('now') WHERE list_id = ? AND checked = 1",
                 (list_id,))
    conn.commit()
    return list_payload(conn, list_id)


# ------------------------------------------------------------------ catalog

class CatalogUpdate(BaseModel):
    naam: Optional[str] = None
    afdeling_id: Optional[int] = None
    meestal_in_huis: Optional[bool] = None
    ah_id: Optional[int] = None
    ah_naam: Optional[str] = None
    ah_hoeveelheid: Optional[float] = None
    ah_eenheid: Optional[str] = None
    ah_prijs: Optional[float] = None


class AliasIn(BaseModel):
    naam: str


def catalog_items(conn: Connection) -> list[dict]:
    S.sync_catalog(conn)
    conn.commit()
    usage: dict[str, int] = {}
    for r in conn.execute("SELECT name, COUNT(DISTINCT recipe_id) AS n FROM ingredients GROUP BY lower(trim(name))"):
        n = S.norm_name(r["name"])
        usage[n] = usage.get(n, 0) + r["n"]
    aliases: dict[int, list] = {}
    for a in conn.execute("SELECT * FROM ingredient_aliases ORDER BY name"):
        aliases.setdefault(a["catalog_id"], []).append({"naam": a["name"], "sleutel": a["norm_name"]})
    out = []
    for c in conn.execute(
        """SELECT c.*, d.name AS department_name FROM ingredient_catalog c
           LEFT JOIN shop_departments d ON d.id = c.department_id ORDER BY c.norm_name"""
    ):
        names = aliases.get(c["id"], [])
        out.append({
            "id": c["id"], "naam": c["name"], "andere_namen": names,
            "afdeling_id": c["department_id"], "afdeling": c["department_name"],
            "afdeling_is_gok": bool(c["department_guessed"]) and c["department_id"] is not None,
            "meestal_in_huis": bool(c["usually_home"]),
            "ah_id": c["ah_id"], "ah_naam": c["ah_name"], "ah_hoeveelheid": c["ah_amount"],
            "ah_eenheid": c["ah_unit"], "ah_prijs": c["ah_price"], "ah_prijs_bijgewerkt": c["ah_price_updated_at"],
            "in_recepten": usage.get(c["norm_name"], 0) + sum(usage.get(a["sleutel"], 0) for a in names),
        })
    return out


@router.get("/catalog")
def get_catalog(conn: Connection = Depends(get_db)):
    return {"items": catalog_items(conn), "afdelingen": _departments(conn),
            "ah_eenheden": ["g", "kg", "ml", "l", "stuks"]}


def _validate_pack_unit(unit: Optional[str]) -> Optional[str]:
    if unit is None:
        return None
    u = S.norm_name(unit)
    if u not in S.PACK_UNITS:
        raise HTTPException(400, f"Onbekende eenheid '{unit}' (gebruik g, kg, ml, l of stuks)")
    return "stuks" if S.PACK_UNITS[u][0] == "" else u


@router.put("/catalog/{item_id}")
def update_catalog_item(item_id: int, body: CatalogUpdate, conn: Connection = Depends(get_db)):
    if not conn.execute("SELECT 1 FROM ingredient_catalog WHERE id = ?", (item_id,)).fetchone():
        raise HTTPException(404, "Catalogus-item bestaat niet")
    f = body.model_dump(exclude_unset=True)
    sets: dict[str, Any] = {}
    if "naam" in f:
        name = " ".join((f["naam"] or "").split())
        if not name:
            raise HTTPException(400, "Naam mag niet leeg zijn")
        clash = S.resolve_catalog_id(conn, name)
        if clash is not None and clash != item_id:
            raise HTTPException(409, f"'{name}' bestaat al als ander item; koppel de namen in plaats daarvan")
        sets["name"], sets["norm_name"] = name, S.norm_name(name)
        conn.execute("DELETE FROM ingredient_aliases WHERE norm_name = ? AND catalog_id = ?", (S.norm_name(name), item_id))
    if "afdeling_id" in f:
        _check_department(conn, f["afdeling_id"])
        sets["department_id"], sets["department_guessed"] = f["afdeling_id"], 0
    if "meestal_in_huis" in f and f["meestal_in_huis"] is not None:
        sets["usually_home"] = 1 if f["meestal_in_huis"] else 0
    if "ah_id" in f:
        if f["ah_id"] is not None and f["ah_id"] <= 0:
            raise HTTPException(400, "AH-product-ID moet een positief getal zijn")
        sets["ah_id"] = f["ah_id"]
    if "ah_naam" in f:
        sets["ah_name"] = (f["ah_naam"] or "").strip() or None
    if "ah_hoeveelheid" in f:
        if f["ah_hoeveelheid"] is not None and f["ah_hoeveelheid"] <= 0:
            raise HTTPException(400, "Verpakkingsgrootte moet groter dan 0 zijn")
        sets["ah_amount"] = f["ah_hoeveelheid"]
    if "ah_eenheid" in f:
        sets["ah_unit"] = _validate_pack_unit(f["ah_eenheid"]) if f["ah_eenheid"] else None
    if "ah_prijs" in f:
        if f["ah_prijs"] is not None and f["ah_prijs"] < 0:
            raise HTTPException(400, "Prijs kan niet negatief zijn")
        sets["ah_price"] = f["ah_prijs"]
        sets["ah_price_updated_at"] = datetime.now().isoformat(timespec="seconds") if f["ah_prijs"] is not None else None
    if sets:
        cols = ", ".join(f"{k} = ?" for k in sets)
        conn.execute(f"UPDATE ingredient_catalog SET {cols}, updated_at = datetime('now') WHERE id = ?",
                     (*sets.values(), item_id))
        conn.commit()
    return get_catalog(conn)


@router.post("/catalog/{item_id}/names")
def add_alias(item_id: int, body: AliasIn, conn: Connection = Depends(get_db)):
    try:
        S.link_alias(conn, item_id, body.naam)
    except ValueError as e:
        conn.rollback()
        raise HTTPException(400, str(e))
    conn.commit()
    return get_catalog(conn)


@router.delete("/catalog/{item_id}/names/{key}")
def remove_alias(item_id: int, key: str, conn: Connection = Depends(get_db)):
    conn.execute("DELETE FROM ingredient_aliases WHERE catalog_id = ? AND norm_name = ?", (item_id, S.norm_name(key)))
    conn.commit()
    return get_catalog(conn)


@router.delete("/catalog/{item_id}")
def delete_catalog_item(item_id: int, conn: Connection = Depends(get_db)):
    conn.execute("DELETE FROM ingredient_catalog WHERE id = ?", (item_id,))
    conn.commit()
    return get_catalog(conn)


# ------------------------------------------------------------------ departments

class DepartmentIn(BaseModel):
    naam: str


class DepartmentOrder(BaseModel):
    ids: list[int]


@router.get("/departments")
def get_departments(conn: Connection = Depends(get_db)):
    return _departments(conn)


@router.post("/departments", status_code=201)
def add_department(body: DepartmentIn, conn: Connection = Depends(get_db)):
    name = " ".join(body.naam.split())
    if not name:
        raise HTTPException(400, "Naam ontbreekt")
    if conn.execute("SELECT 1 FROM shop_departments WHERE name = ?", (name,)).fetchone():
        raise HTTPException(409, f"Afdeling '{name}' bestaat al")
    nxt = conn.execute("SELECT COALESCE(MAX(sort_order), -1) + 1 FROM shop_departments").fetchone()[0]
    conn.execute("INSERT INTO shop_departments (name, sort_order) VALUES (?, ?)", (name, nxt))
    conn.commit()
    return _departments(conn)


@router.put("/departments/order")
def reorder_departments(body: DepartmentOrder, conn: Connection = Depends(get_db)):
    existing = {r["id"] for r in conn.execute("SELECT id FROM shop_departments")}
    if set(body.ids) != existing or len(body.ids) != len(existing):
        raise HTTPException(400, "Geef alle afdelingen precies één keer op")
    for i, did in enumerate(body.ids):
        conn.execute("UPDATE shop_departments SET sort_order = ? WHERE id = ?", (i, did))
    conn.commit()
    return _departments(conn)


@router.put("/departments/{dept_id}")
def rename_department(dept_id: int, body: DepartmentIn, conn: Connection = Depends(get_db)):
    name = " ".join(body.naam.split())
    if not name:
        raise HTTPException(400, "Naam ontbreekt")
    clash = conn.execute("SELECT id FROM shop_departments WHERE name = ?", (name,)).fetchone()
    if clash and clash["id"] != dept_id:
        raise HTTPException(409, f"Afdeling '{name}' bestaat al")
    if conn.execute("UPDATE shop_departments SET name = ? WHERE id = ?", (name, dept_id)).rowcount == 0:
        raise HTTPException(404, "Afdeling bestaat niet")
    conn.commit()
    return _departments(conn)


@router.delete("/departments/{dept_id}")
def delete_department(dept_id: int, conn: Connection = Depends(get_db)):
    # Items in it lose their department (ON DELETE SET NULL) and show up
    # under the "zonder afdeling" filter in the catalog.
    conn.execute("DELETE FROM shop_departments WHERE id = ?", (dept_id,))
    conn.commit()
    return _departments(conn)


# ------------------------------------------------------------------ import (Claude)

CATALOG_KEYS = {"naam", "afdeling", "meestal_in_huis", "ah_id", "ah_naam", "ah_hoeveelheid", "ah_eenheid",
                "ah_prijs", "andere_namen"}


def import_catalog(conn: Connection, payload: Any, res: dict) -> None:
    """{"ingredienten": [...]}: create or update catalog items. Only the
    fields present are changed. Validates everything before writing."""
    errors, warnings = res["fouten"], res["waarschuwingen"]
    items = None
    if isinstance(payload, dict):
        items = payload.get("ingredienten", payload.get("ingrediënten"))
    elif isinstance(payload, list):
        items = payload
    if not isinstance(items, list) or not items:
        errors.append("Verwacht een object met een lijst 'ingredienten'")
        return
    S.sync_catalog(conn)
    depts = S.department_ids(conn)
    dept_names = [d["naam"] for d in _departments(conn)]
    seen: dict[str, str] = {}
    todo = []
    for i, it in enumerate(items):
        label = f"Ingrediënt {i + 1}"
        if not isinstance(it, dict):
            errors.append(f"{label}: moet een object zijn")
            continue
        name = it.get("naam")
        if not isinstance(name, str) or not name.strip():
            errors.append(f"{label}: 'naam' ontbreekt")
            continue
        name = " ".join(name.split())
        key = S.norm_name(name)
        label = f"{label} ({name})"
        if key in seen:
            errors.append(f"{label}: staat dubbel in de import")
            continue
        seen[key] = label
        unknown = sorted(set(it) - CATALOG_KEYS)
        if unknown:
            warnings.append(f"{label}: onbekende velden genegeerd: {', '.join(unknown)}")
        n_err = len(errors)
        sets: dict[str, Any] = {}
        if "afdeling" in it:
            a = it["afdeling"]
            if a is None or a == "":
                sets["department_id"], sets["department_guessed"] = None, 0
            elif not isinstance(a, str) or a.strip().lower() not in depts:
                errors.append(f"{label}: onbekende afdeling {a!r}. Kies uit: {', '.join(dept_names)}")
            else:
                sets["department_id"], sets["department_guessed"] = depts[a.strip().lower()], 0
        if "meestal_in_huis" in it:
            if not isinstance(it["meestal_in_huis"], bool):
                errors.append(f"{label}: 'meestal_in_huis' moet true of false zijn")
            else:
                sets["usually_home"] = 1 if it["meestal_in_huis"] else 0
        if "ah_id" in it:
            v = it["ah_id"]
            if v is None:
                for col in ("ah_id", "ah_name", "ah_amount", "ah_unit", "ah_price", "ah_price_updated_at"):
                    sets[col] = None
            elif isinstance(v, bool) or not (isinstance(v, int) or (isinstance(v, str) and v.strip().isdigit())) or int(v) <= 0:
                errors.append(f"{label}: 'ah_id' moet een positief geheel getal zijn (kreeg {v!r})")
            else:
                sets["ah_id"] = int(v)
        if "ah_naam" in it:
            v = it["ah_naam"]
            if v is not None and not isinstance(v, str):
                errors.append(f"{label}: 'ah_naam' moet tekst zijn")
            else:
                sets["ah_name"] = (v or "").strip() or None
        if "ah_hoeveelheid" in it:
            v = it["ah_hoeveelheid"]
            if v is None:
                sets["ah_amount"] = None
            elif isinstance(v, bool) or not isinstance(v, (int, float)) or v <= 0:
                errors.append(f"{label}: 'ah_hoeveelheid' moet een getal groter dan 0 zijn (kreeg {v!r})")
            else:
                sets["ah_amount"] = float(v)
        if "ah_eenheid" in it:
            v = it["ah_eenheid"]
            if v is None:
                sets["ah_unit"] = None
            elif not isinstance(v, str) or S.norm_name(v) not in S.PACK_UNITS:
                errors.append(f"{label}: 'ah_eenheid' {v!r} onbekend (gebruik g, kg, ml, l of stuks)")
            else:
                u = S.norm_name(v)
                sets["ah_unit"] = "stuks" if S.PACK_UNITS[u][0] == "" else u
        if "ah_prijs" in it:
            v = it["ah_prijs"]
            if v is None:
                sets["ah_price"], sets["ah_price_updated_at"] = None, None
            elif isinstance(v, bool) or not isinstance(v, (int, float)) or v < 0:
                errors.append(f"{label}: 'ah_prijs' moet een getal van 0 of meer zijn (kreeg {v!r})")
            else:
                sets["ah_price"] = round(float(v), 2)
                sets["ah_price_updated_at"] = datetime.now().isoformat(timespec="seconds")
        aliases = []
        if "andere_namen" in it:
            v = it["andere_namen"]
            if not isinstance(v, list) or not all(isinstance(x, str) and x.strip() for x in v):
                errors.append(f"{label}: 'andere_namen' moet een lijst met namen zijn")
            else:
                aliases = [" ".join(x.split()) for x in v]
                for a in aliases:
                    if S.norm_name(a) == key:
                        errors.append(f"{label}: andere naam '{a}' is gelijk aan de naam zelf")
        if len(errors) == n_err:
            todo.append((label, name, key, sets, aliases, set(it)))

    # A name that is both an item and another item's alias in one import is ambiguous.
    all_alias_keys = {S.norm_name(a): label for label, _, _, _, al, _ in todo for a in al}
    for label, name, key, _, _, _ in todo:
        if key in all_alias_keys and all_alias_keys[key] != label:
            errors.append(f"{label}: '{name}' staat ook als andere naam bij {all_alias_keys[key]}")
    if errors:
        return

    for label, name, key, sets, aliases, given in todo:
        cid = S.resolve_catalog_id(conn, name)
        created = cid is None
        if created:
            cid = S.create_catalog_item(conn, name, guess="department_id" not in sets)
        before = dict(conn.execute("SELECT * FROM ingredient_catalog WHERE id = ?", (cid,)).fetchone())
        if sets.get("ah_id") is not None and "ah_hoeveelheid" not in given and before["ah_amount"] is None:
            warnings.append(f"{label}: geen 'ah_hoeveelheid', dus telt als 1 verpakking op de AH-lijst")
        if sets:
            cols = ", ".join(f"{k} = ?" for k in sets)
            conn.execute(f"UPDATE ingredient_catalog SET {cols}, updated_at = datetime('now') WHERE id = ?",
                         (*sets.values(), cid))
        for a in aliases:
            try:
                S.link_alias(conn, cid, a)
            except ValueError as e:
                errors.append(f"{label}: andere naam '{a}': {e}")
        row = conn.execute(
            """SELECT c.*, d.name AS dn FROM ingredient_catalog c LEFT JOIN shop_departments d
               ON d.id = c.department_id WHERE c.id = ?""", (cid,)).fetchone()
        changed = _describe_changes(sets, aliases)
        target = row["name"]
        via = f" (via andere naam van '{target}')" if S.norm_name(target) != key else ""
        if created:
            res["aangemaakt"].append(f"{name}: {row['dn'] or 'zonder afdeling'}"
                                     + (f", AH {row['ah_id']}" if row["ah_id"] else ""))
        elif changed:
            res["bijgewerkt"].append(f"{name}{via}: {changed}")
        else:
            res["bestaand"].append(f"{name}{via}: niets veranderd")
        res["items"].append({
            "id": cid, "naam": target, "afdeling": row["dn"], "meestal_in_huis": bool(row["usually_home"]),
            "ah_id": row["ah_id"], "ah_naam": row["ah_name"], "ah_hoeveelheid": row["ah_amount"],
            "ah_eenheid": row["ah_unit"], "ah_prijs": row["ah_price"],
        })


def _describe_changes(sets: dict, aliases: list) -> str:
    parts = []
    if "department_id" in sets:
        parts.append("afdeling")
    if "usually_home" in sets:
        parts.append("meestal in huis")
    if any(k in sets for k in ("ah_id", "ah_name", "ah_amount", "ah_unit")):
        parts.append("AH-koppeling" if sets.get("ah_id", 1) is not None else "AH-koppeling verwijderd")
    if "ah_price" in sets:
        parts.append("prijs")
    if aliases:
        parts.append("andere namen: " + ", ".join(aliases))
    return ", ".join(parts)


# ------------------------------------------------------------------ export (Claude)

def _export_line(l: dict, ah_items: dict) -> dict:
    out = {
        "naam": l["naam"], "hoeveelheid": l["hoeveelheid"] or None, "aantal": l["aantal"], "eenheid": l["eenheid"],
        "soort": l["soort"], "recepten": l["recepten"], "afgevinkt": l["afgevinkt"],
        "meestal_in_huis": l["meestal_in_huis"], "nodig": l["nodig"], "ah_gekoppeld": l["ah"] is not None,
        "berekend": l["berekend"] or None, "aangepast": l["aangepast"], "in_huis": l["in_huis"],
        "uit_vriezer": l["uit_vriezer_tekst"], "gedekt": l["gedekt"], "berekend_gewijzigd": l["berekend_gewijzigd"],
    }
    if l["ah"]:
        out["ah_id"] = l["ah"]["id"]
        out["ah_naam"] = l["ah"]["naam"]
        out["ah_verpakkingen"] = ah_items.get(l["catalogus_id"]) if _to_buy(l) and not l["afgevinkt"] else None
    return out


def export_shopping(conn: Connection, ws: str) -> dict:
    """The list for the Sunday..Saturday week of `ws`. The stored list (with
    ticks) when it exists, else a fresh calculation from the planner."""
    from datetime import timedelta
    end = (date.fromisoformat(ws) + timedelta(days=6)).isoformat()
    row = conn.execute("SELECT id FROM shopping_lists WHERE start_date = ? AND end_date = ?", (ws, end)).fetchone()
    stored = row is not None
    if stored:
        data = list_payload(conn, row["id"])
    else:
        # Build it in a throw-away list so the export never leaves one behind.
        conn.execute("SAVEPOINT export_shopping")
        try:
            lid = conn.execute("INSERT INTO shopping_lists (start_date, end_date) VALUES (?, ?)", (ws, end)).lastrowid
            _store_lines(conn, lid, ws, end)
            data = list_payload(conn, lid)
        finally:
            conn.execute("ROLLBACK TO export_shopping")
            conn.execute("RELEASE export_shopping")
        S.sync_catalog(conn)
        conn.commit()
    ah_items = {i["catalogus_id"]: i["verpakkingen"] for i in data["ah"]["meegaan"]}
    groups: dict[str, list] = {}
    order = [d["naam"] for d in data["afdelingen"]] + ["Zonder afdeling"]
    home, covered = [], []
    for l in data["regels"]:
        if not _on_list(l):
            home.append(_export_line(l, ah_items))
            continue
        if l["gedekt"]:
            covered.append(_export_line(l, ah_items))
            continue
        groups.setdefault(l["afdeling"] or "Zonder afdeling", []).append(_export_line(l, ah_items))
    return {
        "van": ws, "tot": end, "opgeslagen": stored, "gemaakt_op": data["gemaakt_op"] if stored else None,
        "uitleg": "Regels per afdeling in looproute-volgorde. 'meestal_in_huis' staat apart tenzij 'nodig' is "
                  "aangevinkt. 'opgeslagen' false = nog niet geopend op /boodschappen, dus zonder afvinkstatus. "
                  "'hoeveelheid' is wat je koopt (na vriezervoorraad en eigen aanpassingen); regels die helemaal "
                  "uit de vriezer of uit huis komen staan onder 'gedekt' en gaan niet naar AH.",
        "afdelingen": [{"afdeling": name, "regels": groups[name]} for name in order if name in groups],
        "meestal_in_huis": home,
        "gedekt": covered,
        "prijsschatting": data["prijsschatting"],
        "ah": {
            "links": data["ah"]["links"],
            "meegaan": [{"naam": i["naam"], "ah_id": i["ah_id"], "verpakkingen": i["verpakkingen"],
                         "geschatte_prijs": i["geschatte_prijs"]} for i in data["ah"]["meegaan"]],
            "niet_gekoppeld": [i["naam"] for i in data["ah"]["niet_mee"]],
            "geschatte_totaalprijs": data["ah"]["geschatte_totaalprijs"],
        },
    }


def export_catalog(conn: Connection) -> list[dict]:
    return [{
        "naam": c["naam"], "andere_namen": [a["naam"] for a in c["andere_namen"]],
        "afdeling": c["afdeling"], "afdeling_is_gok": c["afdeling_is_gok"], "meestal_in_huis": c["meestal_in_huis"],
        "ah_id": c["ah_id"], "ah_naam": c["ah_naam"], "ah_hoeveelheid": c["ah_hoeveelheid"],
        "ah_eenheid": c["ah_eenheid"], "ah_prijs": c["ah_prijs"], "ah_prijs_bijgewerkt": c["ah_prijs_bijgewerkt"],
        "in_recepten": c["in_recepten"],
    } for c in catalog_items(conn)]
