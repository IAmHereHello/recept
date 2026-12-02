"""Kookplan: what to cook or prepare on a date, and how the portions are
divided (eat today, lunch box for later, freezer, left over).

- Claude imports it on /importeren/kookplan (key: date + recipe + kind).
- A "vriezer" destination makes the vriezerplan reminders: invriezen on the
  cooking day and uithalen the evening before the planned day. They are
  linked through freezer_reminders.cook_item_id and follow the moment: when
  the destination or the moment goes away, unsent reminders go too.
- Home shows today's moments; at the set time (default 21:00) a push goes to
  both phones if "klaarzetten" moments of today are still open.
"""
from datetime import date, timedelta
from sqlite3 import Connection
from typing import Any, Optional

from fastapi import APIRouter, Body, Depends, HTTPException

from app import notifications
from app.database import get_db
from app.routers import freezer_plan as FP

router = APIRouter(prefix="/kookplan", tags=["kookplan"])

KINDS = ("koken", "klaarzetten")
DESTINATIONS = ("vandaag", "bakje", "vriezer", "over")
SLOTS = FP.SLOTS
SHORT_DAYS = ["ma", "di", "wo", "do", "vr", "za", "zo"]
TODAY_LABEL = {"ontbijt": "Vanochtend eten", "lunch": "Vanmiddag eten", "diner": "Vanavond eten",
               "snack": "Vandaag als snack"}
SETTING_KEY = "kookplan_klaarzetten_tijd"
SENT_KEY = "kookplan_klaarzetten_verstuurd"  # date of the last 21:00 check
ITEM_KEYS = {"datum", "soort", "recept", "recept_id", "porties", "notitie", "verdeling", "verwijderen"}
PART_KEYS = {"bestemming", "datum", "vak", "michael", "rachel", "porties"}
EPS = 1e-9


# ---------------------------------------------------------------- settings

def klaarzetten_time(conn: Connection) -> str:
    row = conn.execute("SELECT value FROM app_settings WHERE key = ?", (SETTING_KEY,)).fetchone()
    return row[0] if row else "21:00"


def _settings_reader(conn: Connection) -> dict:
    return {"klaarzetten": klaarzetten_time(conn)}


def _settings_writer(conn: Connection, payload: dict) -> None:
    if "klaarzetten" not in payload:
        return
    t = FP._parse_time(payload["klaarzetten"])
    if not t:
        raise HTTPException(400, "Tijd voor klaarzetten moet UU:MM zijn")
    conn.execute("INSERT INTO app_settings (key, value) VALUES (?, ?) "
                 "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (SETTING_KEY, t))


FP.SETTINGS_READERS.append(_settings_reader)
FP.SETTINGS_HOOKS.append(_settings_writer)


# ---------------------------------------------------------------- helpers

def _num(value: Any, label: str, errors: list, required=False) -> Optional[float]:
    if value in (None, ""):
        if required:
            errors.append(f"{label} ontbreekt")
        return None
    if isinstance(value, bool):
        errors.append(f"{label} moet een getal zijn")
        return None
    try:
        v = float(str(value).replace(",", "."))
    except ValueError:
        errors.append(f"{label} moet een getal zijn")
        return None
    if v < 0 or v > 200:
        errors.append(f"{label} valt buiten het bereik 0 t/m 200")
        return None
    return v


def _short(iso: str) -> str:
    return SHORT_DAYS[date.fromisoformat(iso).weekday()]


def _mr(m: float, r: float) -> str:
    parts = []
    if m:
        parts.append(f"M {FP.fmt_portions(m)}")
    if r:
        parts.append(f"R {FP.fmt_portions(r)}")
    return " · ".join(parts) or "0"


def part_line(item_date: str, p: dict) -> str:
    """Plain-language line, e.g. 'Bakje ma diner: M 1¾ · R 1½'."""
    dest = p["bestemming"]
    if dest == "over":
        return f"Over: {FP.fmt_portions(p['porties'])}"
    who = _mr(p["michael"], p["rachel"])
    if dest == "vandaag":
        return f"{TODAY_LABEL.get(p['vak'], 'Vandaag eten')}: {who}"
    when = ""
    if p.get("datum"):
        when = f" {_short(p['datum'])}" + (f" {p['vak']}" if p.get("vak") else "")
        if p["datum"] == item_date and dest == "bakje":
            when = f" vandaag {p['vak']}" if p.get("vak") else " vandaag"
    if dest == "bakje":
        return f"Bakje{when}: {who}"
    return f"Vriezer{' voor' + when if when else ''}: {who}"


def _parts(conn: Connection, item_id: int) -> list[dict]:
    return [{"bestemming": r["destination"], "datum": r["date"], "vak": r["slot"],
             "michael": r["michael"], "rachel": r["rachel"],
             "porties": r["portions"] if r["destination"] == "over" else round(r["michael"] + r["rachel"], 4)}
            for r in conn.execute("SELECT * FROM cook_plan_parts WHERE item_id = ? ORDER BY sort_order, id", (item_id,))]


def item_out(conn: Connection, row) -> dict:
    parts = _parts(conn, row["id"])
    explicit_over = sum(p["porties"] or 0 for p in parts if p["bestemming"] == "over")
    assigned = sum(p["porties"] or 0 for p in parts)
    over = round(explicit_over + max(0.0, row["portions"] - assigned), 4)
    lines = [part_line(row["date"], p) for p in parts if p["bestemming"] != "over"]
    if over > EPS:
        lines.append(f"Over: {FP.fmt_portions(over)}")
    return {
        "id": row["id"], "datum": row["date"], "soort": row["kind"], "recept": row["recipe_name"],
        "recept_id": row["recipe_id"], "porties": row["portions"], "notitie": row["note"],
        "verdeling": parts, "over": over, "regels": lines,
        "bakjes": sum(1 for p in parts if p["bestemming"] == "bakje"),
        "klaar": bool(row["done"]), "klaar_op": row["done_at"], "klaar_door": row["done_by"],
    }


def list_between(conn: Connection, start: str, end: str) -> list[dict]:
    return [item_out(conn, r) for r in conn.execute(
        "SELECT * FROM cook_plan_items WHERE date BETWEEN ? AND ? ORDER BY date, kind, id", (start, end))]


# ---------------------------------------------------------------- vriezerplan link

def sync_item_reminders(conn: Connection, item_id: int, warnings: Optional[list] = None, label: str = "") -> None:
    """Make the invriezen / uithalen reminders of one cook moment match its
    'vriezer' destinations. Unsent reminders that are no longer needed go."""
    warnings = warnings if warnings is not None else []
    item = conn.execute("SELECT * FROM cook_plan_items WHERE id = ?", (item_id,)).fetchone()
    desired: dict[tuple, dict] = {}
    if item is not None:
        freezer = [p for p in _parts(conn, item_id) if p["bestemming"] == "vriezer"]
        if freezer:
            total = sum(p["michael"] + p["rachel"] for p in freezer)
            dated = [p for p in freezer if p.get("datum")]
            single = dated[0] if len(freezer) == 1 and dated else None
            desired[("invriezen", item["date"])] = {
                "portions": total or None, "plan_date": single["datum"] if single else None,
                "plan_slot": single["vak"] if single else None}
            for p in dated:
                d = (date.fromisoformat(p["datum"]) - timedelta(days=1)).isoformat()
                key = ("uithalen", d)
                if key in desired:
                    desired[key]["portions"] = (desired[key]["portions"] or 0) + p["michael"] + p["rachel"]
                else:
                    desired[key] = {"portions": (p["michael"] + p["rachel"]) or None,
                                    "plan_date": p["datum"], "plan_slot": p["vak"]}
    keep = []
    for (kind, d), info in desired.items():
        rkey = FP.recipe_key(item["recipe_id"], item["recipe_name"])
        existing = conn.execute("SELECT * FROM freezer_reminders WHERE kind=? AND recipe_key=? AND date=?",
                                (kind, rkey, d)).fetchone()
        keep_time = existing is not None and not existing["time_is_default"]
        keep_text = existing is not None and not existing["text_is_default"]
        new_item = {"kind": kind, "recipe_id": item["recipe_id"], "recipe_name": item["recipe_name"],
                    "portions": info["portions"], "date": d,
                    "time": existing["time"] if keep_time else None,
                    "text": existing["text"] if keep_text else None,
                    "plan_date": info["plan_date"], "plan_slot": info["plan_slot"]}
        tmp: list = []
        _, rid = FP.save_item(conn, new_item, "kookplan", tmp, label or "Kookplan")
        if existing is None:
            warnings.extend(w.replace("staat in het plan", "herinnering staat in het vriezerplan") for w in tmp)
        conn.execute("UPDATE freezer_reminders SET cook_item_id = ?, auto = 0 WHERE id = ?", (item_id, rid))
        keep.append(rid)
    for r in conn.execute("SELECT id, status FROM freezer_reminders WHERE cook_item_id = ?", (item_id,)).fetchall():
        if r["id"] in keep:
            continue
        if r["status"] == "gepland":
            conn.execute("DELETE FROM freezer_reminders WHERE id = ?", (r["id"],))
        else:
            conn.execute("UPDATE freezer_reminders SET cook_item_id = NULL WHERE id = ?", (r["id"],))


def delete_item(conn: Connection, item_id: int) -> None:
    conn.execute("DELETE FROM cook_plan_items WHERE id = ?", (item_id,))
    sync_item_reminders(conn, item_id)


# ---------------------------------------------------------------- import

def _validate_part(raw: Any, item_date: Optional[str], label: str, errors: list, warnings: list) -> Optional[dict]:
    if not isinstance(raw, dict):
        errors.append(f"{label}: moet een object zijn")
        return None
    n = len(errors)
    extra = set(raw) - PART_KEYS
    if extra:
        warnings.append(f"{label}: onbekende velden genegeerd: {', '.join(sorted(extra))}")
    dest = raw.get("bestemming")
    if dest not in DESTINATIONS:
        errors.append(f"{label}: 'bestemming' moet vandaag, bakje, vriezer of over zijn")
        return None
    d = None
    if raw.get("datum") not in (None, ""):
        d = FP._parse_date(raw.get("datum"))
        if not d:
            errors.append(f"{label}: 'datum' is geen geldige datum (JJJJ-MM-DD)")
    slot = raw.get("vak") or None
    if slot is not None and slot not in SLOTS:
        errors.append(f"{label}: 'vak' moet ontbijt, lunch, diner of snack zijn")
    if dest == "vandaag":
        if not slot:
            errors.append(f"{label}: 'vandaag' heeft een 'vak' nodig")
        if d and item_date and d != item_date:
            warnings.append(f"{label}: 'vandaag' gebruikt altijd de kookdatum; datum {d} genegeerd")
        d = item_date
    elif dest == "bakje":
        if not d:
            errors.append(f"{label}: 'bakje' heeft een 'datum' nodig")
        if not slot:
            errors.append(f"{label}: 'bakje' heeft een 'vak' nodig")
    elif dest == "vriezer" and not d and raw.get("datum") in (None, ""):
        warnings.append(f"{label}: vriezer zonder datum, dus alleen een invriezen-herinnering (geen uithalen)")
    if dest == "over":
        portions = _num(raw.get("porties"), f"{label}: 'porties'", errors)
        if portions is None:
            m = _num(raw.get("michael"), f"{label}: 'michael'", errors) or 0
            r = _num(raw.get("rachel"), f"{label}: 'rachel'", errors) or 0
            portions = m + r
        m = r = 0.0
    else:
        m = _num(raw.get("michael"), f"{label}: 'michael'", errors) or 0.0
        r = _num(raw.get("rachel"), f"{label}: 'rachel'", errors) or 0.0
        portions = None
        if raw.get("porties") not in (None, "") and not (m or r):
            errors.append(f"{label}: geef porties per persoon met 'michael' en 'rachel'")
        elif not (m or r) and len(errors) == n:
            errors.append(f"{label}: 'michael' en 'rachel' zijn allebei 0")
    if len(errors) > n:
        return None
    return {"destination": dest, "date": d, "slot": slot if dest != "over" else None,
            "michael": m, "rachel": r, "portions": portions}


def validate_item(conn: Connection, raw: Any, label: str, errors: list, warnings: list) -> Optional[dict]:
    if not isinstance(raw, dict):
        errors.append(f"{label}: moet een object zijn")
        return None
    n = len(errors)
    extra = set(raw) - ITEM_KEYS
    if extra:
        warnings.append(f"{label}: onbekende velden genegeerd: {', '.join(sorted(extra))}")
    d = FP._parse_date(raw.get("datum"))
    if not d:
        errors.append(f"{label}: 'datum' ontbreekt of is geen geldige datum (JJJJ-MM-DD)")
    kind = raw.get("soort")
    if kind not in KINDS:
        errors.append(f"{label}: 'soort' moet \"koken\" of \"klaarzetten\" zijn")
    rec = FP._resolve_recipe(conn, raw.get("recept", raw.get("recept_id")), label, errors)
    if raw.get("verwijderen") is True:
        if len(errors) > n:
            return None
        return {"date": d, "kind": kind, "recipe_id": rec[0], "recipe_name": rec[1], "delete": True}
    total = _num(raw.get("porties"), f"{label}: 'porties'", errors, required=True)
    if total is not None and total <= 0:
        errors.append(f"{label}: 'porties' moet groter dan 0 zijn")
    note = raw.get("notitie")
    if note is not None and not isinstance(note, str):
        errors.append(f"{label}: 'notitie' moet tekst zijn")
    verdeling = raw.get("verdeling", [])
    if not isinstance(verdeling, list):
        errors.append(f"{label}: 'verdeling' moet een lijst zijn")
        verdeling = []
    parts = []
    for j, rp in enumerate(verdeling):
        p = _validate_part(rp, d, f"{label}, verdeling {j + 1}", errors, warnings)
        if p:
            parts.append(p)
    if total and len(errors) == n:
        used = sum((p["portions"] if p["destination"] == "over" else p["michael"] + p["rachel"]) for p in parts)
        if used > total + EPS:
            errors.append(f"{label}: de verdeling is samen {FP.fmt_portions(round(used, 4))} porties, "
                          f"meer dan het totaal van {FP.fmt_portions(total)}")
    if len(errors) > n:
        return None
    return {"date": d, "kind": kind, "recipe_id": rec[0], "recipe_name": rec[1], "portions": total,
            "note": (note or "").strip() or None, "parts": parts, "delete": False}


def save_item(conn: Connection, item: dict, warnings: list, label: str) -> tuple[str, int]:
    key = FP.recipe_key(item["recipe_id"], item["recipe_name"])
    row = conn.execute("SELECT id FROM cook_plan_items WHERE date=? AND recipe_key=? AND kind=?",
                       (item["date"], key, item["kind"])).fetchone()
    stamp = FP._stamp()
    if row is None:
        item_id = conn.execute(
            """INSERT INTO cook_plan_items (date, kind, recipe_id, recipe_name, recipe_key, portions, note)
               VALUES (?,?,?,?,?,?,?)""",
            (item["date"], item["kind"], item["recipe_id"], item["recipe_name"], key, item["portions"],
             item["note"])).lastrowid
        action = "aangemaakt"
    else:
        item_id = row["id"]
        conn.execute("UPDATE cook_plan_items SET recipe_name=?, portions=?, note=?, updated_at=? WHERE id=?",
                     (item["recipe_name"], item["portions"], item["note"], stamp, item_id))
        conn.execute("DELETE FROM cook_plan_parts WHERE item_id = ?", (item_id,))
        action = "bijgewerkt"
    for i, p in enumerate(item["parts"]):
        conn.execute(
            """INSERT INTO cook_plan_parts (item_id, sort_order, destination, date, slot, michael, rachel, portions)
               VALUES (?,?,?,?,?,?,?,?)""",
            (item_id, i, p["destination"], p["date"], p["slot"], p["michael"], p["rachel"], p["portions"]))
    sync_item_reminders(conn, item_id, warnings, label)
    return action, item_id


def import_cook_plan(conn: Connection, payload: Any, res: dict) -> None:
    errors, warnings = res["fouten"], res["waarschuwingen"]
    raw_list = payload.get("kookplan") if isinstance(payload, dict) else payload
    if not isinstance(raw_list, list) or not raw_list:
        errors.append('Verwacht {"kookplan": [...]} met minstens één kookmoment')
        return
    items, seen = [], {}
    for i, raw in enumerate(raw_list):
        label = f"Kookmoment {i + 1}"
        item = validate_item(conn, raw, label, errors, warnings)
        if item:
            key = (item["date"], FP.recipe_key(item["recipe_id"], item["recipe_name"]), item["kind"])
            if key in seen:
                warnings.append(f"{label}: zelfde datum, recept en soort als kookmoment {seen[key] + 1}; de laatste telt")
                items[seen[key]] = None
            seen[key] = len(items)
            items.append((label, item))
    if errors:
        return
    replace_days = isinstance(payload, dict) and payload.get("vervang_dagen") is True
    if replace_days:
        days = sorted({it["date"] for e in items if e for _, it in [e]})
        keys = {(it["date"], FP.recipe_key(it["recipe_id"], it["recipe_name"]), it["kind"])
                for e in items if e for _, it in [e]}
        for r in conn.execute(f"SELECT * FROM cook_plan_items WHERE date IN ({','.join('?' * len(days))})",
                              days).fetchall():
            if (r["date"], r["recipe_key"], r["kind"]) not in keys:
                delete_item(conn, r["id"])
                res["bijgewerkt"].append(f"Verwijderd (vervang_dagen): {r['kind']} {r['recipe_name']} op {r['date']}")
    for entry in items:
        if entry is None:
            continue
        label, item = entry
        if item["delete"]:
            row = conn.execute("SELECT id FROM cook_plan_items WHERE date=? AND recipe_key=? AND kind=?",
                               (item["date"], FP.recipe_key(item["recipe_id"], item["recipe_name"]),
                                item["kind"])).fetchone()
            if row:
                delete_item(conn, row["id"])
                res["bijgewerkt"].append(f"{label}: verwijderd ({item['kind']} {item['recipe_name']} op {item['date']})")
            else:
                res["overgeslagen"].append(f"{label}: niets om te verwijderen")
            continue
        action, item_id = save_item(conn, item, warnings, label)
        row = conn.execute("SELECT * FROM cook_plan_items WHERE id = ?", (item_id,)).fetchone()
        res[action].append(f"{label}: {row['kind']} {row['recipe_name']} op {row['date']} "
                           f"({FP.fmt_portions(row['portions'])} porties)")
        res["items"].append(item_out(conn, row))


# ---------------------------------------------------------------- Home, export, reminder

def home_block(conn: Connection, today: date) -> Optional[dict]:
    items = list_between(conn, today.isoformat(), today.isoformat())
    if not items:
        return None
    return {"datum": today.isoformat(),
            "koken": [i for i in items if i["soort"] == "koken"],
            "klaarzetten": [i for i in items if i["soort"] == "klaarzetten"]}


def export_part(conn: Connection, ws: str) -> dict:
    end = (date.fromisoformat(ws) + timedelta(days=6)).isoformat()
    return {
        "week_start": ws, "week_eind": end,
        "uitleg": "Kookmomenten per datum. soort: koken of klaarzetten. verdeling: bestemming vandaag (met vak), "
                  "bakje (datum + vak), vriezer (datum + optioneel vak) of over. porties per bestemming is "
                  "michael + rachel. over: porties zonder bestemming. klaar: afgevinkt op Home.",
        "kookmomenten": [{k: v for k, v in i.items() if k not in ("regels", "bakjes")} for i in list_between(conn, ws, end)],
    }


def _open_prep_text(items: list[dict]) -> str:
    parts = []
    for i in items:
        name = i["recept"][:1].lower() + i["recept"][1:] if i["recept"] else "?"
        if i["bakjes"]:
            parts.append(f"{name} ({i['bakjes']} bakje{'s' if i['bakjes'] != 1 else ''})")
        else:
            parts.append(f"{name} ({FP.fmt_portions(i['porties'])} porties)")
    return "Nog klaarzetten voor morgen: " + ", ".join(parts)


def prep_reminder_job(conn: Connection) -> Optional[dict]:
    """Once a day at the set time (catch-up up to 2 hours): push if today's
    'klaarzetten' moments are not all ticked. Returns the result or None."""
    now = FP._now()
    today = now.date().isoformat()
    t = klaarzetten_time(conn)
    moment = f"{today} {t}"
    if FP._stamp(now) < moment or FP._stamp(now - FP.CATCH_UP) > moment:
        return None
    last = conn.execute("SELECT value FROM app_settings WHERE key = ?", (SENT_KEY,)).fetchone()
    if last and last[0] == today:
        return None
    conn.execute("INSERT INTO app_settings (key, value) VALUES (?, ?) "
                 "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (SENT_KEY, today))
    conn.commit()
    open_items = [i for i in list_between(conn, today, today) if i["soort"] == "klaarzetten" and not i["klaar"]]
    if not open_items:
        return {"verstuurd": False}
    result = FP.send_to_all(conn, {"title": "Klaarzetten voor morgen", "body": _open_prep_text(open_items),
                                   "url": "/", "tag": f"klaarzetten-{today}"}, kind="klaarzetten")
    return {"verstuurd": True, **result}


FP.EXTRA_TICK_JOBS.append(prep_reminder_job)
notifications.register("klaarzetten", "Klaarzetten voor morgen",
                       "Melding als er voor morgen nog iets klaargezet moet worden", 30, "klaarzetten")


# ---------------------------------------------------------------- endpoints

@router.get("")
def read_range(van: Optional[str] = None, tot: Optional[str] = None, conn: Connection = Depends(get_db)):
    start = FP._parse_date(van) if van else FP._now().date().isoformat()
    end = FP._parse_date(tot) if tot else start
    if not start or not end:
        raise HTTPException(400, "van/tot moeten JJJJ-MM-DD zijn")
    return {"van": start, "tot": end, "kookmomenten": list_between(conn, start, end)}


@router.post("/{item_id:int}/klaar")
def set_done(item_id: int, payload: dict = Body(...), conn: Connection = Depends(get_db)):
    row = conn.execute("SELECT * FROM cook_plan_items WHERE id = ?", (item_id,)).fetchone()
    if not row:
        raise HTTPException(404, "Kookmoment niet gevonden")
    done = bool(payload.get("klaar", True))
    who = payload.get("persoon") if payload.get("persoon") in ("michael", "rachel") else None
    conn.execute("UPDATE cook_plan_items SET done=?, done_at=?, done_by=?, updated_at=? WHERE id=?",
                 (int(done), FP._stamp() if done else None, who if done else None, FP._stamp(), item_id))
    conn.commit()
    return item_out(conn, conn.execute("SELECT * FROM cook_plan_items WHERE id = ?", (item_id,)).fetchone())


@router.delete("/{item_id:int}", status_code=204)
def remove(item_id: int, conn: Connection = Depends(get_db)):
    if not conn.execute("SELECT 1 FROM cook_plan_items WHERE id = ?", (item_id,)).fetchone():
        raise HTTPException(404, "Kookmoment niet gevonden")
    delete_item(conn, item_id)
    conn.commit()
