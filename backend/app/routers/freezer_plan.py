"""Vriezerplan: reminders to put a dish in the freezer ("invriezen") or take
it out in time ("uithalen"), sent as push notifications to the phones.

- Planner slots with a freezer link get an automatic "uithalen" reminder the
  evening before (default 20:00). It disappears again when the slot or the
  link goes away, as long as it was not sent yet.
- Claude imports reminders on /importeren/vriezerplan (same key = update).
- A loop in main.py calls tick() every minute: sync with the planner, then
  send whatever is due. Reminders missed for at most 2 hours (Pi off or
  restarting) are still sent; older ones only show on Home.

All times are Europe/Amsterdam wall-clock times, stored as 'YYYY-MM-DD' and
'HH:MM' strings so they compare as text.
"""
import logging
import re
import sqlite3
from datetime import date, datetime, timedelta
from sqlite3 import Connection
from typing import Any, Optional
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Body, Depends, HTTPException

from app import notifications, push
from app.database import get_db

log = logging.getLogger("vriezerplan")
router = APIRouter(prefix="/vriezerplan", tags=["vriezerplan"])

TZ = ZoneInfo("Europe/Amsterdam")
KINDS = ("invriezen", "uithalen")
SLOTS = ("ontbijt", "lunch", "diner", "snack")
STATUSES = ("gepland", "verstuurd", "gedaan", "overgeslagen")
CATCH_UP = timedelta(hours=2)
MAX_FAILS = 5
DAY_NAMES = ["maandag", "dinsdag", "woensdag", "donderdag", "vrijdag", "zaterdag", "zondag"]
SETTING_KEYS = {"uithalen": "vriezer_uithalen_tijd", "invriezen": "vriezer_invriezen_tijd"}
DEFAULT_TIMES = {"uithalen": "20:00", "invriezen": "21:00"}
ITEM_KEYS = {"soort", "recept", "recept_id", "porties", "datum", "tijd", "tekst", "voor"}


def _now() -> datetime:
    """Current Amsterdam time, without tzinfo. Tests monkeypatch this."""
    return datetime.now(TZ).replace(tzinfo=None, second=0, microsecond=0)


def _stamp(dt: Optional[datetime] = None) -> str:
    return (dt or _now()).strftime("%Y-%m-%d %H:%M")


# ---------------------------------------------------------------- helpers

def norm_title(t: str) -> str:
    return " ".join((t or "").strip().lower().split())


def fmt_portions(p: Optional[float]) -> str:
    if p is None:
        return ""
    whole = int(p)
    frac = round(p - whole, 2)
    sym = {0.25: "¼", 0.5: "½", 0.75: "¾"}.get(frac)
    if frac == 0:
        return str(whole)
    if sym:
        return f"{whole}{sym}" if whole else sym
    return f"{p:g}".replace(".", ",")


def get_settings(conn: Connection) -> dict:
    rows = {r[0]: r[1] for r in conn.execute("SELECT key, value FROM app_settings")}
    return {kind: rows.get(key, DEFAULT_TIMES[kind]) for kind, key in SETTING_KEYS.items()}


def _parse_time(value: Any) -> Optional[str]:
    if not isinstance(value, str):
        return None
    m = re.fullmatch(r"\s*(\d{1,2})[:.](\d{2})\s*", value)
    if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
        return None
    return f"{int(m.group(1)):02d}:{m.group(2)}"


def _parse_date(value: Any) -> Optional[str]:
    if not isinstance(value, str):
        return None
    try:
        return date.fromisoformat(value.strip()).isoformat()
    except ValueError:
        return None


def default_text(kind: str, recipe: str, portions: Optional[float],
                 plan_date: Optional[str], plan_slot: Optional[str]) -> str:
    voor = ""
    if plan_date:
        dname = DAY_NAMES[date.fromisoformat(plan_date).weekday()]
        voor = f", voor {dname} {plan_slot}" if plan_slot else f", voor {dname}"
    if kind == "invriezen":
        p = f"{fmt_portions(portions)} porties " if portions else ""
        return f"Zet {p}{recipe} in de vriezer{voor}"
    p = f" ({fmt_portions(portions)} porties)" if portions else ""
    return f"{recipe}{p} uit de vriezer naar de koelkast{voor}"


def _row_out(r: sqlite3.Row, now: Optional[datetime] = None) -> dict:
    now = now or _now()
    moment = f"{r['date']} {r['time']}"
    missed = r["status"] == "gepland" and (moment < _stamp(now - CATCH_UP) or bool(r["no_push"])) \
        and moment <= _stamp(now)
    return {
        "id": r["id"], "soort": r["kind"], "recept": r["recipe_name"], "recept_id": r["recipe_id"],
        "porties": r["portions"], "datum": r["date"], "tijd": r["time"], "tekst": r["text"],
        "voor": {"datum": r["plan_date"], "vak": r["plan_slot"]} if r["plan_date"] else None,
        "status": r["status"], "bron": r["source"], "automatisch": bool(r["auto"]),
        "niet_versturen": bool(r["no_push"]), "gemist": missed,
        "verstuurd_op": r["sent_at"], "verstuurd_naar": r["sent_count"],
        "gedaan_op": r["done_at"], "gedaan_door": r["done_by"],
        "url": open_url(r),
        "koppeling": {"status": r["link_status"], "notitie": r["link_note"]} if r["link_status"] else None,
    }


def open_url(r) -> str:
    return f"/plan?datum={r['plan_date']}" if r["plan_date"] else "/vriezer"


def _resolve_recipe(conn: Connection, ref: Any, label: str, errors: list) -> Optional[tuple[Optional[int], str]]:
    """'titel of id' -> (recipe_id, name). Unknown recipes are an error."""
    if isinstance(ref, bool) or ref is None or ref == "":
        errors.append(f"{label}: 'recept' ontbreekt")
        return None
    if isinstance(ref, (int, float)) or (isinstance(ref, str) and ref.strip().isdigit()):
        rid = int(ref)
        row = conn.execute("SELECT id, name FROM recipes WHERE id = ?", (rid,)).fetchone()
        if not row:
            errors.append(f"{label}: recept met id {rid} bestaat niet")
            return None
        return row["id"], row["name"]
    if not isinstance(ref, str):
        errors.append(f"{label}: 'recept' moet een titel of id zijn")
        return None
    key = norm_title(ref)
    for row in conn.execute("SELECT id, name FROM recipes ORDER BY id"):
        if norm_title(row["name"]) == key:
            return row["id"], row["name"]
    errors.append(f"{label}: recept '{ref}' niet gevonden (gebruik de exacte titel of het id)")
    return None


def recipe_key(recipe_id: Optional[int], name: str) -> str:
    return f"id:{recipe_id}" if recipe_id else f"naam:{norm_title(name)}"


def validate_item(conn: Connection, raw: Any, label: str, errors: list, warnings: list) -> Optional[dict]:
    """One reminder from import or the form -> clean dict, or None (errors filled)."""
    if not isinstance(raw, dict):
        errors.append(f"{label}: moet een object zijn")
        return None
    n_before = len(errors)
    extra = set(raw) - ITEM_KEYS
    if extra:
        warnings.append(f"{label}: onbekende velden genegeerd: {', '.join(sorted(extra))}")
    kind = raw.get("soort")
    if kind not in KINDS:
        errors.append(f"{label}: 'soort' moet \"invriezen\" of \"uithalen\" zijn")
    rec = _resolve_recipe(conn, raw.get("recept", raw.get("recept_id")), label, errors)
    portions = raw.get("porties")
    if portions in (None, ""):
        portions = None
    else:
        try:
            portions = float(str(portions).replace(",", ".")) if not isinstance(portions, bool) else None
        except ValueError:
            portions = None
        if portions is None or portions <= 0 or portions > 100:
            errors.append(f"{label}: 'porties' moet een getal groter dan 0 zijn")
            portions = None
    d = _parse_date(raw.get("datum"))
    if not d:
        errors.append(f"{label}: 'datum' ontbreekt of is geen geldige datum (JJJJ-MM-DD)")
    t = None
    if raw.get("tijd") not in (None, ""):
        t = _parse_time(raw.get("tijd"))
        if not t:
            errors.append(f"{label}: 'tijd' moet UU:MM zijn, bijvoorbeeld 20:00")
    text = raw.get("tekst")
    if text is not None and not isinstance(text, str):
        errors.append(f"{label}: 'tekst' moet tekst zijn")
    text = (text or "").strip() or None
    if text and len(text) > 200:
        errors.append(f"{label}: 'tekst' is te lang (max 200 tekens)")
    plan_date = plan_slot = None
    voor = raw.get("voor")
    if voor not in (None, {}, ""):
        if not isinstance(voor, dict):
            errors.append(f"{label}: 'voor' moet een object zijn met datum en vak")
        else:
            plan_date = _parse_date(voor.get("datum"))
            if not plan_date:
                errors.append(f"{label}: 'voor.datum' is geen geldige datum")
            plan_slot = voor.get("vak")
            if plan_slot in (None, ""):
                plan_slot = None
            elif plan_slot not in SLOTS:
                errors.append(f"{label}: 'voor.vak' moet ontbijt, lunch, diner of snack zijn")
    if len(errors) > n_before:
        return None
    return {"kind": kind, "recipe_id": rec[0], "recipe_name": rec[1], "portions": portions,
            "date": d, "time": t, "text": text, "plan_date": plan_date, "plan_slot": plan_slot}


def save_item(conn: Connection, item: dict, source: str, warnings: list, label: str,
              existing_id: Optional[int] = None) -> tuple[str, int]:
    """Insert or update by key (kind + recipe + date), or update row
    existing_id (form edit). Returns ('aangemaakt'|'bijgewerkt', id)."""
    settings = get_settings(conn)
    now = _now()
    key = recipe_key(item["recipe_id"], item["recipe_name"])
    if existing_id is not None:
        row = conn.execute("SELECT * FROM freezer_reminders WHERE id = ?", (existing_id,)).fetchone()
        clash = conn.execute(
            "SELECT id FROM freezer_reminders WHERE kind=? AND recipe_key=? AND date=? AND id != ?",
            (item["kind"], key, item["date"], existing_id)).fetchone()
        if clash:
            raise HTTPException(409, "Er is al een herinnering met deze soort, dit recept en deze datum")
    else:
        row = conn.execute("SELECT * FROM freezer_reminders WHERE kind=? AND recipe_key=? AND date=?",
                           (item["kind"], key, item["date"])).fetchone()

    default_t = settings[item["kind"]]
    if item["time"] is None:
        time, time_default = default_t, 1
    elif row is not None and row["time_is_default"] and item["time"] == row["time"]:
        time, time_default = item["time"], 1  # form sent back the default unchanged
    else:
        time, time_default = item["time"], 0
    if item["text"] is None or (row is not None and row["text_is_default"] and item["text"] == row["text"]):
        text = default_text(item["kind"], item["recipe_name"], item["portions"], item["plan_date"], item["plan_slot"])
        text_default = 1
    else:
        text, text_default = item["text"], 0

    moment = f"{item['date']} {time}"
    in_past = moment < _stamp(now)
    if in_past:
        warnings.append(f"{label}: {item['date']} {time} ligt in het verleden; staat in het plan maar wordt niet verstuurd")

    if row is None:
        cur = conn.execute(
            """INSERT INTO freezer_reminders
               (kind, recipe_id, recipe_name, recipe_key, portions, date, time, time_is_default, text,
                text_is_default, plan_date, plan_slot, status, source, auto, no_push)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?, 'gepland', ?, 0, ?)""",
            (item["kind"], item["recipe_id"], item["recipe_name"], key, item["portions"], item["date"], time,
             time_default, text, text_default, item["plan_date"], item["plan_slot"], source, int(in_past)))
        if source in LINK_SOURCES:
            link_reminder(conn, cur.lastrowid)
        return "aangemaakt", cur.lastrowid

    status = row["status"]
    old_moment = f"{row['date']} {row['time']}"
    if row["deleted"]:
        status = "gepland"
    elif status == "verstuurd" and moment != old_moment and not in_past:
        status = "gepland"  # moved to a new future time: send again
    elif status in ("gedaan", "overgeslagen"):
        warnings.append(f"{label}: stond al op '{status}'; gegevens bijgewerkt, status niet veranderd")
    no_push = int(in_past) if status == "gepland" else row["no_push"]
    # Only an import or a hand edit that changes the recipe takes over an
    # automatic reminder; then the planner no longer removes it.
    auto = row["auto"] and not row["deleted"] and source != "import" and row["recipe_id"] == item["recipe_id"]
    conn.execute(
        """UPDATE freezer_reminders SET kind=?, recipe_id=?, recipe_name=?, recipe_key=?, portions=?, date=?,
             time=?, time_is_default=?, text=?, text_is_default=?, plan_date=?, plan_slot=?, status=?,
             source=?, auto=?, no_push=?, deleted=0, updated_at=? WHERE id=?""",
        (item["kind"], item["recipe_id"], item["recipe_name"], key, item["portions"], item["date"], time,
         time_default, text, text_default,
         item["plan_date"] if item["plan_date"] or source != "auto" else row["plan_date"],
         item["plan_slot"] if item["plan_date"] or source != "auto" else row["plan_slot"],
         status, row["source"] if auto else source, int(bool(auto)), no_push, _stamp(now), row["id"]))
    if source in LINK_SOURCES:
        link_reminder(conn, row["id"])
    return "bijgewerkt", row["id"]


# ---------------------------------------------------------------- planner sync

LINK_SOURCES = ("handmatig", "import")
LINK_WINDOW_DAYS = 7
FIRST_LINK_KEY = "vriezerplan_koppelen_gedaan"


def _freezer_recipe_ids(conn: Connection) -> dict[int, dict]:
    return {r["id"]: dict(r) for r in conn.execute("SELECT id, name, recipe_id FROM freezer_items")}


def _desired_auto(conn: Connection, now: datetime) -> dict[tuple, dict]:
    """(plan_date, plan_slot, recipe_key) -> what an automatic uithalen
    reminder should say: one per freezer item (shared dish, with or without
    recipe, or a person's freezer dish) per date and slot."""
    from app import meals
    start = now.date() - timedelta(days=1)
    end = meals._horizon(conn, start)
    items = _freezer_recipe_ids(conn)
    desired: dict[tuple, dict] = {}
    for m in meals.slot_meals(conn, start.isoformat(), end.isoformat()):
        if m["kind"] != "vriezer" or not m["freezer_item_id"]:
            continue
        rid = m["recipe_id"] or (items.get(m["freezer_item_id"]) or {}).get("recipe_id")
        name = m["name"] or (items.get(m["freezer_item_id"]) or {}).get("name") or "?"
        key = recipe_key(rid, name)
        d = desired.setdefault((m["date"], m["slot"], key), {
            "date": m["date"], "slot": m["slot"], "recipe_id": rid, "name": name, "portions": 0.0,
            "freezer_item_id": m["freezer_item_id"]})
        d["portions"] += m["portions"] or 0
    return desired


def sync_with_planner(conn: Connection) -> dict:
    """Make the automatic "uithalen" reminders match the planner's freezer
    dishes, and let linked hand-made reminders follow their dish.
    Idempotent; called every minute and before every read."""
    now = _now()
    settings = get_settings(conn)
    created = removed = 0
    if not conn.execute("SELECT 1 FROM app_settings WHERE key = ?", (FIRST_LINK_KEY,)).fetchone():
        first_link(conn)
    desired = _desired_auto(conn, now)

    # 1. Remove automatic reminders whose slot or link is gone (not sent yet).
    for r in conn.execute("SELECT * FROM freezer_reminders WHERE auto = 1").fetchall():
        if (r["plan_date"], r["plan_slot"], r["recipe_key"]) in desired:
            continue
        if r["status"] == "gepland" or r["deleted"]:
            conn.execute("DELETE FROM freezer_reminders WHERE id = ?", (r["id"],))
            removed += 1

    # 2. Create missing ones (never in the past).
    for (d, slot_name, key), s in desired.items():
        rdate = (date.fromisoformat(d) - timedelta(days=1)).isoformat()
        exists = conn.execute(
            """SELECT 1 FROM freezer_reminders WHERE kind = 'uithalen'
               AND ((plan_date = ? AND plan_slot = ? AND (recipe_key = ? OR recipe_id = ?))
                    OR (recipe_key = ? AND date = ?))""",
            (d, slot_name, key, s["recipe_id"], key, rdate)).fetchone()
        if exists:
            continue
        time = settings["uithalen"]
        if f"{rdate} {time}" < _stamp(now):
            continue
        portions = s["portions"] or None
        conn.execute(
            """INSERT INTO freezer_reminders
               (kind, recipe_id, recipe_name, recipe_key, portions, date, time, time_is_default, text,
                text_is_default, plan_date, plan_slot, status, source, auto, link_freezer_item_id)
               VALUES ('uithalen', ?, ?, ?, ?, ?, ?, 1, ?, 1, ?, ?, 'gepland', 'auto', 1, ?)""",
            (s["recipe_id"], s["name"], key, portions, rdate, time,
             default_text("uithalen", s["name"], portions, d, slot_name), d, slot_name, s["freezer_item_id"]))
        created += 1

    follow = follow_plan(conn, now)
    conn.commit()
    return {"aangemaakt": created, "verwijderd": removed, **follow}


# ---- hand-made reminders that follow the plan

def _match_dish(r, dishes: list[dict], items: dict[int, dict]) -> Optional[dict]:
    """The dish in a slot this reminder is about: same recipe, or the same
    (normalised) name as the dish or its freezer item. Exact matches only."""
    rid = r["recipe_id"]
    real = [d for d in dishes if d["kind"] != "elders"]
    if rid:
        for d in real:
            if d["recipe_id"] == rid or (d["freezer_item_id"] and (items.get(d["freezer_item_id"]) or {}).get(
                    "recipe_id") == rid):
                return d
    key = norm_title(r["recipe_name"])
    for d in real:
        if norm_title(d["name"]) == key:
            return d
        if d["freezer_item_id"] and norm_title((items.get(d["freezer_item_id"]) or {}).get("name")) == key:
            return d
    return None


def _same_as_link(r, d: dict, items: dict[int, dict]) -> bool:
    if d["kind"] == "elders":
        return False
    fi = items.get(d["freezer_item_id"]) or {} if d["freezer_item_id"] else {}
    if r["link_recipe_id"] and r["link_recipe_id"] in (d["recipe_id"], fi.get("recipe_id")):
        return True
    if r["link_freezer_item_id"] and d["freezer_item_id"] == r["link_freezer_item_id"]:
        return True
    key = (r["link_key"] or "")[5:] if (r["link_key"] or "").startswith("naam:") else None
    return bool(key) and key in (norm_title(d["name"]), norm_title(fi.get("name")))


def _linkable(r) -> bool:
    return (not r["auto"] and r["cook_item_id"] is None and not r["deleted"] and r["status"] == "gepland"
            and not r["sent_at"])


def link_reminder(conn: Connection, rid: int) -> Optional[str]:
    """Tie a hand-made reminder to the dish in its plan slot (when the recipe
    matches). Returns the new link_status or None when not applicable."""
    from app import meals
    r = conn.execute("SELECT * FROM freezer_reminders WHERE id = ?", (rid,)).fetchone()
    if r is None or not _linkable(r):
        return None
    if not r["plan_date"] or not r["plan_slot"]:
        conn.execute("""UPDATE freezer_reminders SET link_status = 'niet_gekoppeld', link_recipe_id = NULL,
                        link_freezer_item_id = NULL, link_key = NULL, link_note = 'geen datum en vak' WHERE id = ?""",
                     (rid,))
        return "niet_gekoppeld"
    items = _freezer_recipe_ids(conn)
    d = _match_dish(r, meals.slot_dishes(conn, r["plan_date"], r["plan_slot"]), items)
    if d is None:
        conn.execute("""UPDATE freezer_reminders SET link_status = 'niet_gekoppeld', link_recipe_id = NULL,
                        link_freezer_item_id = NULL, link_key = NULL, link_note = ? WHERE id = ?""",
                     (f"niets passends op {meals.moment_label(r['plan_date'], r['plan_slot'])}", rid))
        return "niet_gekoppeld"
    fi = items.get(d["freezer_item_id"]) or {} if d["freezer_item_id"] else {}
    conn.execute(
        """UPDATE freezer_reminders SET link_status = 'gekoppeld', link_recipe_id = ?, link_freezer_item_id = ?,
           link_key = ?, link_note = ? WHERE id = ?""",
        (d["recipe_id"] or fi.get("recipe_id"), d["freezer_item_id"], f"naam:{norm_title(d['name'])}",
         f"{d['name']}, {meals.moment_label(r['plan_date'], r['plan_slot'])}", rid))
    return "gekoppeld"


def first_link(conn: Connection) -> dict:
    """One time after deploy: link existing hand-made, still planned
    reminders to their slot (exact matches only). Others are only marked
    'niet_gekoppeld' and otherwise left alone. Result in app_settings."""
    import json
    counts = {"gekoppeld": 0, "niet_gekoppeld": 0}
    for r in conn.execute("""SELECT id FROM freezer_reminders WHERE auto = 0 AND cook_item_id IS NULL
                             AND deleted = 0 AND status = 'gepland' AND sent_at IS NULL
                             AND link_status IS NULL ORDER BY id""").fetchall():
        res = link_reminder(conn, r["id"])
        if res:
            counts[res] += 1
    conn.execute("INSERT INTO app_settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = "
                 "excluded.value", (FIRST_LINK_KEY, json.dumps({"op": _stamp(), **counts})))
    return counts


def follow_plan(conn: Connection, now: datetime) -> dict:
    """Linked hand-made reminders (still planned, not sent) follow their dish:
    still there -> nothing; moved within 7 days -> move along (the reminder
    date shifts by the same number of days, same time; nearest slot wins);
    gone -> 'vervallen' (hidden, kept, not sent); back in the original slot,
    or later in another slot within 7 days -> restored (and moved). Sent, done and
    skipped reminders and kookplan reminders are never touched."""
    from app import meals
    rows = [r for r in conn.execute(
        """SELECT * FROM freezer_reminders WHERE link_status IN ('gekoppeld', 'vervallen')
           AND plan_date IS NOT NULL AND plan_slot IS NOT NULL""").fetchall() if _linkable(r)]
    out = {"verplaatst": 0, "vervallen": 0, "hersteld": 0}
    if not rows:
        return out
    lo = min(date.fromisoformat(r["plan_date"]) for r in rows) - timedelta(days=LINK_WINDOW_DAYS)
    hi = max(date.fromisoformat(r["plan_date"]) for r in rows) + timedelta(days=LINK_WINDOW_DAYS)
    dishes = meals.dishes_by_slot(conn, lo.isoformat(), hi.isoformat())
    items = _freezer_recipe_ids(conn)
    stamp = _stamp(now)
    for r in rows:
        here = dishes.get((r["plan_date"], r["plan_slot"]), [])
        if any(_same_as_link(r, d, items) for d in here):
            if r["link_status"] == "vervallen":
                conn.execute("UPDATE freezer_reminders SET link_status = 'gekoppeld', updated_at = ? WHERE id = ?",
                             (stamp, r["id"]))
                out["hersteld"] += 1
            continue
        # Not in its slot (any more): look for the same dish nearby. A lapsed
        # one can come back this way too (clearing a slot and filling another
        # happens in two steps in the planner).
        pd = date.fromisoformat(r["plan_date"])
        cands = []
        for (d, slot), ds in dishes.items():
            delta = (date.fromisoformat(d) - pd).days
            if (d, slot) == (r["plan_date"], r["plan_slot"]) or abs(delta) > LINK_WINDOW_DAYS:
                continue
            if not any(_same_as_link(r, x, items) for x in ds):
                continue
            new_date = (date.fromisoformat(r["date"]) + timedelta(days=delta)).isoformat()
            if f"{new_date} {r['time']}" < stamp:
                continue
            taken = conn.execute(
                """SELECT 1 FROM freezer_reminders WHERE id != ? AND kind = ? AND deleted = 0
                   AND ((plan_date = ? AND plan_slot = ? AND recipe_key = ?) OR (recipe_key = ? AND date = ?))""",
                (r["id"], r["kind"], d, slot, r["recipe_key"], r["recipe_key"], new_date)).fetchone()
            if taken:
                continue
            cands.append((abs(delta), delta < 0, meals.SLOT_ORDER[slot], d, slot, new_date))
        if cands:
            _, _, _, d, slot, new_date = min(cands)
            text = r["text"]
            if r["text_is_default"]:
                text = default_text(r["kind"], r["recipe_name"], r["portions"], d, slot)
            conn.execute(
                """UPDATE freezer_reminders SET plan_date = ?, plan_slot = ?, date = ?, text = ?, link_note = ?,
                   link_status = 'gekoppeld', updated_at = ? WHERE id = ?""",
                (d, slot, new_date, text,
                 f"verplaatst van {meals.moment_label(r['plan_date'], r['plan_slot'])} naar "
                 f"{meals.moment_label(d, slot)}", stamp, r["id"]))
            out["verplaatst"] += 1
        elif r["link_status"] != "vervallen":
            conn.execute(
                "UPDATE freezer_reminders SET link_status = 'vervallen', link_note = ?, updated_at = ? WHERE id = ?",
                (f"gerecht staat niet meer op {meals.moment_label(r['plan_date'], r['plan_slot'])}", stamp, r["id"]))
            out["vervallen"] += 1
    return out


def link_report(conn: Connection) -> dict:
    """Hand-made reminders by link status (for the page and the report)."""
    import json
    now = _now()
    out = {"gekoppeld": [], "niet_gekoppeld": [], "vervallen": []}
    for r in conn.execute("""SELECT * FROM freezer_reminders WHERE deleted = 0 AND link_status IS NOT NULL
                             ORDER BY date, time, id"""):
        if r["link_status"] in out:
            out[r["link_status"]].append({k: v for k, v in _row_out(r, now).items() if k != "url"})
    row = conn.execute("SELECT value FROM app_settings WHERE key = ?", (FIRST_LINK_KEY,)).fetchone()
    out["eerste_koppeling"] = json.loads(row[0]) if row else None
    return out


def reminder_freezer_items(conn: Connection, r) -> list[int]:
    """Freezer items an uithalen reminder is about (in its plan slot)."""
    from app import meals
    if not r["plan_date"] or not r["plan_slot"]:
        return []
    items = _freezer_recipe_ids(conn)
    out = []
    for d in meals.slot_dishes(conn, r["plan_date"], r["plan_slot"]):
        fid = d["freezer_item_id"]
        if not fid or fid in out:
            continue
        fi = items.get(fid) or {}
        if (fid == r["link_freezer_item_id"]
                or (r["recipe_id"] and r["recipe_id"] in (d["recipe_id"], fi.get("recipe_id")))
                or norm_title(r["recipe_name"]) in (norm_title(d["name"]), norm_title(fi.get("name")))):
            out.append(fid)
    return out


# ---------------------------------------------------------------- sending

def send_to_all(conn: Connection, data: dict, only_endpoint: Optional[str] = None,
                kind: Optional[str] = None, person: Optional[str] = None) -> dict:
    """Send one message to every subscribed phone (or one). kind: the
    notification kind; phones that switched it off are skipped. person: only
    phones of that person. Cleans up dead subscriptions. Returns counts."""
    q = "SELECT * FROM push_subscriptions"
    args: tuple = ()
    if only_endpoint:
        q += " WHERE endpoint = ?"
        args = (only_endpoint,)
    subs = conn.execute(q, args).fetchall()
    if person:
        subs = [s for s in subs if s["person"] == person]
    if kind:
        subs = [s for s in subs if kind not in notifications.muted_set(s["muted_kinds"])]
    ok = failed = removed = 0
    for s in subs:
        res = push.send(s["endpoint"], s["p256dh"], s["auth"], data)
        if res.ok:
            ok += 1
            conn.execute("UPDATE push_subscriptions SET last_success_at=?, fail_count=0, last_error=NULL WHERE id=?",
                         (_stamp(), s["id"]))
        elif res.gone or s["fail_count"] + 1 >= MAX_FAILS:
            removed += 1
            conn.execute("DELETE FROM push_subscriptions WHERE id = ?", (s["id"],))
        else:
            failed += 1
            conn.execute("UPDATE push_subscriptions SET fail_count=fail_count+1, last_error=? WHERE id=?",
                         (f"{res.status or ''} {res.error}".strip()[:200], s["id"]))
    conn.commit()
    return {"apparaten": len(subs), "gelukt": ok, "mislukt": failed, "opgeruimd": removed}


def reminder_message(r) -> dict:
    title = "Vriezer: invriezen" if r["kind"] == "invriezen" else "Vriezer: uithalen"
    return {"title": title, "body": r["text"], "url": open_url(r), "tag": f"vriezer-{r['id']}"}


def send_due(conn: Connection) -> list[int]:
    """Send reminders whose time has come, at most CATCH_UP late."""
    now = _now()
    due = conn.execute(
        """SELECT * FROM freezer_reminders
           WHERE status = 'gepland' AND deleted = 0 AND no_push = 0
             AND COALESCE(link_status, '') != 'vervallen'
             AND (date || ' ' || time) <= ? AND (date || ' ' || time) >= ?
           ORDER BY date, time, id""",
        (_stamp(now), _stamp(now - CATCH_UP))).fetchall()
    sent = []
    for r in due:
        claimed = conn.execute(
            "UPDATE freezer_reminders SET status='verstuurd', sent_at=? WHERE id=? AND status='gepland'",
            (_stamp(now), r["id"])).rowcount
        conn.commit()
        if not claimed:
            continue
        result = send_to_all(conn, reminder_message(r), kind=r["kind"])
        if result["apparaten"] and not result["gelukt"] and result["mislukt"]:
            # Every phone failed for a temporary reason: try again next minute
            # (still within the catch-up window).
            conn.execute("UPDATE freezer_reminders SET status='gepland', sent_at=NULL WHERE id=?", (r["id"],))
        else:
            conn.execute("UPDATE freezer_reminders SET sent_count=? WHERE id=?", (result["gelukt"], r["id"]))
            sent.append(r["id"])
        conn.commit()
    return sent


notifications.register("invriezen", "Invriezen", "Herinnering om een gerecht in de vriezer te zetten",
                       10, "invriezen")
notifications.register("uithalen", "Uithalen", "Herinnering om een gerecht uit de vriezer te halen",
                       20, "uithalen")

EXTRA_TICK_JOBS: list = []  # other features (kookplan) add a job(conn) here


def book_out_job(conn: Connection) -> int:
    """Book the freezer stock the plan reserved out after the planned day.
    Idempotent (meals.book_out_until keeps vriezer_afgeboekt_tot)."""
    from app import meals
    n = meals.book_out_until(conn, _now().date() - timedelta(days=1))
    conn.commit()
    return n


EXTRA_TICK_JOBS.append(book_out_job)


def tick(db_path=None) -> None:
    """One scheduler round: sync with the planner, then send what is due."""
    from app import database
    conn = sqlite3.connect(db_path or database.DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        sync_with_planner(conn)
        send_due(conn)
        for job in EXTRA_TICK_JOBS:
            job(conn)
    finally:
        conn.close()


# ---------------------------------------------------------------- reading

def _devices(conn: Connection) -> list[dict]:
    return [{"id": r["id"], "naam": r["device_name"], "persoon": r["person"], "aangemeld_op": r["created_at"],
             "laatst_gelukt": r["last_success_at"], "laatste_fout": r["last_error"]}
            for r in conn.execute("SELECT * FROM push_subscriptions ORDER BY created_at")]


def list_between(conn: Connection, start: str, end: str) -> list[dict]:
    now = _now()
    return [_row_out(r, now) for r in conn.execute(
        """SELECT * FROM freezer_reminders WHERE deleted = 0 AND date BETWEEN ? AND ?
           ORDER BY date, time, id""", (start, end))]


def home_block(conn: Connection) -> Optional[dict]:
    """Open reminders of today and tomorrow, plus missed open ones of the
    last two days. None when there is nothing (then Home shows no card)."""
    sync_with_planner(conn)
    now = _now()
    today = now.date()
    rows = conn.execute(
        """SELECT * FROM freezer_reminders WHERE deleted = 0 AND status IN ('gepland','verstuurd')
             AND COALESCE(link_status, '') != 'vervallen'
             AND date BETWEEN ? AND ? ORDER BY date, time, id""",
        ((today - timedelta(days=2)).isoformat(), (today + timedelta(days=1)).isoformat())).fetchall()
    items = []
    for r in rows:
        out = _row_out(r, now)
        if r["date"] < today.isoformat() and not out["gemist"] and r["status"] != "verstuurd":
            continue
        if r["date"] < today.isoformat() and r["status"] == "verstuurd":
            continue  # sent yesterday and not ticked: no longer relevant on Home
        out["wanneer"] = "vandaag" if r["date"] == today.isoformat() else (
            "morgen" if r["date"] > today.isoformat() else "gemist")
        items.append(out)
    return {"herinneringen": items} if items else None


def export_part(conn: Connection, ws: str) -> dict:
    sync_with_planner(conn)
    end = (date.fromisoformat(ws) + timedelta(days=13)).isoformat()
    devices = _devices(conn)
    return {
        "van": ws, "tot": end,
        "uitleg": "Herinneringen van deze week en de week erna. status: gepland, verstuurd, gedaan of "
                  "overgeslagen. bron: auto (uit de planner), import of handmatig. niet_versturen: lag al in "
                  "het verleden bij opslaan. gemist: niet verstuurd omdat het meer dan 2 uur te laat was.",
        "standaardtijden": get_settings(conn),
        "herinneringen": [{k: v for k, v in r.items() if k != "url"} for r in list_between(conn, ws, end)],
        "apparaten": {"aantal": len(devices),
                      "lijst": [{"naam": d["naam"], "persoon": d["persoon"], "aangemeld_op": d["aangemeld_op"],
                                 "laatst_gelukt": d["laatst_gelukt"]} for d in devices]},
    }


def import_freezer_plan(conn: Connection, payload: Any, res: dict) -> None:
    """Import for Claude. Validates everything first; the caller rolls back on errors."""
    errors, warnings = res["fouten"], res["waarschuwingen"]
    raw_list = payload.get("herinneringen") if isinstance(payload, dict) else payload
    if not isinstance(raw_list, list) or not raw_list:
        errors.append('Verwacht {"herinneringen": [...]} met minstens één herinnering')
        return
    items, seen = [], {}
    for i, raw in enumerate(raw_list):
        label = f"Herinnering {i + 1}"
        item = validate_item(conn, raw, label, errors, warnings)
        if item:
            key = (item["kind"], recipe_key(item["recipe_id"], item["recipe_name"]), item["date"])
            if key in seen:
                warnings.append(f"{label}: zelfde soort, recept en datum als herinnering {seen[key] + 1}; "
                                f"de laatste telt")
                items[seen[key]] = None
            seen[key] = len(items)
            items.append((label, item))
    if errors:
        return
    for entry in items:
        if entry is None:
            continue
        label, item = entry
        action, rid = save_item(conn, item, "import", warnings, label)
        row = conn.execute("SELECT * FROM freezer_reminders WHERE id = ?", (rid,)).fetchone()
        res[action].append(f"{label}: {row['kind']} {row['recipe_name']} op {row['date']} om {row['time']}")
        res["items"].append({k: v for k, v in _row_out(row).items() if k != "url"})


# ---------------------------------------------------------------- endpoints

@router.get("")
def overview(conn: Connection = Depends(get_db)):
    sync_with_planner(conn)
    today = _now().date()
    upcoming = list_between(conn, today.isoformat(), "9999-12-31")
    history = list_between(conn, (today - timedelta(days=14)).isoformat(),
                           (today - timedelta(days=1)).isoformat())
    history.reverse()
    lapsed = [r for r in upcoming + history if _lapsed(r)]
    return {"vandaag": today.isoformat(), "komend": [r for r in upcoming if not _lapsed(r)],
            "geschiedenis": [r for r in history if not _lapsed(r)], "vervallen": lapsed,
            "instellingen": get_settings(conn), "apparaten": _devices(conn)}


def _lapsed(r: dict) -> bool:
    return (r.get("koppeling") or {}).get("status") == "vervallen" and r["status"] == "gepland"


@router.get("/koppelingen")
def links(conn: Connection = Depends(get_db)):
    sync_with_planner(conn)
    return link_report(conn)


@router.post("", status_code=201)
def add_reminder(payload: Any = Body(...), conn: Connection = Depends(get_db)):
    errors, warnings = [], []
    item = validate_item(conn, payload, "Herinnering", errors, warnings)
    if errors:
        raise HTTPException(400, "; ".join(errors))
    key = (item["kind"], recipe_key(item["recipe_id"], item["recipe_name"]), item["date"])
    if conn.execute("SELECT 1 FROM freezer_reminders WHERE kind=? AND recipe_key=? AND date=? AND deleted=0",
                    key).fetchone():
        raise HTTPException(409, "Er is al een herinnering met deze soort, dit recept en deze datum")
    _, rid = save_item(conn, item, "handmatig", warnings, "Herinnering")
    conn.commit()
    row = conn.execute("SELECT * FROM freezer_reminders WHERE id = ?", (rid,)).fetchone()
    return {**_row_out(row), "waarschuwingen": warnings}


def _get_row(conn: Connection, rid: int):
    row = conn.execute("SELECT * FROM freezer_reminders WHERE id = ? AND deleted = 0", (rid,)).fetchone()
    if not row:
        raise HTTPException(404, "Herinnering niet gevonden")
    return row


@router.put("/{rid:int}")
def update_reminder(rid: int, payload: Any = Body(...), conn: Connection = Depends(get_db)):
    _get_row(conn, rid)
    errors, warnings = [], []
    item = validate_item(conn, payload, "Herinnering", errors, warnings)
    if errors:
        raise HTTPException(400, "; ".join(errors))
    save_item(conn, item, "handmatig", warnings, "Herinnering", existing_id=rid)
    conn.commit()
    return {**_row_out(_get_row(conn, rid)), "waarschuwingen": warnings}


@router.delete("/{rid:int}", status_code=204)
def delete_reminder(rid: int, conn: Connection = Depends(get_db)):
    row = _get_row(conn, rid)
    if row["auto"]:
        # Keep a hidden marker so the planner sync doesn't make it again.
        conn.execute("UPDATE freezer_reminders SET deleted = 1, updated_at = ? WHERE id = ?", (_stamp(), rid))
    else:
        conn.execute("DELETE FROM freezer_reminders WHERE id = ?", (rid,))
    conn.commit()


@router.post("/{rid:int}/status")
def set_status(rid: int, payload: dict = Body(...), conn: Connection = Depends(get_db)):
    row = _get_row(conn, rid)
    status = payload.get("status")
    if status not in ("gedaan", "overgeslagen", "gepland"):
        raise HTTPException(400, "status moet gedaan, overgeslagen of gepland zijn")
    who = payload.get("persoon") if payload.get("persoon") in ("michael", "rachel") else None
    from app import meals
    if status == "gepland":
        # Undo: back to what it was before ticking.
        status = "verstuurd" if row["sent_at"] else "gepland"
        conn.execute("UPDATE freezer_reminders SET status=?, done_at=NULL, done_by=NULL, updated_at=? WHERE id=?",
                     (status, _stamp(), rid))
        if row["kind"] == "uithalen" and row["status"] == "gedaan":
            for fid in reminder_freezer_items(conn, row):
                meals.unbook_meal(conn, fid, row["plan_date"], row["plan_slot"])
    else:
        conn.execute("UPDATE freezer_reminders SET status=?, done_at=?, done_by=?, updated_at=? WHERE id=?",
                     (status, _stamp(), who, _stamp(), rid))
        if status == "gedaan" and row["kind"] == "uithalen":
            # Taken out of the freezer: book that meal's stock out now.
            for fid in reminder_freezer_items(conn, row):
                meals.book_out_meal(conn, fid, row["plan_date"], row["plan_slot"])
    conn.commit()
    return _row_out(_get_row(conn, rid))


@router.get("/instellingen")
def read_settings(conn: Connection = Depends(get_db)):
    return get_settings(conn) | {k: v for hook in SETTINGS_READERS for k, v in hook(conn).items()}


@router.put("/instellingen")
def write_settings(payload: dict = Body(...), conn: Connection = Depends(get_db)):
    """Change the default times. Planned reminders that still use the
    default time move along."""
    now = _now()
    for kind in KINDS:
        if kind not in payload:
            continue
        t = _parse_time(payload[kind])
        if not t:
            raise HTTPException(400, f"Tijd voor {kind} moet UU:MM zijn")
        conn.execute("INSERT INTO app_settings (key, value) VALUES (?, ?) "
                     "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (SETTING_KEYS[kind], t))
        for r in conn.execute("""SELECT id, date FROM freezer_reminders WHERE kind = ? AND time_is_default = 1
                                 AND status = 'gepland' AND deleted = 0 AND no_push = 0""", (kind,)).fetchall():
            if f"{r['date']} {t}" >= _stamp(now):
                conn.execute("UPDATE freezer_reminders SET time = ? WHERE id = ?", (t, r["id"]))
    for extra in SETTINGS_HOOKS:
        extra(conn, payload)
    conn.commit()
    return get_settings(conn) | {k: v for hook in SETTINGS_READERS for k, v in hook(conn).items()}


SETTINGS_HOOKS: list = []    # other features add (conn, payload) writers here
SETTINGS_READERS: list = []  # ... and (conn) -> dict readers


# ---- push subscriptions

@router.get("/push/sleutel")
def push_key():
    return {"public_key": push.public_key_b64()}


@router.post("/apparaten", status_code=201)
def subscribe(payload: dict = Body(...), conn: Connection = Depends(get_db)):
    endpoint = payload.get("endpoint")
    keys = payload.get("keys") or {}
    if not isinstance(endpoint, str) or not endpoint.startswith("https://") or not keys.get("p256dh") or not keys.get("auth"):
        raise HTTPException(400, "Ongeldige aanmelding (endpoint en keys nodig)")
    person = payload.get("persoon") if payload.get("persoon") in ("michael", "rachel") else None
    name = str(payload.get("naam") or "Telefoon")[:60]
    if payload.get("oud_endpoint"):
        conn.execute("DELETE FROM push_subscriptions WHERE endpoint = ?", (payload["oud_endpoint"],))
    conn.execute(
        """INSERT INTO push_subscriptions (endpoint, p256dh, auth, person, device_name)
           VALUES (?,?,?,?,?)
           ON CONFLICT(endpoint) DO UPDATE SET p256dh=excluded.p256dh, auth=excluded.auth,
             person=COALESCE(excluded.person, push_subscriptions.person),
             device_name=excluded.device_name, fail_count=0, last_error=NULL""",
        (endpoint, keys["p256dh"], keys["auth"], person, name))
    conn.commit()
    return {"aangemeld": True}


@router.post("/apparaten/check")
def check_subscription(payload: dict = Body(...), conn: Connection = Depends(get_db)):
    row = conn.execute("SELECT * FROM push_subscriptions WHERE endpoint = ?", (payload.get("endpoint"),)).fetchone()
    if not row:
        return {"aangemeld": False}
    return {"aangemeld": True, "naam": row["device_name"], "persoon": row["person"],
            "laatst_gelukt": row["last_success_at"], "laatste_fout": row["last_error"]}


@router.post("/apparaten/soorten")
def device_kinds(payload: dict = Body(...), conn: Connection = Depends(get_db)):
    """All notification kinds with on/off for this phone (by endpoint)."""
    row = conn.execute("SELECT * FROM push_subscriptions WHERE endpoint = ?", (payload.get("endpoint"),)).fetchone()
    muted = notifications.muted_set(row["muted_kinds"]) if row else set()
    return {"aangemeld": row is not None,
            "soorten": [{**k, "aan": k["soort"] not in muted} for k in notifications.kinds()]}


@router.put("/apparaten/soorten")
def set_device_kind(payload: dict = Body(...), conn: Connection = Depends(get_db)):
    row = conn.execute("SELECT * FROM push_subscriptions WHERE endpoint = ?", (payload.get("endpoint"),)).fetchone()
    if not row:
        raise HTTPException(404, "Dit apparaat is niet aangemeld")
    kind = payload.get("soort")
    if not notifications.known(kind):
        raise HTTPException(400, "Onbekende soort melding")
    muted = notifications.muted_set(row["muted_kinds"])
    if payload.get("aan", True):
        muted.discard(kind)
    else:
        muted.add(kind)
    conn.execute("UPDATE push_subscriptions SET muted_kinds = ? WHERE id = ?",
                 (notifications.muted_text(muted), row["id"]))
    conn.commit()
    return device_kinds({"endpoint": payload.get("endpoint")}, conn)


@router.post("/apparaten/afmelden")
def unsubscribe(payload: dict = Body(...), conn: Connection = Depends(get_db)):
    conn.execute("DELETE FROM push_subscriptions WHERE endpoint = ?", (payload.get("endpoint"),))
    conn.commit()
    return {"aangemeld": False}


@router.delete("/apparaten/{sid}", status_code=204)
def remove_device(sid: int, conn: Connection = Depends(get_db)):
    conn.execute("DELETE FROM push_subscriptions WHERE id = ?", (sid,))
    conn.commit()


@router.post("/push/test")
def test_push(payload: dict = Body(default={}), conn: Connection = Depends(get_db)):
    endpoint = payload.get("endpoint") if isinstance(payload, dict) else None
    if endpoint and not conn.execute("SELECT 1 FROM push_subscriptions WHERE endpoint = ?", (endpoint,)).fetchone():
        raise HTTPException(404, "Dit apparaat is niet aangemeld")
    res = send_to_all(conn, {"title": "ReceptApp", "body": "Testmelding: meldingen werken op dit apparaat.",
                             "url": "/vriezer", "tag": "test"}, only_endpoint=endpoint)
    return res
