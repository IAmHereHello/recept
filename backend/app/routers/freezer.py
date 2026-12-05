"""Vriezer: the freezer stock.

Old API (/freezer/, kept for the app and Claude skills): batches of a recipe
in portions. New API (/freezer/voorraad): dishes and loose ingredients, with
or without a recipe, quantity in portie/g/ml/stuk, kcal and eiwit per portion
(possibly estimated), what the plan reserves (meals.stock_overview) and what
was taken out (freezer_usage). Stock is booked out by the plan after the
planned day (freezer_plan tick) or when the uithalen reminder is ticked.
"""
import calendar
from datetime import date
from typing import Any, Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Response
from sqlite3 import Connection

from app import meals
from app.database import get_db
from app.models import FreezerItemIn, FreezerItemOut, FreezerConsumeIn, FreezerExpiresIn

router = APIRouter(prefix="/freezer", tags=["freezer"])

DEFAULT_FREEZER_MONTHS = 3
OLD_SELECT = """SELECT fi.*, COALESCE(r.name, fi.name) AS recipe_name
                FROM freezer_items fi LEFT JOIN recipes r ON r.id = fi.recipe_id"""


def _today() -> date:
    # Indirection so tests can freeze "today" via monkeypatch.
    return date.today()


def _add_months(d: date, months: int) -> date:
    total = d.month - 1 + months
    year = d.year + total // 12
    month = total % 12 + 1
    day = min(d.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def _fetch_freezer_item(conn: Connection, item_id: int) -> dict:
    row = conn.execute(OLD_SELECT + " WHERE fi.id = ?", (item_id,)).fetchone()
    if not row:
        raise HTTPException(404, "Freezer item not found")
    return dict(row)


@router.get("/", response_model=list[FreezerItemOut])
def list_freezer_items(conn: Connection = Depends(get_db)):
    rows = conn.execute(OLD_SELECT + " WHERE fi.portions_remaining > 0 ORDER BY fi.expires_at ASC").fetchall()
    return [dict(r) for r in rows]


@router.post("/", response_model=FreezerItemOut, status_code=201)
def create_freezer_item(body: FreezerItemIn, conn: Connection = Depends(get_db)):
    recipe = conn.execute(
        "SELECT name, freezer_months, kcal_per_portion, protein_per_portion FROM recipes WHERE id = ?",
        (body.recipe_id,)).fetchone()
    if not recipe:
        raise HTTPException(404, "Recipe not found")
    frozen_at = date.fromisoformat(body.frozen_at) if body.frozen_at else _today()
    if body.expires_at:
        expires_at = date.fromisoformat(body.expires_at)
    else:
        months = recipe["freezer_months"] or DEFAULT_FREEZER_MONTHS
        expires_at = _add_months(frozen_at, months)
    cur = conn.execute(
        """INSERT INTO freezer_items
           (name, recipe_id, cook_session_id, portions_total, portions_remaining, frozen_at, expires_at, added_by,
            kcal_per_portion, protein_per_portion)
           VALUES (?,?,?,?,?,?,?,?,?,?)""",
        (recipe["name"], body.recipe_id, body.cook_session_id, body.portions_total, body.portions_total,
         frozen_at.isoformat(), expires_at.isoformat(), body.added_by,
         recipe["kcal_per_portion"], recipe["protein_per_portion"])
    )
    conn.commit()
    return _fetch_freezer_item(conn, cur.lastrowid)


@router.post("/{item_id}/consume")
def consume_freezer_item(item_id: int, body: FreezerConsumeIn, conn: Connection = Depends(get_db)):
    item = _fetch_freezer_item(conn, item_id)
    remaining = item["portions_remaining"] - body.portions
    if remaining < -1e-9:
        raise HTTPException(400, "Cannot consume more portions than remain")
    meals.take_out(conn, item_id, body.portions)
    conn.commit()
    if remaining <= 1e-9:
        # Kept at 0 (hidden from the lists) so its history stays.
        _sync(conn)
        return Response(status_code=204)
    return _fetch_freezer_item(conn, item_id)


@router.post("/{item_id}/expires", response_model=FreezerItemOut)
def set_freezer_item_expiry(item_id: int, body: FreezerExpiresIn, conn: Connection = Depends(get_db)):
    _fetch_freezer_item(conn, item_id)
    conn.execute("UPDATE freezer_items SET expires_at = ? WHERE id = ?", (body.expires_at, item_id))
    conn.commit()
    return _fetch_freezer_item(conn, item_id)


@router.delete("/{item_id}", status_code=204)
def delete_freezer_item(item_id: int, conn: Connection = Depends(get_db)):
    _fetch_freezer_item(conn, item_id)
    conn.execute("DELETE FROM freezer_items WHERE id = ?", (item_id,))
    conn.commit()
    _sync(conn)


def _sync(conn: Connection) -> None:
    # Removing a batch unlinks planner slots (ON DELETE SET NULL); drop their
    # automatic "uithalen" reminders if not sent yet.
    from app.routers.freezer_plan import sync_with_planner
    sync_with_planner(conn)


# ---------------------------------------------------------------- vriezervoorraad

def _row(conn: Connection, item_id: int) -> dict:
    row = conn.execute("SELECT * FROM freezer_items WHERE id = ?", (item_id,)).fetchone()
    if not row:
        raise HTTPException(404, "Vriezeritem niet gevonden")
    return dict(row)


def _item_payload(conn: Connection, item_id: int) -> dict:
    hit = next((it for it in meals.stock_overview(conn) if it["id"] == item_id), None)
    out = meals.freezer_item_out(conn, hit or _row(conn, item_id), history=False)
    out["geschiedenis"] = meals.freezer_history(conn, item_id)
    out["gepland"] = planned_uses(conn, item_id)
    return out


def planned_uses(conn: Connection, item_id: int) -> list[dict]:
    """Planner slots (today on) that use this item, also beyond the stock."""
    today = meals.today().isoformat()
    rows = conn.execute(
        """SELECT date, slot, NULL AS person FROM plan_slots WHERE freezer_item_id = ? AND date >= ?
           UNION ALL SELECT date, slot, person FROM plan_slot_persons WHERE freezer_item_id = ? AND date >= ?
           ORDER BY date""", (item_id, today, item_id, today)).fetchall()
    return [{"datum": r["date"], "vak": r["slot"], "persoon": r["person"],
             "moment": meals.moment_label(r["date"], r["slot"])} for r in rows]


@router.get("/voorraad")
def stock(conn: Connection = Depends(get_db)):
    return meals.freezer_stock(conn)


@router.get("/voorraad/{item_id:int}")
def stock_item(item_id: int, conn: Connection = Depends(get_db)):
    return _item_payload(conn, item_id)


@router.post("/voorraad", status_code=201)
def add_stock(payload: Any = Body(...), conn: Connection = Depends(get_db)):
    errors, warnings = [], []
    item = meals.validate_freezer_item(conn, payload, "Vriezeritem", errors, warnings)
    if errors:
        raise HTTPException(400, "; ".join(errors))
    item_id = meals.save_freezer_item(conn, item)
    conn.commit()
    return {**_item_payload(conn, item_id), "waarschuwingen": warnings}


@router.put("/voorraad/{item_id:int}")
def edit_stock(item_id: int, payload: Any = Body(...), conn: Connection = Depends(get_db)):
    existing = _row(conn, item_id)
    errors, warnings = [], []
    item = meals.validate_freezer_item(conn, payload, "Vriezeritem", errors, warnings, existing)
    if errors:
        raise HTTPException(400, "; ".join(errors))
    meals.save_freezer_item(conn, item, item_id)
    conn.commit()
    _sync(conn)
    return {**_item_payload(conn, item_id), "waarschuwingen": warnings}


@router.delete("/voorraad/{item_id:int}", status_code=204)
def remove_stock(item_id: int, conn: Connection = Depends(get_db)):
    """Delete an item. Planned slots that used it lose the link (the slot
    keeps its recipe, if any)."""
    _row(conn, item_id)
    conn.execute("DELETE FROM freezer_items WHERE id = ?", (item_id,))
    conn.commit()
    _sync(conn)


@router.post("/voorraad/{item_id:int}/uithalen")
def take_out(item_id: int, payload: dict = Body(...), conn: Connection = Depends(get_db)):
    """Take some out by hand: {"hoeveelheid": 1, "persoon": "michael"}."""
    it = _row(conn, item_id)
    errors: list = []
    amount = meals._num_field(payload, "hoeveelheid", "Uithalen", errors, strict_positive=True)
    if errors or amount is None:
        raise HTTPException(400, "; ".join(errors) or "'hoeveelheid' ontbreekt")
    if amount > it["portions_remaining"] + 1e-9:
        raise HTTPException(400, "Er zit minder in de vriezer")
    person = payload.get("persoon") if payload.get("persoon") in meals.PERSONS else None
    meals.take_out(conn, item_id, amount, person)
    conn.commit()
    return _item_payload(conn, item_id)


@router.post("/voorraad/{item_id:int}/afboeken")
def book_out_meal(item_id: int, payload: dict = Body(...), conn: Connection = Depends(get_db)):
    """A planned freezer meal was eaten (or taken out) early: book what the
    plan reserved for {"datum", "vak"} out now (the daily booking skips it)."""
    _row(conn, item_id)
    iso, slot = payload.get("datum"), payload.get("vak")
    if slot not in meals.SLOTS or not isinstance(iso, str):
        raise HTTPException(400, "datum en vak zijn nodig")
    n = meals.book_out_meal(conn, item_id, iso, slot)
    conn.commit()
    return {**_item_payload(conn, item_id), "afgeboekt": n}


@router.get("/geschiedenis")
def history(dagen: int = 30, conn: Connection = Depends(get_db)):
    from datetime import timedelta
    since = (meals.today() - timedelta(days=max(1, min(dagen, 365)))).isoformat()
    return {"van": since, "items": meals.freezer_history(conn, since=since)}
