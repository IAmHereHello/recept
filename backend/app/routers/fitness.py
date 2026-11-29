"""Fitness tracker: workout schemas per person, live logging in the gym,
history, exercise preferences, plus the JSON import and export parts used by
the Claude skill that writes the schemas.

Rules (also in the report for the skill):
- Each person has at most one active schema. Importing a new one switches the
  old one off; it is kept with its log.
- Rotation: the next workout is the one after the last workout with status
  'gedaan' in the active schema (in A, B, C order, wrapping around). With
  none done yet it is the first one. 'niet_afgemaakt' does not move the queue.
- 'gedaan' = at least half of all planned strength sets ticked off (a workout
  with only cardio: at least one cardio part ticked off). Otherwise the user
  can still save it as 'niet_afgemaakt'.
- A 'gedaan' workout adds one "Sportschool" point entry for that person on
  that date, unless one already exists. Deleting the workout deletes only the
  entry it created itself.
- Previous values are looked up per person by exercise name (also across
  schemas): the ticked sets of the most recent finished workout in which that
  exercise (or alternative) had at least one ticked set. Without history, or
  when an update import changed the start weight/reps after that workout,
  the start weight and the top of the reps range are used.

Weeks run Sunday..Saturday. Same trust model as the rest of the app: no auth
here, the whole site sits behind Cloudflare Access.
"""
import math
import re
from datetime import date, datetime, timedelta, timezone
from sqlite3 import Connection
from typing import Any, Optional

from fastapi import APIRouter, Body, Depends, HTTPException

from app.database import get_db
from app.routers import points
from app.routers.weight import week_start

router = APIRouter(prefix="/fitness", tags=["fitness"])

PEOPLE = ("michael", "rachel")
NAMES = {"michael": "Michael", "rachel": "Rachel"}
DEFAULT_REST = 90
MAX_ALTERNATIVES = 2
EXPORT_WEEKS = 5
THUMB_OUT = {1: "omhoog", -1: "omlaag", None: None}
THUMB_IN = {"omhoog": 1, "omlaag": -1, None: None, 1: 1, -1: -1}


def _today() -> date:
    # Indirection so tests can freeze "today" via monkeypatch.
    return date.today()


def _now() -> str:
    # UTC with offset: sorts correctly as text and parses in the browser.
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _clean(text) -> Optional[str]:
    if text is None:
        return None
    text = " ".join(str(text).split())
    return text or None


def _person(value: str) -> str:
    p = str(value or "").strip().lower()
    if p not in PEOPLE:
        raise HTTPException(404, "Onbekende persoon (michael of rachel)")
    return p


def _round_half(x: float) -> float:
    return math.floor(x * 2 + 0.5) / 2


def reps_text(lo: Optional[int], hi: Optional[int]) -> Optional[str]:
    if lo is None and hi is None:
        return None
    if lo is None or lo == hi:
        return str(hi)
    return f"{lo}-{hi}"


def _minutes_between(a: Optional[str], b: Optional[str]) -> Optional[int]:
    if not a or not b:
        return None
    try:
        return max(0, round((datetime.fromisoformat(b) - datetime.fromisoformat(a)).total_seconds() / 60))
    except ValueError:
        return None


# ---------------------------------------------------------------- schema read

def active_schema(conn: Connection, person: str):
    return conn.execute("SELECT * FROM fit_schemas WHERE person = ? AND active = 1", (person,)).fetchone()


def _workouts(conn: Connection, schema_id: int) -> list:
    return conn.execute(
        "SELECT * FROM fit_workouts WHERE schema_id = ? ORDER BY sort_order, id", (schema_id,)).fetchall()


def _items(conn: Connection, workout_id: int) -> list:
    return conn.execute(
        "SELECT * FROM fit_items WHERE workout_id = ? ORDER BY sort_order, id", (workout_id,)).fetchall()


def _alternatives(conn: Connection, item_id: int) -> list:
    return conn.execute(
        "SELECT * FROM fit_alternatives WHERE item_id = ? ORDER BY sort_order, id", (item_id,)).fetchall()


def item_out(conn: Connection, it) -> dict:
    if it["kind"] == "cardio":
        return {"id": it["id"], "soort": "cardio", "naam": it["name"], "minuten": it["minutes"],
                "rol": it["role"], "afstand": it["distance_km"]}
    return {
        "id": it["id"], "soort": "kracht", "naam": it["name"], "uitleg": it["explanation"],
        "video": it["video_url"], "sets": it["sets"], "herhalingen": reps_text(it["reps_min"], it["reps_max"]),
        "gewicht": it["weight_kg"], "rust": it["rest_seconds"],
        "alternatieven": [{"id": a["id"], "naam": a["name"], "uitleg": a["explanation"], "video": a["video_url"],
                           "gewicht": a["weight_kg"]} for a in _alternatives(conn, it["id"])],
    }


def schema_out(conn: Connection, s) -> Optional[dict]:
    if not s:
        return None
    return {
        "id": s["id"], "persoon": s["person"], "naam": s["name"], "startdatum": s["start_date"],
        "actief": bool(s["active"]),
        "workouts": [{"id": w["id"], "code": w["code"], "naam": w["name"],
                      "onderdelen": [item_out(conn, i) for i in _items(conn, w["id"])]}
                     for w in _workouts(conn, s["id"])],
    }


def next_workout(conn: Connection, schema_id: int):
    """The workout after the last 'gedaan' one in this schema (wrapping), else the first."""
    ws = _workouts(conn, schema_id)
    if not ws:
        return None
    last = conn.execute(
        """SELECT workout_id, workout_code FROM fit_sessions WHERE schema_id = ? AND status = 'gedaan'
           ORDER BY finished_at DESC, id DESC LIMIT 1""", (schema_id,)).fetchone()
    if not last:
        return ws[0]
    for i, w in enumerate(ws):
        if w["id"] == last["workout_id"] or (last["workout_id"] is None and w["code"] == last["workout_code"]):
            return ws[(i + 1) % len(ws)]
    return ws[0]


def open_session(conn: Connection, person: str):
    return conn.execute("SELECT * FROM fit_sessions WHERE person = ? AND status = 'bezig'", (person,)).fetchone()


def _set_counts(conn: Connection, session_id: int) -> tuple[int, int]:
    row = conn.execute(
        """SELECT COUNT(st.id) AS total, COALESCE(SUM(st.done), 0) AS done FROM fit_sets st
           JOIN fit_session_items si ON si.id = st.session_item_id
           WHERE si.session_id = ? AND si.kind = 'kracht'""", (session_id,)).fetchone()
    return row["done"], row["total"]


def person_summary(conn: Connection, person: str) -> dict:
    """Card data for /fitness and Home: active schema, next workout, open workout."""
    s = active_schema(conn, person)
    nxt = next_workout(conn, s["id"]) if s else None
    op = open_session(conn, person)
    lopend = None
    if op:
        done, total = _set_counts(conn, op["id"])
        lopend = {"id": op["id"], "code": op["workout_code"], "naam": op["workout_name"],
                  "gestart": op["started_at"], "sets_afgevinkt": done, "sets_totaal": total}
    return {
        "persoon": person, "naam": NAMES[person],
        "schema": None if not s else {
            "id": s["id"], "naam": s["name"], "startdatum": s["start_date"],
            "workouts": [{"id": w["id"], "code": w["code"], "naam": w["name"]} for w in _workouts(conn, s["id"])],
        },
        "volgende": None if not nxt else {
            "id": nxt["id"], "code": nxt["code"], "naam": nxt["name"],
            "onderdelen": [
                {"soort": i["kind"], "naam": i["name"],
                 "kort": (f"{i['sets']}×{reps_text(i['reps_min'], i['reps_max'])}" if i["kind"] == "kracht"
                          else f"{_fmt_num(i['minutes'])} min")}
                for i in _items(conn, nxt["id"])],
        },
        "lopend": lopend,
    }


def _fmt_num(x) -> str:
    if x is None:
        return ""
    return str(int(x)) if float(x).is_integer() else str(x).replace(".", ",")


@router.get("/overzicht")
def overview(conn: Connection = Depends(get_db)):
    return {"personen": [person_summary(conn, p) for p in PEOPLE]}


@router.get("/schema/{person}")
def get_schema(person: str, conn: Connection = Depends(get_db)):
    p = _person(person)
    return {"schema": schema_out(conn, active_schema(conn, p))}


# ---------------------------------------------------------------- previous values

def previous_sets(conn: Connection, person: str, name: str, before_session: Optional[int] = None):
    """Ticked sets of the most recent finished workout where this exercise had
    at least one ticked set, as ([(weight, reps), ...], finished_at)."""
    row = conn.execute(
        """SELECT si.id, s.finished_at FROM fit_session_items si JOIN fit_sessions s ON s.id = si.session_id
           WHERE s.person = ? AND s.status IN ('gedaan','niet_afgemaakt') AND si.kind = 'kracht'
             AND lower(si.name) = lower(?) AND s.id IS NOT ?
             AND EXISTS (SELECT 1 FROM fit_sets st WHERE st.session_item_id = si.id AND st.done = 1)
           ORDER BY s.finished_at DESC, s.id DESC LIMIT 1""",
        (person, name, before_session)).fetchone()
    if not row:
        return [], None
    sets = conn.execute(
        "SELECT weight_kg, reps FROM fit_sets WHERE session_item_id = ? AND done = 1 ORDER BY set_no",
        (row["id"],)).fetchall()
    return [(s["weight_kg"], s["reps"]) for s in sets], row["finished_at"]


def prefill(conn: Connection, person: str, name: str, n_sets: int, start_weight, reps_min, reps_max,
            start_changed_at: Optional[str]) -> tuple[list[tuple], str]:
    """Values for n_sets sets, plus where they came from ('vorige_keer' / 'start')."""
    prev, when = previous_sets(conn, person, name)
    if prev and not (start_changed_at and start_changed_at > when):
        return [prev[min(i, len(prev) - 1)] for i in range(n_sets)], "vorige_keer"
    reps = reps_max if reps_max is not None else reps_min
    return [(start_weight, reps)] * n_sets, "start"


# ---------------------------------------------------------------- sessions

def _session_row(conn: Connection, session_id: int):
    s = conn.execute("SELECT * FROM fit_sessions WHERE id = ?", (session_id,)).fetchone()
    if not s:
        raise HTTPException(404, "Workout niet gevonden")
    return s


def session_out(conn: Connection, session_id: int) -> dict:
    s = _session_row(conn, session_id)
    done, total = _set_counts(conn, session_id)
    parts = []
    for si in conn.execute(
            "SELECT * FROM fit_session_items WHERE session_id = ? ORDER BY sort_order, id", (session_id,)).fetchall():
        part = {"id": si["id"], "soort": si["kind"], "gepland": si["planned_name"], "naam": si["name"],
                "gewisseld": si["alternative_id"] is not None or si["name"] != si["planned_name"],
                "duim": THUMB_OUT.get(si["thumb"])}
        item = conn.execute("SELECT * FROM fit_items WHERE id = ?", (si["item_id"],)).fetchone() if si["item_id"] else None
        if si["kind"] == "cardio":
            part.update({"rol": si["role"], "gepland_minuten": si["planned_minutes"], "minuten": si["minutes"],
                         "afstand": si["distance_km"], "afgevinkt": bool(si["done"])})
        else:
            alts = _alternatives(conn, item["id"]) if item else []
            current = next((a for a in alts if a["id"] == si["alternative_id"]), None)
            src = current or item
            part.update({
                "herhalingen": reps_text(si["reps_min"], si["reps_max"]), "rust": si["rest_seconds"],
                "alternatief_id": si["alternative_id"],
                "uitleg": src["explanation"] if src else None, "video": src["video_url"] if src else None,
                "keuzes": ([{"alternatief_id": None, "naam": item["name"], "gewicht": item["weight_kg"]}] if item else [])
                + [{"alternatief_id": a["id"], "naam": a["name"], "gewicht": a["weight_kg"]} for a in alts],
                "sets": [{"id": st["id"], "set": st["set_no"], "gewicht": st["weight_kg"], "herhalingen": st["reps"],
                          "afgevinkt": bool(st["done"])}
                         for st in conn.execute("SELECT * FROM fit_sets WHERE session_item_id = ? ORDER BY set_no",
                                                (si["id"],)).fetchall()],
            })
        parts.append(part)
    return {
        "id": s["id"], "persoon": s["person"], "naam_persoon": NAMES[s["person"]], "status": s["status"],
        "schema": {"id": s["schema_id"], "naam": s["schema_name"]},
        "workout": {"id": s["workout_id"], "code": s["workout_code"], "naam": s["workout_name"]},
        "datum": s["workout_date"], "gestart": s["started_at"], "afgerond": s["finished_at"],
        "duur_min": _minutes_between(s["started_at"], s["finished_at"]),
        "sets_afgevinkt": done, "sets_totaal": total, "gedaan_vanaf": math.ceil(total / 2),
        "punten_invoer_id": s["point_entry_id"],
        "onderdelen": parts,
    }


def start_session(conn: Connection, person: str, workout_id: Optional[int] = None) -> tuple[int, bool]:
    """Start a workout (default: the next one). Returns (session id, already_open)."""
    op = open_session(conn, person)
    if op:
        return op["id"], True
    s = active_schema(conn, person)
    if not s:
        raise HTTPException(422, f"{NAMES[person]} heeft nog geen schema")
    if workout_id is not None:
        w = conn.execute("SELECT * FROM fit_workouts WHERE id = ? AND schema_id = ?", (workout_id, s["id"])).fetchone()
        if not w:
            raise HTTPException(404, "Deze workout hoort niet bij het actieve schema")
    else:
        w = next_workout(conn, s["id"])
        if not w:
            raise HTTPException(422, "Het schema heeft geen workouts")
    sid = conn.execute(
        """INSERT INTO fit_sessions (person, schema_id, workout_id, schema_name, workout_code, workout_name,
           workout_date, started_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (person, s["id"], w["id"], s["name"], w["code"], w["name"], _today().isoformat(), _now())).lastrowid
    for it in _items(conn, w["id"]):
        if it["kind"] == "cardio":
            conn.execute(
                """INSERT INTO fit_session_items (session_id, item_id, sort_order, kind, planned_name, name, role,
                   planned_minutes, minutes, distance_km) VALUES (?, ?, ?, 'cardio', ?, ?, ?, ?, ?, ?)""",
                (sid, it["id"], it["sort_order"], it["name"], it["name"], it["role"], it["minutes"], it["minutes"],
                 it["distance_km"]))
            continue
        siid = conn.execute(
            """INSERT INTO fit_session_items (session_id, item_id, sort_order, kind, planned_name, name, reps_min,
               reps_max, rest_seconds) VALUES (?, ?, ?, 'kracht', ?, ?, ?, ?, ?)""",
            (sid, it["id"], it["sort_order"], it["name"], it["name"], it["reps_min"], it["reps_max"],
             it["rest_seconds"])).lastrowid
        values, _ = prefill(conn, person, it["name"], it["sets"] or 1, it["weight_kg"], it["reps_min"],
                            it["reps_max"], it["start_changed_at"])
        for n, (wkg, reps) in enumerate(values, start=1):
            conn.execute("INSERT INTO fit_sets (session_item_id, set_no, weight_kg, reps) VALUES (?, ?, ?, ?)",
                         (siid, n, wkg, reps))
    return sid, False


@router.post("/sessies", status_code=201)
def create_session(body: dict = Body(...), conn: Connection = Depends(get_db)):
    person = _person(body.get("persoon"))
    wid = body.get("workout_id")
    if wid is not None and (isinstance(wid, bool) or not isinstance(wid, int)):
        raise HTTPException(422, "workout_id moet een getal zijn")
    sid, existed = start_session(conn, person, wid)
    conn.commit()
    return {**session_out(conn, sid), "al_bezig": existed}


@router.get("/sessies/{session_id}")
def get_session(session_id: int, conn: Connection = Depends(get_db)):
    return session_out(conn, session_id)


def _require_open(s):
    if s["status"] != "bezig":
        raise HTTPException(409, "Deze workout is al afgerond")


def _session_of_item(conn: Connection, si_id: int):
    si = conn.execute("SELECT * FROM fit_session_items WHERE id = ?", (si_id,)).fetchone()
    if not si:
        raise HTTPException(404, "Onderdeel niet gevonden")
    return si, _session_row(conn, si["session_id"])


def _weight_value(v) -> Optional[float]:
    if v is None or v == "":
        return None
    if isinstance(v, bool):
        raise HTTPException(422, "Gewicht moet een getal zijn")
    try:
        v = float(str(v).replace(",", "."))
    except ValueError:
        raise HTTPException(422, "Gewicht moet een getal zijn")
    if v < 0 or v > 500:
        raise HTTPException(422, "Gewicht moet tussen 0 en 500 kg liggen")
    return _round_half(v)


def _int_value(v, label: str, lo: int, hi: int) -> int:
    if isinstance(v, bool):
        raise HTTPException(422, f"{label} moet een heel getal zijn")
    try:
        f = float(str(v).replace(",", "."))
    except (TypeError, ValueError):
        raise HTTPException(422, f"{label} moet een heel getal zijn")
    if not f.is_integer() or f < lo or f > hi:
        raise HTTPException(422, f"{label} moet een heel getal van {lo} t/m {hi} zijn")
    return int(f)


@router.put("/sets/{set_id}")
def update_set(set_id: int, body: dict = Body(...), conn: Connection = Depends(get_db)):
    st = conn.execute("SELECT * FROM fit_sets WHERE id = ?", (set_id,)).fetchone()
    if not st:
        raise HTTPException(404, "Set niet gevonden")
    _, s = _session_of_item(conn, st["session_item_id"])
    _require_open(s)
    weight, reps, done = st["weight_kg"], st["reps"], st["done"]
    if "gewicht" in body:
        weight = _weight_value(body["gewicht"])
    if "herhalingen" in body:
        reps = _int_value(body["herhalingen"], "Herhalingen", 0, 100)
    done_at = st["done_at"]
    if "afgevinkt" in body:
        new_done = 1 if body["afgevinkt"] else 0
        if new_done and not done:
            done_at = _now()
        if not new_done:
            done_at = None
        done = new_done
    conn.execute("UPDATE fit_sets SET weight_kg = ?, reps = ?, done = ?, done_at = ? WHERE id = ?",
                 (weight, reps, done, done_at, set_id))
    conn.commit()
    d, t = _set_counts(conn, s["id"])
    return {"id": set_id, "gewicht": weight, "herhalingen": reps, "afgevinkt": bool(done),
            "sets_afgevinkt": d, "sets_totaal": t}


@router.post("/onderdelen/{si_id}/wissel")
def switch_alternative(si_id: int, body: dict = Body(...), conn: Connection = Depends(get_db)):
    """Log this exercise as an alternative (or back to the original). Sets that
    are not ticked yet get the previous values of the new choice."""
    si, s = _session_of_item(conn, si_id)
    _require_open(s)
    if si["kind"] != "kracht" or not si["item_id"]:
        raise HTTPException(422, "Hier valt niets te wisselen")
    item = conn.execute("SELECT * FROM fit_items WHERE id = ?", (si["item_id"],)).fetchone()
    alt_id = body.get("alternatief_id")
    if alt_id is None:
        name, weight, changed = item["name"], item["weight_kg"], item["start_changed_at"]
    else:
        alt = conn.execute("SELECT * FROM fit_alternatives WHERE id = ? AND item_id = ?", (alt_id, item["id"])).fetchone()
        if not alt:
            raise HTTPException(404, "Alternatief niet gevonden")
        name, weight, changed = alt["name"], alt["weight_kg"], alt["start_changed_at"]
    conn.execute("UPDATE fit_session_items SET name = ?, alternative_id = ? WHERE id = ?", (name, alt_id, si_id))
    open_sets = conn.execute(
        "SELECT id FROM fit_sets WHERE session_item_id = ? ORDER BY set_no", (si_id,)).fetchall()
    values, _ = prefill(conn, s["person"], name, len(open_sets), weight, si["reps_min"], si["reps_max"], changed)
    for st, (wkg, reps) in zip(open_sets, values):
        conn.execute("UPDATE fit_sets SET weight_kg = ?, reps = ? WHERE id = ? AND done = 0", (wkg, reps, st["id"]))
    conn.commit()
    return session_out(conn, s["id"])


@router.put("/onderdelen/{si_id}")
def update_part(si_id: int, body: dict = Body(...), conn: Connection = Depends(get_db)):
    """Cardio values / tick, and the thumb (the thumb may also change after finishing)."""
    si, s = _session_of_item(conn, si_id)
    sets_cardio = {"minuten", "afstand", "afgevinkt"} & set(body)
    if sets_cardio:
        _require_open(s)
        if si["kind"] != "cardio":
            raise HTTPException(422, "Minuten, afstand en afvinken gelden hier alleen voor cardio")
    minutes, dist, done, thumb = si["minutes"], si["distance_km"], si["done"], si["thumb"]
    if "minuten" in body:
        minutes = None if body["minuten"] in (None, "") else _num_range(body["minuten"], "Minuten", 0, 300)
    if "afstand" in body:
        dist = None if body["afstand"] in (None, "") else _num_range(body["afstand"], "Afstand", 0, 200)
    if "afgevinkt" in body:
        done = 1 if body["afgevinkt"] else 0
    if "duim" in body:
        if body["duim"] not in THUMB_IN:
            raise HTTPException(422, "duim moet 'omhoog', 'omlaag' of null zijn")
        thumb = THUMB_IN[body["duim"]]
    conn.execute("UPDATE fit_session_items SET minutes = ?, distance_km = ?, done = ?, thumb = ? WHERE id = ?",
                 (minutes, dist, done, thumb, si_id))
    conn.commit()
    return {"id": si_id, "minuten": minutes, "afstand": dist, "afgevinkt": bool(done), "duim": THUMB_OUT[thumb]}


def _num_range(v, label, lo, hi) -> float:
    try:
        f = float(str(v).replace(",", "."))
    except ValueError:
        raise HTTPException(422, f"{label} moet een getal zijn")
    if isinstance(v, bool) or f < lo or f > hi:
        raise HTTPException(422, f"{label} moet tussen {lo} en {hi} liggen")
    return round(f, 2)


def counts_as_done(conn: Connection, session_id: int) -> tuple[bool, int, int]:
    done, total = _set_counts(conn, session_id)
    if total:
        return done * 2 >= total, done, total
    cardio = conn.execute(
        "SELECT COUNT(*) FROM fit_session_items WHERE session_id = ? AND kind = 'cardio' AND done = 1",
        (session_id,)).fetchone()[0]
    return cardio > 0, done, total


def _sportschool(conn: Connection):
    return conn.execute("SELECT * FROM point_activities WHERE name = 'Sportschool' COLLATE NOCASE").fetchone()


def award_points(conn: Connection, session_id: int) -> dict:
    """One Sportschool entry per person per date, created by a 'gedaan' workout."""
    s = _session_row(conn, session_id)
    act = _sportschool(conn)
    if not act:
        return {"toegevoegd": False, "uitleg": "Geen punten: de activiteit 'Sportschool' bestaat niet (meer)."}
    if not act["active"]:
        return {"toegevoegd": False, "uitleg": "Geen punten: de activiteit 'Sportschool' staat uit."}
    existing = conn.execute(
        """SELECT id FROM point_entries WHERE kind = 'activiteit' AND person = ? AND entry_date = ?
           AND (activity_id = ? OR activity_name = 'Sportschool' COLLATE NOCASE)""",
        (s["person"], s["workout_date"], act["id"])).fetchone()
    if existing:
        return {"toegevoegd": False, "uitleg": "Er stond vandaag al een Sportschool-invoer, dus geen tweede."}
    note = f"Workout {s['workout_code']}" + (f", {s['schema_name']}" if s["schema_name"] else "")
    eid = points.insert_activity_entry(conn, s["person"], act, date.fromisoformat(s["workout_date"]), note, None,
                                       "handmatig")
    conn.execute("UPDATE fit_sessions SET point_entry_id = ? WHERE id = ?", (eid, session_id))
    newly = points.refresh_milestones(conn)
    return {"toegevoegd": True, "punten": act["points"], "invoer_id": eid,
            "uitleg": f"+{act['points']} punten (Sportschool)", "nieuw_ontgrendeld": newly}


@router.post("/sessies/{session_id}/afronden")
def finish_session(session_id: int, body: dict = Body(default={}), conn: Connection = Depends(get_db)):
    s = _session_row(conn, session_id)
    _require_open(s)
    ok, done, total = counts_as_done(conn, session_id)
    if not ok and not (body or {}).get("toch_opslaan"):
        # Nothing changed: the page asks whether to save it as 'niet afgemaakt'.
        return {"bevestigen": True, "sets_afgevinkt": done, "sets_totaal": total, "nodig": math.ceil(total / 2)}
    status = "gedaan" if ok else "niet_afgemaakt"
    conn.execute("UPDATE fit_sessions SET status = ?, finished_at = ? WHERE id = ?", (status, _now(), session_id))
    pts = award_points(conn, session_id) if ok else {"toegevoegd": False,
                                                      "uitleg": "Niet afgemaakt: telt niet voor punten."}
    conn.commit()
    return {"bevestigen": False, "sessie": session_out(conn, session_id), "punten": pts}


@router.delete("/sessies/{session_id}", status_code=204)
def delete_session(session_id: int, conn: Connection = Depends(get_db)):
    s = _session_row(conn, session_id)
    if s["point_entry_id"]:
        conn.execute("DELETE FROM point_entries WHERE id = ?", (s["point_entry_id"],))
    conn.execute("DELETE FROM fit_sessions WHERE id = ?", (session_id,))
    if s["point_entry_id"]:
        # Another finished workout of that person on that day takes the points over.
        other = conn.execute(
            """SELECT id FROM fit_sessions WHERE person = ? AND workout_date = ? AND status = 'gedaan'
               AND point_entry_id IS NULL ORDER BY finished_at LIMIT 1""",
            (s["person"], s["workout_date"])).fetchone()
        if other:
            award_points(conn, other["id"])
    conn.commit()


# ---------------------------------------------------------------- history

def _history_item(conn: Connection, s) -> dict:
    done, total = _set_counts(conn, s["id"])
    return {"id": s["id"], "datum": s["workout_date"], "code": s["workout_code"], "naam": s["workout_name"],
            "schema": s["schema_name"], "status": s["status"], "sets_afgevinkt": done, "sets_totaal": total,
            "duur_min": _minutes_between(s["started_at"], s["finished_at"]),
            "punten": s["point_entry_id"] is not None}


@router.get("/geschiedenis/{person}")
def history(person: str, conn: Connection = Depends(get_db)):
    p = _person(person)
    rows = conn.execute(
        """SELECT * FROM fit_sessions WHERE person = ? AND status != 'bezig'
           ORDER BY workout_date DESC, finished_at DESC, id DESC""", (p,)).fetchall()
    names = [r["name"] for r in conn.execute(
        """SELECT si.name, MAX(s.finished_at) AS last FROM fit_session_items si
           JOIN fit_sessions s ON s.id = si.session_id
           WHERE s.person = ? AND s.status != 'bezig' AND si.kind = 'kracht'
           GROUP BY lower(si.name) ORDER BY si.name COLLATE NOCASE""", (p,)).fetchall()]
    return {"persoon": p, "workouts": [_history_item(conn, r) for r in rows], "oefeningen": names}


def _better(a: tuple, b: Optional[tuple]) -> bool:
    """Best set: heaviest weight, then most reps (body weight counts as 0 kg)."""
    if b is None:
        return True
    return ((a[0] or 0), (a[1] or 0)) > ((b[0] or 0), (b[1] or 0))


@router.get("/oefening/{person}")
def exercise_detail(person: str, naam: str, limit: int = 10, conn: Connection = Depends(get_db)):
    p = _person(person)
    rows = conn.execute(
        """SELECT si.id, si.name, si.planned_name, s.id AS sid, s.workout_date, s.workout_code, s.finished_at
           FROM fit_session_items si JOIN fit_sessions s ON s.id = si.session_id
           WHERE s.person = ? AND s.status != 'bezig' AND si.kind = 'kracht' AND lower(si.name) = lower(?)
           ORDER BY s.workout_date DESC, s.finished_at DESC""", (p, _clean(naam) or "")).fetchall()
    times, best = [], None
    for r in rows:
        sets = conn.execute("SELECT weight_kg, reps FROM fit_sets WHERE session_item_id = ? AND done = 1 ORDER BY set_no",
                            (r["id"],)).fetchall()
        if not sets:
            continue
        for st in sets:
            if _better((st["weight_kg"], st["reps"]), best and (best["gewicht"], best["herhalingen"])):
                best = {"gewicht": st["weight_kg"], "herhalingen": st["reps"], "datum": r["workout_date"]}
        if len(times) < limit:
            times.append({"sessie_id": r["sid"], "datum": r["workout_date"], "workout": r["workout_code"],
                          "als_alternatief_voor": r["planned_name"] if r["planned_name"] != r["name"] else None,
                          "sets": [{"gewicht": st["weight_kg"], "herhalingen": st["reps"]} for st in sets]})
    return {"persoon": p, "naam": rows[0]["name"] if rows else _clean(naam), "keren": times, "beste_set": best}


# ---------------------------------------------------------------- exercise preferences

PREF_KINDS = ("fijn", "liever_niet")


def list_fit_preferences(conn: Connection) -> dict:
    out = {k: [] for k in PREF_KINDS}
    for r in conn.execute("SELECT * FROM fit_preferences ORDER BY noted_on, id").fetchall():
        out[r["kind"]].append({"id": r["id"], "soort": r["kind"], "tekst": r["text"], "wie": r["who"],
                               "datum": r["noted_on"]})
    return out


def _pref_values(body: dict, existing=None) -> tuple:
    kind = str(body.get("soort") or (existing["kind"] if existing else "")).strip().lower().replace(" ", "_")
    if kind not in PREF_KINDS:
        raise HTTPException(422, "soort moet 'fijn' of 'liever_niet' zijn")
    text = _clean(body.get("tekst")) if "tekst" in body else (existing["text"] if existing else None)
    if not text:
        raise HTTPException(422, "Tekst ontbreekt")
    who = str(body.get("wie") or (existing["who"] if existing else "")).strip().lower()
    if who not in PEOPLE:
        raise HTTPException(422, "wie moet michael of rachel zijn")
    noted = body.get("datum") or (existing["noted_on"] if existing else _today().isoformat())
    try:
        noted = date.fromisoformat(str(noted)).isoformat()
    except ValueError:
        raise HTTPException(422, "Ongeldige datum (JJJJ-MM-DD)")
    return kind, text, who, noted


@router.get("/voorkeuren")
def get_fit_preferences(conn: Connection = Depends(get_db)):
    return list_fit_preferences(conn)


@router.post("/voorkeuren", status_code=201)
def create_fit_preference(body: dict = Body(...), conn: Connection = Depends(get_db)):
    kind, text, who, noted = _pref_values(body)
    pid = conn.execute("INSERT INTO fit_preferences (kind, text, who, noted_on) VALUES (?, ?, ?, ?)",
                       (kind, text, who, noted)).lastrowid
    conn.commit()
    return {"id": pid, "soort": kind, "tekst": text, "wie": who, "datum": noted}


@router.put("/voorkeuren/{pref_id}")
def update_fit_preference(pref_id: int, body: dict = Body(...), conn: Connection = Depends(get_db)):
    existing = conn.execute("SELECT * FROM fit_preferences WHERE id = ?", (pref_id,)).fetchone()
    if not existing:
        raise HTTPException(404, "Voorkeur niet gevonden")
    kind, text, who, noted = _pref_values(body, existing)
    conn.execute("UPDATE fit_preferences SET kind = ?, text = ?, who = ?, noted_on = ? WHERE id = ?",
                 (kind, text, who, noted, pref_id))
    conn.commit()
    return {"id": pref_id, "soort": kind, "tekst": text, "wie": who, "datum": noted}


@router.delete("/voorkeuren/{pref_id}", status_code=204)
def delete_fit_preference(pref_id: int, conn: Connection = Depends(get_db)):
    conn.execute("DELETE FROM fit_preferences WHERE id = ?", (pref_id,))
    conn.commit()


# ---------------------------------------------------------------- import: parsing

KRACHT_KEYS = {"soort", "naam", "uitleg", "video", "sets", "herhalingen", "gewicht", "rust", "alternatieven"}
CARDIO_KEYS = {"soort", "naam", "minuten", "rol", "afstand"}
ALT_KEYS = {"naam", "uitleg", "video", "gewicht"}
UPDATE_KEYS = {"nieuwe_naam", "vervangen_door", "verwijderen", "nieuw", "positie"}
ROLE_ALIASES = {"warming-up": "warming-up", "warmingup": "warming-up", "warming": "warming-up",
                "warm-up": "warming-up", "warmup": "warming-up", "afsluiter": "afsluiter",
                "cooling-down": "afsluiter", "cooldown": "afsluiter", "cool-down": "afsluiter"}


def _num(v, label: str, errors: list, lo: float, hi: float, integer=False):
    if isinstance(v, bool):
        errors.append(f"{label}: '{v}' is geen getal")
        return None
    try:
        f = float(str(v).replace(",", "."))
    except (TypeError, ValueError):
        errors.append(f"{label}: '{v}' is geen getal")
        return None
    if f < lo or f > hi:
        errors.append(f"{label}: {v} moet tussen {_fmt_num(lo)} en {_fmt_num(hi)} liggen")
        return None
    if integer:
        if not f.is_integer():
            errors.append(f"{label}: {v} moet een heel getal zijn")
            return None
        return int(f)
    return f


def parse_reps(v, label: str, errors: list) -> Optional[tuple[int, int]]:
    if isinstance(v, bool):
        errors.append(f"{label}: herhalingen '{v}' is ongeldig")
        return None
    if isinstance(v, (int, float)):
        n = _num(v, f"{label}: herhalingen", errors, 1, 100, integer=True)
        return (n, n) if n is not None else None
    m = re.fullmatch(r"\s*(\d+)\s*(?:[-–—]|t/m|tot)\s*(\d+)\s*", str(v or ""))
    if m:
        lo, hi = int(m.group(1)), int(m.group(2))
        if not (1 <= lo <= hi <= 100):
            errors.append(f"{label}: herhalingen '{v}' moet van laag naar hoog gaan (1 t/m 100)")
            return None
        return lo, hi
    if re.fullmatch(r"\s*\d+\s*", str(v or "")):
        n = _num(v, f"{label}: herhalingen", errors, 1, 100, integer=True)
        return (n, n) if n is not None else None
    errors.append(f"{label}: herhalingen '{v}' is ongeldig, gebruik bijv. \"8-12\" of 10")
    return None


def _video(v, label: str, errors: list) -> Optional[str]:
    v = _clean(v)
    if v and not re.match(r"^https?://", v, re.I):
        errors.append(f"{label}: video moet een link zijn die begint met http:// of https://")
    return v


def _weight(v, label: str, errors: list) -> Optional[float]:
    if v is None or v == "":
        return None  # body weight
    f = _num(v, f"{label}: gewicht", errors, 0, 500)
    return None if f is None else _round_half(f)


def _parse_alts(raw, label: str, errors: list, warnings: list) -> list:
    if raw is None:
        return []
    if not isinstance(raw, list):
        errors.append(f"{label}: 'alternatieven' moet een lijst zijn")
        return []
    if len(raw) > MAX_ALTERNATIVES:
        errors.append(f"{label}: maximaal {MAX_ALTERNATIVES} alternatieven")
    out = []
    for j, a in enumerate(raw[:MAX_ALTERNATIVES]):
        al = f"{label}, alternatief {j + 1}"
        if not isinstance(a, dict):
            errors.append(f"{al}: moet een object zijn")
            continue
        extra = set(a) - ALT_KEYS
        if extra:
            warnings.append(f"{al}: onbekende velden genegeerd: {', '.join(sorted(extra))}")
        name = _clean(a.get("naam"))
        if not name:
            errors.append(f"{al}: 'naam' ontbreekt")
        out.append({"name": name, "explanation": _clean(a.get("uitleg")), "video_url": _video(a.get("video"), al, errors),
                    "weight_kg": _weight(a.get("gewicht"), al, errors)})
    return out


def parse_part(raw: Any, label: str, errors: list, warnings: list, partial_kind: Optional[str] = None) -> dict:
    """One 'onderdeel'. Full mode: everything validated, defaults filled in.
    partial_kind set (update import): only the given fields, for an existing
    part of that kind; returns only the keys present."""
    if not isinstance(raw, dict):
        errors.append(f"{label}: moet een object zijn")
        return {}
    partial = partial_kind is not None
    kind = partial_kind or str(raw.get("soort") or "").strip().lower()
    if partial and raw.get("soort") and str(raw["soort"]).strip().lower() != partial_kind:
        errors.append(f"{label}: 'soort' kan niet veranderen; gebruik 'vervangen_door'")
    if kind not in ("kracht", "cardio"):
        errors.append(f"{label}: 'soort' moet 'kracht' of 'cardio' zijn")
        return {}
    allowed = (KRACHT_KEYS if kind == "kracht" else CARDIO_KEYS) | (UPDATE_KEYS if partial else {"nieuw", "positie"})
    extra = set(raw) - allowed
    if extra:
        warnings.append(f"{label}: onbekende velden genegeerd: {', '.join(sorted(extra))}")
    out: dict = {"kind": kind}
    if not partial or "naam" in raw:
        name = _clean(raw.get("naam"))
        if not name:
            errors.append(f"{label}: 'naam' ontbreekt")
        out["name"] = name
    if kind == "cardio":
        if not partial or "minuten" in raw:
            if raw.get("minuten") in (None, ""):
                errors.append(f"{label}: 'minuten' ontbreekt")
            else:
                out["minutes"] = _num(raw["minuten"], f"{label}: minuten", errors, 1, 300)
        if not partial or "rol" in raw:
            role = ROLE_ALIASES.get(str(raw.get("rol") or "").strip().lower().replace(" ", "-"))
            if not role:
                errors.append(f"{label}: 'rol' moet 'warming-up' of 'afsluiter' zijn")
            out["role"] = role
        if not partial or "afstand" in raw:
            out["distance_km"] = None if raw.get("afstand") in (None, "") else \
                _num(raw["afstand"], f"{label}: afstand (km)", errors, 0, 200)
        return out
    if not partial or "uitleg" in raw:
        out["explanation"] = _clean(raw.get("uitleg"))
    if not partial or "video" in raw:
        out["video_url"] = _video(raw.get("video"), label, errors)
    if not partial or "sets" in raw:
        if raw.get("sets") in (None, ""):
            errors.append(f"{label}: 'sets' ontbreekt")
        else:
            out["sets"] = _num(raw["sets"], f"{label}: sets", errors, 1, 10, integer=True)
    if not partial or "herhalingen" in raw:
        if raw.get("herhalingen") in (None, ""):
            errors.append(f"{label}: 'herhalingen' ontbreekt")
        else:
            r = parse_reps(raw["herhalingen"], label, errors)
            if r:
                out["reps_min"], out["reps_max"] = r
    if not partial or "gewicht" in raw:
        out["weight_kg"] = _weight(raw.get("gewicht"), label, errors)
    if not partial or "rust" in raw:
        out["rest_seconds"] = DEFAULT_REST if raw.get("rust") in (None, "") else \
            _num(raw["rust"], f"{label}: rust (seconden)", errors, 0, 600, integer=True)
    if not partial or "alternatieven" in raw:
        out["alternatives"] = _parse_alts(raw.get("alternatieven"), label, errors, warnings)
    return out


ITEM_COLS = ("kind", "name", "explanation", "video_url", "sets", "reps_min", "reps_max", "weight_kg",
             "rest_seconds", "minutes", "role", "distance_km")


def _insert_item(conn: Connection, workout_id: int, order: int, part: dict, start_changed_at=None) -> int:
    cols = {c: part.get(c) for c in ITEM_COLS}
    iid = conn.execute(
        f"""INSERT INTO fit_items (workout_id, sort_order, {', '.join(ITEM_COLS)}, start_changed_at)
            VALUES (?, ?, {', '.join('?' for _ in ITEM_COLS)}, ?)""",
        (workout_id, order, *cols.values(), start_changed_at)).lastrowid
    _write_alts(conn, iid, part.get("alternatives") or [], {})
    return iid


def _write_alts(conn: Connection, item_id: int, alts: list, old: dict):
    """Replace the alternatives. old = {lower(name): row} of the previous ones:
    an alternative with the same name keeps its 'start changed' moment unless
    its start weight changed now."""
    conn.execute("DELETE FROM fit_alternatives WHERE item_id = ?", (item_id,))
    for j, a in enumerate(alts):
        prev = old.get(a["name"].lower())
        changed = None
        if prev is not None:
            changed = prev["start_changed_at"] if prev["weight_kg"] == a["weight_kg"] else _now()
        conn.execute(
            """INSERT INTO fit_alternatives (item_id, sort_order, name, explanation, video_url, weight_kg, start_changed_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""", (item_id, j, a["name"], a["explanation"], a["video_url"],
                                                 a["weight_kg"], changed))


def _date_or_today(v, label: str, errors: list) -> str:
    if v in (None, ""):
        return _today().isoformat()
    try:
        return date.fromisoformat(str(v)).isoformat()
    except ValueError:
        errors.append(f"{label}: datum '{v}' is ongeldig (JJJJ-MM-DD)")
        return ""


# ---------------------------------------------------------------- import: full schema

def import_schema(conn: Connection, payload: Any, res: dict) -> None:
    """All-or-nothing: validate everything, write only without errors.
    {"bijwerken": true} switches to the update mode (see _update_schema)."""
    errors, warnings = res["fouten"], res["waarschuwingen"]
    if not isinstance(payload, dict):
        errors.append("Verwacht één schema-object met 'persoon', 'naam' en 'workouts'")
        return
    person = str(payload.get("persoon") or "").strip().lower()
    if person not in PEOPLE:
        errors.append("'persoon' moet 'michael' of 'rachel' zijn")
        return
    if payload.get("bijwerken"):
        _update_schema(conn, person, payload, res)
        return
    extra = set(payload) - {"persoon", "naam", "startdatum", "workouts", "bijwerken"}
    if extra:
        warnings.append(f"Onbekende velden genegeerd: {', '.join(sorted(extra))}")
    name = _clean(payload.get("naam"))
    if not name:
        errors.append("'naam' van het schema ontbreekt")
    start = _date_or_today(payload.get("startdatum"), "startdatum", errors)
    workouts = payload.get("workouts")
    if not isinstance(workouts, list) or not workouts:
        errors.append("'workouts' moet een lijst met minstens één workout zijn")
        return
    parsed, codes = [], set()
    for i, w in enumerate(workouts):
        label = f"Workout {i + 1}"
        if not isinstance(w, dict):
            errors.append(f"{label}: moet een object zijn")
            continue
        code = _clean(w.get("code"))
        code = code.upper() if code else None
        if not code or len(code) > 10:
            errors.append(f"{label}: 'code' ontbreekt of is te lang (bijv. \"A\")")
        elif code in codes:
            errors.append(f"{label}: code '{code}' komt twee keer voor")
        codes.add(code)
        label = f"Workout {code or i + 1}"
        parts_raw = w.get("onderdelen")
        if not isinstance(parts_raw, list) or not parts_raw:
            errors.append(f"{label}: 'onderdelen' moet een lijst met minstens één onderdeel zijn")
            continue
        parts, strength_names = [], set()
        for j, raw in enumerate(parts_raw):
            part = parse_part(raw, f"{label}, onderdeel {j + 1}", errors, warnings)
            if part.get("kind") == "kracht" and part.get("name"):
                key = part["name"].lower()
                if key in strength_names:
                    errors.append(f"{label}: krachtoefening '{part['name']}' staat er twee keer in")
                strength_names.add(key)
            parts.append(part)
        parsed.append((code, _clean(w.get("naam")), parts))
    if errors:
        return

    current = active_schema(conn, person)
    if current and current["name"].lower() == name.lower() and current["start_date"] == start:
        used = conn.execute("SELECT 1 FROM fit_sessions WHERE schema_id = ? LIMIT 1", (current["id"],)).fetchone()
        if used:
            errors.append(f"'{name}' is al het actieve schema van {NAMES[person]} en er is al mee getraind. "
                          "Gebruik \"bijwerken\": true om het aan te passen, of geef het nieuwe schema een andere naam.")
            return
        conn.execute("DELETE FROM fit_schemas WHERE id = ?", (current["id"],))
        res["bijgewerkt"].append(f"{name} voor {NAMES[person]} vervangen (er was nog niet mee getraind)")
        current = None
    if current:
        conn.execute("UPDATE fit_schemas SET active = 0, updated_at = ? WHERE id = ?", (_now(), current["id"]))
        res["overgeslagen"].append(f"Vorig schema '{current['name']}' is nu inactief (logboek blijft bewaard)")
    sid = conn.execute("INSERT INTO fit_schemas (person, name, start_date, active) VALUES (?, ?, ?, 1)",
                       (person, name, start)).lastrowid
    for i, (code, wname, parts) in enumerate(parsed):
        wid = conn.execute("INSERT INTO fit_workouts (schema_id, code, name, sort_order) VALUES (?, ?, ?, ?)",
                           (sid, code, wname, i)).lastrowid
        for j, part in enumerate(parts):
            _insert_item(conn, wid, j, part)
    if not res["bijgewerkt"]:
        res["aangemaakt"].append(
            f"{name} voor {NAMES[person]}: {len(parsed)} workout(s) ({', '.join(c for c, _, _ in parsed)}), "
            f"start {start}")
    res["items"].append({"id": f"schema-{sid}", "schema_id": sid, "persoon": person, "url": "/fitness",
                         "titel": "Naar fitness"})


# ---------------------------------------------------------------- import: update active schema

def _match_part(items: list, name: str, role: Optional[str]):
    hits = [it for it in items if it["name"].lower() == name.lower()]
    if len(hits) > 1 and role:
        hits = [it for it in hits if it["role"] == role]
    return hits


def _update_schema(conn: Connection, person: str, payload: dict, res: dict) -> None:
    """Change the active schema in place, keyed by workout code and exercise
    name. The log stays intact because workouts are never deleted and every
    logged workout keeps its own copy of names and numbers.

    Per onderdeel (always with "naam" = the current name as key):
      - just fields (gewicht, herhalingen, sets, rust, uitleg, video,
        alternatieven, minuten, rol, afstand): only those change
      - "nieuwe_naam": rename
      - "vervangen_door": {complete onderdeel}: replace the exercise
      - "verwijderen": true: remove it from the workout
      - "nieuw": true + a complete onderdeel: add it (at the end, or at "positie")
      - "positie": 1-based place in the workout (also to move one)
    """
    errors, warnings = res["fouten"], res["waarschuwingen"]
    s = active_schema(conn, person)
    if not s:
        errors.append(f"{NAMES[person]} heeft nog geen actief schema om bij te werken; importeer eerst een volledig schema")
        return
    extra = set(payload) - {"persoon", "naam", "startdatum", "workouts", "bijwerken"}
    if extra:
        warnings.append(f"Onbekende velden genegeerd: {', '.join(sorted(extra))}")
    if payload.get("naam") and _clean(payload["naam"]).lower() != s["name"].lower():
        errors.append(f"Het actieve schema van {NAMES[person]} heet '{s['name']}', niet '{payload['naam']}'. "
                      "Laat 'naam' weg of gebruik de juiste naam.")
    new_start = None
    if payload.get("startdatum"):
        new_start = _date_or_today(payload["startdatum"], "startdatum", errors)
    workouts = payload.get("workouts") or []
    if not isinstance(workouts, list):
        errors.append("'workouts' moet een lijst zijn")
        return
    existing = {w["code"].upper(): w for w in _workouts(conn, s["id"])}
    plans = []  # (workout row, new name or None, [ops])
    for i, w in enumerate(workouts):
        if not isinstance(w, dict):
            errors.append(f"Workout {i + 1}: moet een object zijn")
            continue
        code = (_clean(w.get("code")) or "").upper()
        label = f"Workout {code or i + 1}"
        wrow = existing.get(code)
        if not wrow:
            errors.append(f"{label}: bestaat niet in '{s['name']}' (wel: {', '.join(existing) or 'geen'})")
            continue
        items = [dict(r) for r in _items(conn, wrow["id"])]
        ops = []
        for j, raw in enumerate(w.get("onderdelen") or []):
            plabel = f"{label}, onderdeel {j + 1}"
            if not isinstance(raw, dict):
                errors.append(f"{plabel}: moet een object zijn")
                continue
            key = _clean(raw.get("naam"))
            pos = None
            if raw.get("positie") not in (None, ""):
                pos = _num(raw["positie"], f"{plabel}: positie", errors, 1, 100, integer=True)
            if raw.get("nieuw"):
                part = parse_part({k: v for k, v in raw.items() if k not in ("nieuw", "positie")}, plabel, errors, warnings)
                if part.get("kind") == "kracht" and key and _match_part(
                        [it for it in items if it["kind"] == "kracht"], key, None):
                    errors.append(f"{plabel}: '{key}' staat al in workout {code}")
                ops.append(("nieuw", None, part, pos))
                continue
            if not key:
                errors.append(f"{plabel}: 'naam' ontbreekt (de huidige naam van de oefening is de sleutel)")
                continue
            role = ROLE_ALIASES.get(str(raw.get("rol") or "").strip().lower().replace(" ", "-"))
            hits = _match_part(items, key, role)
            if not hits:
                errors.append(f"{plabel}: '{key}' staat niet in workout {code} "
                              f"(wel: {', '.join(it['name'] for it in items)}). Gebruik \"nieuw\": true om toe te voegen.")
                continue
            if len(hits) > 1:
                errors.append(f"{plabel}: meerdere onderdelen heten '{key}'; geef 'rol' mee om te kiezen")
                continue
            target = hits[0]
            if raw.get("verwijderen"):
                ops.append(("verwijderen", target, None, None))
                continue
            if raw.get("vervangen_door") is not None:
                part = parse_part(raw["vervangen_door"], f"{plabel} (vervangen_door)", errors, warnings)
                ops.append(("vervangen", target, part, pos))
                continue
            fields = {k: v for k, v in raw.items() if k not in ("naam", "positie", "nieuwe_naam")}
            if target["kind"] == "cardio" and "rol" in fields and len(_match_part(items, key, None)) > 1:
                fields.pop("rol")  # used only to pick the right part
            part = parse_part(fields, plabel, errors, warnings, partial_kind=target["kind"])
            part.pop("kind", None)
            if raw.get("nieuwe_naam") is not None:
                nn = _clean(raw["nieuwe_naam"])
                if not nn:
                    errors.append(f"{plabel}: 'nieuwe_naam' is leeg")
                part["name"] = nn
            ops.append(("wijzigen", target, part, pos))
        new_wname = _clean(w["naam"]) if "naam" in w else None
        plans.append((wrow, new_wname, items, ops))
    if not plans and new_start is None:
        errors.append("Niets om bij te werken: geef 'workouts' met onderdelen mee")
    if errors:
        return

    now = _now()
    if new_start and new_start != s["start_date"]:
        conn.execute("UPDATE fit_schemas SET start_date = ? WHERE id = ?", (new_start, s["id"]))
        res["bijgewerkt"].append(f"Startdatum: {new_start}")
    for wrow, new_wname, items, ops in plans:
        code = wrow["code"]
        if new_wname is not None and new_wname != wrow["name"]:
            conn.execute("UPDATE fit_workouts SET name = ? WHERE id = ?", (new_wname, wrow["id"]))
            res["bijgewerkt"].append(f"Workout {code}: naam '{new_wname}'")
        order = [it["id"] for it in items]
        moves = []
        for op, target, part, pos in ops:
            if op == "verwijderen":
                conn.execute("DELETE FROM fit_items WHERE id = ?", (target["id"],))
                order.remove(target["id"])
                res["bijgewerkt"].append(f"Workout {code}: '{target['name']}' verwijderd")
            elif op == "nieuw":
                iid = _insert_item(conn, wrow["id"], 999, part)
                order.append(iid)
                if pos:
                    moves.append((iid, pos))
                res["aangemaakt"].append(f"Workout {code}: '{part['name']}' toegevoegd")
            elif op == "vervangen":
                same = part["name"].lower() == target["name"].lower()
                changed = target["start_changed_at"]
                if same and part["kind"] == "kracht" and (
                        part.get("weight_kg") != target["weight_kg"] or part.get("reps_min") != target["reps_min"]
                        or part.get("reps_max") != target["reps_max"]):
                    changed = now
                elif not same:
                    changed = None
                old_alts = {a["name"].lower(): a for a in _alternatives(conn, target["id"])}
                cols = {c: part.get(c) for c in ITEM_COLS}
                conn.execute(
                    f"UPDATE fit_items SET {', '.join(f'{c} = ?' for c in ITEM_COLS)}, start_changed_at = ? WHERE id = ?",
                    (*cols.values(), changed, target["id"]))
                _write_alts(conn, target["id"], part.get("alternatives") or [], old_alts)
                if pos:
                    moves.append((target["id"], pos))
                res["bijgewerkt"].append(f"Workout {code}: '{target['name']}' vervangen door '{part['name']}'")
            else:  # wijzigen
                changes = []
                upd = {}
                for c in ITEM_COLS:
                    if c in part and c != "kind" and part[c] != target[c]:
                        upd[c] = part[c]
                        changes.append(_change_text(c, target, part))
                if target["kind"] == "kracht" and ({"weight_kg", "reps_min", "reps_max"} & set(upd)):
                    upd["start_changed_at"] = now
                if upd:
                    conn.execute(f"UPDATE fit_items SET {', '.join(f'{c} = ?' for c in upd)} WHERE id = ?",
                                 (*upd.values(), target["id"]))
                if "alternatives" in part:
                    old_alts = {a["name"].lower(): a for a in _alternatives(conn, target["id"])}
                    _write_alts(conn, target["id"], part["alternatives"], old_alts)
                    changes.append("alternatieven: " + (", ".join(a["name"] for a in part["alternatives"]) or "geen"))
                if pos:
                    moves.append((target["id"], pos))
                    changes.append(f"positie {pos}")
                if changes:
                    res["bijgewerkt"].append(f"Workout {code}, {target['name']}: " + "; ".join(dict.fromkeys(changes)))
                else:
                    res["overgeslagen"].append(f"Workout {code}, {target['name']}: niets veranderd")
        for iid, pos in moves:
            order.remove(iid)
            order.insert(min(pos - 1, len(order)), iid)
        for n, iid in enumerate(order):
            conn.execute("UPDATE fit_items SET sort_order = ? WHERE id = ?", (n, iid))
    conn.execute("UPDATE fit_schemas SET updated_at = ? WHERE id = ?", (now, s["id"]))
    res["items"].append({"id": f"schema-{s['id']}", "schema_id": s["id"], "persoon": person, "url": "/fitness",
                         "titel": "Naar fitness"})


def _change_text(col: str, old, new: dict) -> str:
    label = {"name": "naam", "explanation": "uitleg", "video_url": "video", "sets": "sets",
             "reps_min": "herhalingen", "reps_max": "herhalingen", "weight_kg": "gewicht", "rest_seconds": "rust",
             "minutes": "minuten", "role": "rol", "distance_km": "afstand"}[col]
    if col in ("reps_min", "reps_max"):
        return (f"herhalingen {reps_text(old['reps_min'], old['reps_max'])} → "
                f"{reps_text(new.get('reps_min', old['reps_min']), new.get('reps_max', old['reps_max']))}")
    if col in ("explanation", "video_url"):
        return f"{label} aangepast"
    o, n = old[col], new[col]
    unit = {"weight_kg": " kg", "rest_seconds": " s", "minutes": " min", "distance_km": " km"}.get(col, "")

    def fmt(x):
        if x is None:
            return "lichaamsgewicht" if col == "weight_kg" else "leeg"
        return f"{_fmt_num(x)}{unit}" if isinstance(x, (int, float)) else f"'{x}'"
    return f"{label} {fmt(o)} → {fmt(n)}"


# ---------------------------------------------------------------- import: exercise preferences

def import_fit_preferences(conn: Connection, payload: Any, res: dict) -> None:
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
        if kind not in PREF_KINDS:
            errors.append(f"{label}: 'soort' moet 'fijn' of 'liever_niet' zijn")
        text = _clean(it.get("tekst"))
        if not text:
            errors.append(f"{label}: 'tekst' ontbreekt")
        who = str(it.get("wie") or "").strip().lower()
        if who not in PEOPLE:
            errors.append(f"{label}: 'wie' moet michael of rachel zijn")
        noted = _date_or_today(it.get("datum"), label, errors)
        todo.append((kind, text, who, noted))
    if errors:
        return
    seen = set()
    for kind, text, who, noted in todo:
        key = text.lower()
        dup = conn.execute("SELECT kind FROM fit_preferences WHERE lower(text) = ?", (key,)).fetchone()
        if dup or key in seen:
            where = (dup["kind"] if dup else kind).replace("_", " ")
            res["bestaand"].append(f"'{text}' stond al in {where}")
            continue
        seen.add(key)
        pid = conn.execute("INSERT INTO fit_preferences (kind, text, who, noted_on) VALUES (?, ?, ?, ?)",
                           (kind, text, who, noted)).lastrowid
        res["aangemaakt"].append(f"{kind.replace('_', ' ')}: '{text}' ({who})")
        res["items"].append({"id": pid, "soort": kind, "tekst": text, "wie": who, "datum": noted})


# ---------------------------------------------------------------- export

def _export_session(conn: Connection, s) -> dict:
    out = session_out(conn, s["id"])
    parts = []
    for p in out["onderdelen"]:
        if p["soort"] == "cardio":
            parts.append({"soort": "cardio", "naam": p["naam"], "rol": p["rol"], "gepland_minuten": p["gepland_minuten"],
                          "minuten": p["minuten"], "afstand": p["afstand"], "afgevinkt": p["afgevinkt"],
                          "duim": p["duim"]})
        else:
            parts.append({"soort": "kracht", "gepland": p["gepland"], "gedaan_als": p["naam"],
                          "gewisseld": p["gewisseld"], "herhalingen_doel": p["herhalingen"], "duim": p["duim"],
                          "sets": [{"set": st["set"], "gewicht": st["gewicht"], "herhalingen": st["herhalingen"],
                                    "afgevinkt": st["afgevinkt"]} for st in p["sets"]]})
    return {"datum": out["datum"], "workout": out["workout"]["code"], "workout_naam": out["workout"]["naam"],
            "schema": out["schema"]["naam"], "status": out["status"], "telt_voor_punten": out["punten_invoer_id"] is not None,
            "gestart": out["gestart"], "afgerond": out["afgerond"], "duur_min": out["duur_min"],
            "sets_afgevinkt": out["sets_afgevinkt"], "sets_totaal": out["sets_totaal"], "onderdelen": parts}


def export_fitness(conn: Connection, ws: str) -> dict:
    """The 'fitness' part of /export: per person the full active schema, the
    next workout, an open workout and all finished workouts of the last 5
    weeks (this week included), plus the exercise preferences."""
    end = (date.fromisoformat(ws) + timedelta(days=6)).isoformat()
    since = (date.fromisoformat(ws) - timedelta(days=7 * (EXPORT_WEEKS - 1))).isoformat()
    people = {}
    for p in PEOPLE:
        s = active_schema(conn, p)
        nxt = next_workout(conn, s["id"]) if s else None
        op = open_session(conn, p)
        rows = conn.execute(
            """SELECT * FROM fit_sessions WHERE person = ? AND status != 'bezig' AND workout_date BETWEEN ? AND ?
               ORDER BY workout_date, finished_at""", (p, since, end)).fetchall()
        people[p] = {
            "actief_schema": schema_out(conn, s),
            "volgende_workout": None if not nxt else {"code": nxt["code"], "naam": nxt["name"]},
            "lopende_workout": None if not op else {"code": op["workout_code"], "gestart": op["started_at"]},
            "workouts": [_export_session(conn, r) for r in rows],
        }
    prefs = list_fit_preferences(conn)
    return {
        "uitleg": "Weken lopen van zondag t/m zaterdag; workouts van de laatste 5 weken (deze week meegerekend). "
                  "status 'gedaan' = minstens de helft van de kracht-sets afgevinkt (telt voor rouleren en punten); "
                  "'niet_afgemaakt' telt niet mee. gewicht in kg (null = lichaamsgewicht), afstand in km. "
                  "gedaan_als is de oefening die echt gedaan is (een alternatief als gewisseld = true).",
        "van": since, "tot": end,
        "personen": people,
        "oefenvoorkeuren": {k: [{"tekst": x["tekst"], "wie": x["wie"], "datum": x["datum"]} for x in v]
                            for k, v in prefs.items()},
    }
