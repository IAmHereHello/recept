"""Beoordelen na het eten: ask for a rating after the first time a dish is
eaten, not right after cooking.

One question per cook session per person (table rating_requests). It says
when that person first eats this cook session (eat_date + eat_slot) and from
when to ask (due_at). The ratings themselves stay in the ratings table.

Eat moment (per person, first match wins):
1. Kookplan: a cook moment on the cooking day for this recipe. Its
   destinations "vandaag", "bakje" and "vriezer" (with date and slot) where
   this person has more than 0 portions, in time order.
2. Planner: slots with this recipe (main dish or side) from the cooking day
   on, for at most 7 days and not past the next cook session of the same
   recipe, plus planner slots linked to a freezer batch of this session.
   On the cooking day itself only slots whose ask time is after the start
   of cooking count. Only slots where this person has more than 0 portions.
3. No planner slot at all: the cooking day, with the slot that fits the
   start time (before 10:30 ontbijt, before 15:00 lunch, else diner), and
   both persons. If cooking finishes after that slot's ask time, the
   question comes right after finishing.

Rules on top:
- Ontbijt and snack: only asked when the person never rated this recipe
  before (and has no open question for it from an earlier session).
- The question can never come before the cooking is finished.
- "Niet gegeten" moves the question to the person's next moment of the same
  cook session; without a next moment the status becomes "vervallen".
- Push at the ask time for ontbijt, lunch and diner (not for snack), at most
  2 hours late, once per moment. Several dishes of the same moment go in one
  message. The pop-up in the app shows due questions on opening.

Times are Europe/Amsterdam wall-clock times, 'YYYY-MM-DD HH:MM' strings.
"""
from datetime import date, datetime, time, timedelta, timezone
from sqlite3 import Connection
from typing import Optional

from fastapi import APIRouter, Body, Depends, HTTPException

from app import notifications
from app.database import get_db
from app.routers import freezer_plan as FP

router = APIRouter(prefix="/beoordelen", tags=["beoordelen"])

PERSONS = ("michael", "rachel")
SLOTS = ("ontbijt", "lunch", "diner", "snack")
SLOT_ORDER = {s: i for i, s in enumerate(SLOTS)}
PUSH_SLOTS = ("ontbijt", "lunch", "diner")
PENDING = ("open", "niet_gegeten_doorgeschoven")
FIRST_TIME_ONLY = ("ontbijt", "snack")
TIME_KEYS = {s: f"beoordelen_{s}_tijd" for s in SLOTS}
DEFAULT_TIMES = {"ontbijt": "10:00", "lunch": "14:00", "diner": "20:30", "snack": "16:00"}
PLANNER_WINDOW_DAYS = 7
RECOMPUTE_DAYS = 14   # open questions of sessions this recent follow planner changes
LEGACY_DAYS = 14      # old sessions this recent get a question row (shown as open in export)
LEGACY_KEY = "beoordelen_oude_sessies_tot"
SLOT_NAMES = {"ontbijt": "ontbijt", "lunch": "lunch", "diner": "diner", "snack": "snack"}
DAY_NAMES = FP.DAY_NAMES


def _now() -> datetime:
    return FP._now()


def _stamp(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%d %H:%M")


# ---------------------------------------------------------------- settings

def ask_times(conn: Connection) -> dict:
    rows = {r[0]: r[1] for r in conn.execute("SELECT key, value FROM app_settings WHERE key LIKE 'beoordelen_%'")}
    return {s: rows.get(TIME_KEYS[s], DEFAULT_TIMES[s]) for s in SLOTS}


def _settings_reader(conn: Connection) -> dict:
    return {f"beoordelen_{s}": t for s, t in ask_times(conn).items()}


def _settings_writer(conn: Connection, payload: dict) -> None:
    for s in SLOTS:
        key = f"beoordelen_{s}"
        if key not in payload:
            continue
        t = FP._parse_time(payload[key])
        if not t:
            raise HTTPException(400, f"Tijd voor beoordelen {s} moet UU:MM zijn")
        conn.execute("INSERT INTO app_settings (key, value) VALUES (?, ?) "
                     "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (TIME_KEYS[s], t))


FP.SETTINGS_READERS.append(_settings_reader)
FP.SETTINGS_HOOKS.append(_settings_writer)

for _i, _slot in enumerate(PUSH_SLOTS):
    notifications.register(f"beoordelen_{_slot}", f"Beoordelen {_slot}",
                           f"Vraag om een beoordeling na het eten ({_slot})", 40 + _i, f"beoordelen_{_slot}")


def _legacy_max(conn: Connection) -> int:
    row = conn.execute("SELECT value FROM app_settings WHERE key = ?", (LEGACY_KEY,)).fetchone()
    try:
        return int(row[0]) if row else 0
    except ValueError:
        return 0


# ---------------------------------------------------------------- time helpers

def local_start(value: Optional[str]) -> tuple[Optional[date], Optional[time]]:
    """Cook start as Amsterdam (date, time). A bare date, or exactly midnight
    without a time zone (how a retroactive "gegeten op" log is stored), means
    "that day, time unknown" -> time None."""
    if not value:
        return None, None
    raw = value.strip()
    if len(raw) <= 10:
        try:
            return date.fromisoformat(raw), None
        except ValueError:
            return None, None
    try:
        dt = datetime.fromisoformat(raw.replace(" ", "T"))
    except ValueError:
        return None, None
    if dt.tzinfo is None:
        if dt.time() == time(0, 0):
            return dt.date(), None
        dt = dt.replace(tzinfo=timezone.utc)  # stored by SQLite datetime('now') / old code: UTC
    loc = dt.astimezone(FP.TZ)
    return loc.date(), loc.time().replace(second=0, microsecond=0)


def local_stamp(value: Optional[str]) -> Optional[str]:
    d, t = local_start(value)
    if d is None:
        return None
    return f"{d.isoformat()} {(t or time(0, 0)).strftime('%H:%M')}"


def _slot_after_start(slot: str, d: str, start_d: date, start_t: Optional[time], times: dict) -> bool:
    if d > start_d.isoformat():
        return True
    if d < start_d.isoformat():
        return False
    if start_t is None or slot == "snack":
        return True
    return times[slot] > start_t.strftime("%H:%M")


def fallback_slot(start_t: Optional[time]) -> str:
    if start_t is None:
        return "diner"
    hm = start_t.strftime("%H:%M")
    if hm < "10:30":
        return "ontbijt"
    if hm < "15:00":
        return "lunch"
    return "diner"


def due_for(eat_date: str, slot: str, finished_local: Optional[str], times: dict) -> str:
    due = f"{eat_date} {times[slot]}"
    if finished_local and finished_local > due:
        due = finished_local
    return due


# ---------------------------------------------------------------- eat moments

def _session(conn: Connection, sid: int):
    return conn.execute(
        """SELECT cs.*, r.name AS recipe_name FROM cook_sessions cs JOIN recipes r ON r.id = cs.recipe_id
           WHERE cs.id = ?""", (sid,)).fetchone()


def _cook_plan_item(conn: Connection, s, start_d: date):
    key = FP.recipe_key(s["recipe_id"], s["recipe_name"])
    return conn.execute(
        """SELECT * FROM cook_plan_items WHERE date = ? AND (recipe_id = ? OR recipe_key = ?)
           ORDER BY CASE kind WHEN 'koken' THEN 0 ELSE 1 END, id LIMIT 1""",
        (start_d.isoformat(), s["recipe_id"], key)).fetchone()


def _planner_slot_on(conn: Connection, recipe_id: int, d: str) -> Optional[str]:
    rows = [r["slot"] for r in conn.execute(
        """SELECT slot FROM plan_slots WHERE date = ? AND recipe_id = ?
           UNION SELECT slot FROM plan_slot_sides WHERE date = ? AND recipe_id = ?
           UNION SELECT slot FROM plan_slot_persons WHERE date = ? AND recipe_id = ? AND kind = 'recept'""",
        (d, recipe_id, d, recipe_id, d, recipe_id))]
    return min(rows, key=lambda x: SLOT_ORDER[x]) if rows else None


def _next_session_date(conn: Connection, s, start_d: date, start_t: Optional[time]) -> Optional[str]:
    mine = f"{start_d.isoformat()} {(start_t or time(0, 0)).strftime('%H:%M')}"
    later = []
    for r in conn.execute("SELECT id, cooked_at FROM cook_sessions WHERE recipe_id = ? AND id != ?",
                          (s["recipe_id"], s["id"])):
        st = local_stamp(r["cooked_at"])
        if st and (st > mine or (st == mine and r["id"] > s["id"])):
            later.append(st[:10])
    return min(later) if later else None


def planner_moments(conn: Connection, s, start_d: date, start_t: Optional[time], times: dict) -> list[dict]:
    """Planner slots that belong to this cook session, in time order."""
    end = (start_d + timedelta(days=PLANNER_WINDOW_DAYS)).isoformat()
    stop = _next_session_date(conn, s, start_d, start_t)
    found: dict[tuple, dict] = {}
    rows = conn.execute(
        """SELECT date, slot, portions_michael AS michael, portions_rachel AS rachel, 0 AS linked
           FROM plan_slots WHERE recipe_id = ? AND date BETWEEN ? AND ?
           UNION ALL
           SELECT pss.date, pss.slot, COALESCE(ps.portions_michael, 1), COALESCE(ps.portions_rachel, 1), 0
           FROM plan_slot_sides pss LEFT JOIN plan_slots ps ON ps.date = pss.date AND ps.slot = pss.slot
           WHERE pss.recipe_id = ? AND pss.date BETWEEN ? AND ?
           UNION ALL
           SELECT ps.date, ps.slot, ps.portions_michael, ps.portions_rachel, 1
           FROM plan_slots ps JOIN freezer_items fi ON fi.id = ps.freezer_item_id
           WHERE fi.cook_session_id = ? AND ps.date >= ?
           UNION ALL
           SELECT psp.date, psp.slot,
                  CASE psp.person WHEN 'michael' THEN psp.portions ELSE 0 END,
                  CASE psp.person WHEN 'rachel' THEN psp.portions ELSE 0 END,
                  CASE WHEN fi.cook_session_id = ? THEN 1 ELSE 0 END
           FROM plan_slot_persons psp LEFT JOIN freezer_items fi ON fi.id = psp.freezer_item_id
           WHERE ((psp.kind = 'recept' AND psp.recipe_id = ? AND psp.date BETWEEN ? AND ?)
               OR (psp.kind = 'vriezer' AND fi.recipe_id = ? AND psp.date BETWEEN ? AND ?)
               OR (psp.kind = 'vriezer' AND fi.cook_session_id = ? AND psp.date >= ?))""",
        (s["recipe_id"], start_d.isoformat(), end, s["recipe_id"], start_d.isoformat(), end,
         s["id"], start_d.isoformat(),
         s["id"], s["recipe_id"], start_d.isoformat(), end, s["recipe_id"], start_d.isoformat(), end,
         s["id"], start_d.isoformat())).fetchall()
    for r in rows:
        if not _slot_after_start(r["slot"], r["date"], start_d, start_t, times):
            continue
        if not r["linked"] and stop and r["date"] >= stop:
            continue
        key = (r["date"], r["slot"])
        cur = found.setdefault(key, {"date": r["date"], "slot": r["slot"], "michael": 0, "rachel": 0})
        # Shared dish and a person's own row can both point here: per person the largest counts.
        cur["michael"] = max(cur["michael"], r["michael"] or 0)
        cur["rachel"] = max(cur["rachel"], r["rachel"] or 0)
    return sorted(found.values(), key=lambda m: (m["date"], SLOT_ORDER[m["slot"]]))


def cook_plan_moments(conn: Connection, s, item) -> list[dict]:
    out: dict[tuple, dict] = {}
    for p in conn.execute("SELECT * FROM cook_plan_parts WHERE item_id = ? ORDER BY sort_order, id", (item["id"],)):
        if p["destination"] not in ("vandaag", "bakje", "vriezer"):
            continue
        d = p["date"] or (item["date"] if p["destination"] == "vandaag" else None)
        if not d:
            continue  # freezer without a date: not planned yet
        slot = p["slot"] or _planner_slot_on(conn, s["recipe_id"], d) or "diner"
        key = (d, slot)
        cur = out.setdefault(key, {"date": d, "slot": slot, "michael": 0.0, "rachel": 0.0})
        cur["michael"] += p["michael"] or 0
        cur["rachel"] += p["rachel"] or 0
    return sorted(out.values(), key=lambda m: (m["date"], SLOT_ORDER[m["slot"]]))


def session_moments(conn: Connection, s, times: Optional[dict] = None) -> dict:
    """{"source": kookplan|planner|starttijd, "moments": [{date, slot, michael, rachel}]}
    For "starttijd" both persons count (portions unknown)."""
    times = times or ask_times(conn)
    start_d, start_t = local_start(s["cooked_at"])
    if start_d is None:
        return {"source": None, "moments": []}
    item = _cook_plan_item(conn, s, start_d)
    if item is not None:
        moments = cook_plan_moments(conn, s, item)
        if moments:
            return {"source": "kookplan", "moments": moments}
    moments = planner_moments(conn, s, start_d, start_t, times)
    if moments:
        return {"source": "planner", "moments": moments}
    return {"source": "starttijd",
            "moments": [{"date": start_d.isoformat(), "slot": fallback_slot(start_t), "michael": 1, "rachel": 1}]}


def person_moments(info: dict, person: str) -> list[tuple[str, str]]:
    return [(m["date"], m["slot"]) for m in info["moments"] if (m[person] or 0) > 0]


def _rated(conn: Connection, sid: int, person: str) -> bool:
    return conn.execute("SELECT 1 FROM ratings WHERE cook_session_id = ? AND user = ?", (sid, person)).fetchone() is not None


def _rated_recipe_before(conn: Connection, s, person: str) -> bool:
    """'Eerste keer ooit' check: any rating of this recipe by this person in
    another session, or an open question for it from an earlier session."""
    if conn.execute(
            """SELECT 1 FROM ratings rt JOIN cook_sessions cs ON cs.id = rt.cook_session_id
               WHERE cs.recipe_id = ? AND rt.user = ? AND cs.id != ?""",
            (s["recipe_id"], person, s["id"])).fetchone():
        return True
    return conn.execute(
        f"""SELECT 1 FROM rating_requests rr JOIN cook_sessions cs ON cs.id = rr.cook_session_id
            WHERE cs.recipe_id = ? AND rr.person = ? AND cs.id < ?
              AND rr.status IN ({','.join('?' * len(PENDING))})""",
        (s["recipe_id"], person, s["id"], *PENDING)).fetchone() is not None


def compute(conn: Connection, s, person: str, info: Optional[dict] = None, times: Optional[dict] = None) -> dict:
    """What the question for this person should look like now."""
    times = times or ask_times(conn)
    out = {"status": "open", "eat_date": None, "eat_slot": None, "due_at": None, "source": None, "reason": None}
    if not s["cooking_mode"] and (s["cooked_by"] is None or s["cooked_by"] == person):
        # Old instant-log sessions: the cook was never asked (kept as before).
        out.update(status="niet_van_toepassing", reason="kok_zonder_kookmodus")
        return out
    info = info or session_moments(conn, s, times)
    out["source"] = info["source"]
    moments = person_moments(info, person)
    if moments:
        out["eat_date"], out["eat_slot"] = moments[0]
        out["due_at"] = due_for(out["eat_date"], out["eat_slot"], local_stamp(s["finished_at"]), times)
    if _rated(conn, s["id"], person):
        out["status"] = "beoordeeld"
    elif not moments:
        out.update(status="niet_van_toepassing", reason="eet_niet_mee")
    elif out["eat_slot"] in FIRST_TIME_ONLY and _rated_recipe_before(conn, s, person):
        out.update(status="niet_van_toepassing", reason="al_eerder_beoordeeld")
    return out


def _old_gate(s, person: str) -> bool:
    """Whether the old pop-up would have asked this person (kept for old sessions)."""
    return bool(s["cooking_mode"]) or (s["cooked_by"] is not None and s["cooked_by"] != person)


# ---------------------------------------------------------------- sync

def ensure_session(conn: Connection, s, now: Optional[datetime] = None, legacy_max: Optional[int] = None) -> None:
    """Create the missing question rows of one finished cook session."""
    now = now or _now()
    legacy_max = _legacy_max(conn) if legacy_max is None else legacy_max
    have = {r["person"] for r in conn.execute("SELECT person FROM rating_requests WHERE cook_session_id = ?",
                                              (s["id"],))}
    missing = [p for p in PERSONS if p not in have]
    if not missing:
        return
    times = ask_times(conn)
    info = session_moments(conn, s, times)
    stamp = _stamp(now)
    for person in missing:
        c = compute(conn, s, person, info, times)
        legacy = int(s["id"] <= legacy_max)
        no_push, popup = 0, 1
        if legacy and (c["due_at"] is None or c["due_at"] <= stamp):
            # Existed before this feature and the moment already passed: never
            # pushed; pop-up only where the old pop-up would have asked too.
            no_push, popup = 1, int(_old_gate(s, person))
        else:
            legacy = 0
        conn.execute(
            """INSERT OR IGNORE INTO rating_requests
               (cook_session_id, person, status, eat_date, eat_slot, due_at, source, reason, legacy, no_push, popup,
                answered_at, created_at, updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (s["id"], person, c["status"], c["eat_date"], c["eat_slot"], c["due_at"], c["source"], c["reason"],
             legacy, no_push, popup, stamp if c["status"] == "beoordeeld" else None, stamp, stamp))


def sync(conn: Connection) -> None:
    """Create missing questions and let unasked ones follow planner and
    kookplan changes. Idempotent; runs every minute and before reads."""
    now = _now()
    stamp = _stamp(now)
    legacy_max = _legacy_max(conn)
    recent = (now.date() - timedelta(days=max(RECOMPUTE_DAYS, LEGACY_DAYS) + 1)).isoformat()
    for s in conn.execute(
            """SELECT cs.*, r.name AS recipe_name FROM cook_sessions cs JOIN recipes r ON r.id = cs.recipe_id
               WHERE cs.finished_at IS NOT NULL AND (cs.id > ? OR substr(cs.cooked_at, 1, 10) >= ?)
                 AND (SELECT COUNT(*) FROM rating_requests rr WHERE rr.cook_session_id = cs.id) < 2""",
            (legacy_max, recent)).fetchall():
        if s["id"] <= legacy_max:
            d, _ = local_start(s["cooked_at"])
            if d is None or d < now.date() - timedelta(days=LEGACY_DAYS):
                continue
        ensure_session(conn, s, now, legacy_max)

    times = ask_times(conn)
    rows = conn.execute(
        """SELECT rr.* FROM rating_requests rr JOIN cook_sessions cs ON cs.id = rr.cook_session_id
           WHERE rr.status IN ('open', 'niet_van_toepassing') AND rr.legacy = 0 AND rr.pushed_at IS NULL
             AND rr.answered_at IS NULL AND COALESCE(rr.reason, '') NOT IN ('kok_zonder_kookmodus', 'snel_beoordelen')
             AND (rr.due_at IS NULL OR rr.due_at > ?) AND substr(cs.cooked_at, 1, 10) >= ?
           ORDER BY rr.cook_session_id, rr.person""", (stamp, recent)).fetchall()
    cache: dict[int, tuple] = {}
    for r in rows:
        if r["cook_session_id"] not in cache:
            s = _session(conn, r["cook_session_id"])
            cache[r["cook_session_id"]] = (s, session_moments(conn, s, times))
        s, info = cache[r["cook_session_id"]]
        c = compute(conn, s, r["person"], info, times)
        if c["status"] == "beoordeeld":
            continue  # handled by mark_rated
        new = (c["status"], c["eat_date"], c["eat_slot"], c["due_at"], c["source"], c["reason"])
        if new != (r["status"], r["eat_date"], r["eat_slot"], r["due_at"], r["source"], r["reason"]):
            conn.execute(
                """UPDATE rating_requests SET status=?, eat_date=?, eat_slot=?, due_at=?, source=?, reason=?,
                   updated_at=? WHERE id=?""", (*new, stamp, r["id"]))

    # Moved questions ("niet gegeten") keep their moment but follow a changed ask time.
    for r in conn.execute(
            """SELECT rr.*, cs.finished_at FROM rating_requests rr JOIN cook_sessions cs ON cs.id = rr.cook_session_id
               WHERE rr.status = 'niet_gegeten_doorgeschoven' AND rr.pushed_at IS NULL AND rr.due_at > ?""",
            (stamp,)).fetchall():
        due = due_for(r["eat_date"], r["eat_slot"], local_stamp(r["finished_at"]), times)
        if due != r["due_at"] and due > stamp:
            conn.execute("UPDATE rating_requests SET due_at=?, updated_at=? WHERE id=?", (due, stamp, r["id"]))
    conn.commit()


# ---------------------------------------------------------------- answers

def mark_rated(conn: Connection, sid: int, person: str) -> None:
    """A rating was given (pop-up, rating screen, recipe page or import)."""
    s = _session(conn, sid)
    if s is None:
        return
    now = _now()
    if s["finished_at"] is not None:
        ensure_session(conn, s, now)
    conn.execute(
        """INSERT INTO rating_requests (cook_session_id, person, status, answered_at, created_at, updated_at)
           VALUES (?,?,'beoordeeld',?,?,?)
           ON CONFLICT(cook_session_id, person) DO UPDATE SET status='beoordeeld',
             answered_at=excluded.answered_at, updated_at=excluded.updated_at""",
        (sid, person, _stamp(now), _stamp(now), _stamp(now)))


def unmark_rated(conn: Connection, sid: int, person: str) -> None:
    """A rating was removed: the question is open again (no new push)."""
    conn.execute(
        """UPDATE rating_requests SET status='open', answered_at=NULL, updated_at=?
           WHERE cook_session_id=? AND person=? AND status='beoordeeld'""", (_stamp(_now()), sid, person))


def _request(conn: Connection, rid: int):
    row = conn.execute("SELECT * FROM rating_requests WHERE id = ?", (rid,)).fetchone()
    if not row:
        raise HTTPException(404, "Vraag niet gevonden")
    return row


def not_eaten(conn: Connection, rid: int) -> dict:
    r = _request(conn, rid)
    if r["status"] not in PENDING:
        raise HTTPException(400, "Deze vraag staat niet meer open")
    s = _session(conn, r["cook_session_id"])
    times = ask_times(conn)
    now = _now()
    current = (r["eat_date"] or "", SLOT_ORDER.get(r["eat_slot"], -1))
    later = [m for m in person_moments(session_moments(conn, s, times), r["person"])
             if (m[0], SLOT_ORDER[m[1]]) > current]
    if later:
        d, slot = later[0]
        due = due_for(d, slot, local_stamp(s["finished_at"]), times)
        conn.execute(
            """UPDATE rating_requests SET status='niet_gegeten_doorgeschoven', eat_date=?, eat_slot=?, due_at=?,
               pushed_at=NULL, push_count=0, skipped_count=skipped_count+1, popup=1,
               no_push=CASE WHEN ? > ? THEN 0 ELSE no_push END, updated_at=? WHERE id=?""",
            (d, slot, due, due, _stamp(now), _stamp(now), rid))
    else:
        conn.execute(
            """UPDATE rating_requests SET status='vervallen', skipped_count=skipped_count+1, answered_at=?,
               updated_at=? WHERE id=?""", (_stamp(now), _stamp(now), rid))
    conn.commit()
    return request_out(conn, _request(conn, rid))


def moment_label(d: Optional[str], slot: Optional[str], today: Optional[date] = None) -> str:
    if not d or not slot:
        return ""
    today = today or _now().date()
    dd = date.fromisoformat(d)
    if dd == today:
        day = "vandaag"
    elif dd == today - timedelta(days=1):
        day = "gisteren"
    elif dd == today + timedelta(days=1):
        day = "morgen"
    else:
        day = f"{DAY_NAMES[dd.weekday()]} {dd.day}-{dd.month}"
    return f"{day} {SLOT_NAMES[slot]}"


def request_out(conn: Connection, r) -> dict:
    s = conn.execute(
        """SELECT cs.recipe_id, cs.cooked_at, r.name, r.is_freezable, r.portions
           FROM cook_sessions cs JOIN recipes r ON r.id = cs.recipe_id WHERE cs.id = ?""",
        (r["cook_session_id"],)).fetchone()
    stars = conn.execute("SELECT stars FROM ratings WHERE cook_session_id = ? AND user = ?",
                         (r["cook_session_id"], r["person"])).fetchone()
    return {"id": r["id"], "sessie_id": r["cook_session_id"], "persoon": r["person"], "status": r["status"],
            "recept": s["name"], "recept_id": s["recipe_id"], "kookdatum": (local_stamp(s["cooked_at"]) or "")[:10],
            "eet_datum": r["eat_date"], "eet_vak": r["eat_slot"], "eetmoment": moment_label(r["eat_date"], r["eat_slot"]),
            "vragen_vanaf": r["due_at"], "bron": r["source"], "rating": stars["stars"] if stars else None,
            "is_freezable": bool(s["is_freezable"]), "portions": s["portions"]}


def _due_pending(conn: Connection, person: str, popup_only: bool) -> list:
    now = _stamp(_now())
    return conn.execute(
        f"""SELECT rr.* FROM rating_requests rr JOIN cook_sessions cs ON cs.id = rr.cook_session_id
            WHERE rr.person = ? AND rr.status IN ('open', 'niet_gegeten_doorgeschoven')
              AND rr.due_at IS NOT NULL AND rr.due_at <= ? {'AND rr.popup = 1' if popup_only else ''}
            ORDER BY rr.due_at, cs.cooked_at, rr.id""", (person, now)).fetchall()


def pending_for_popup(conn: Connection, person: str) -> list[dict]:
    """For the pop-up (GET /sessions/pending/{user})."""
    sync(conn)
    out = []
    for r in _due_pending(conn, person, popup_only=True):
        o = request_out(conn, r)
        out.append({"id": o["sessie_id"], "recipe_id": o["recept_id"], "recipe_name": o["recept"],
                    "cooked_at": conn.execute("SELECT cooked_at FROM cook_sessions WHERE id = ?",
                                              (o["sessie_id"],)).fetchone()[0],
                    "is_freezable": o["is_freezable"], "portions": o["portions"],
                    "request_id": o["id"], "eet_datum": o["eet_datum"], "eet_vak": o["eet_vak"],
                    "eetmoment": o["eetmoment"], "kookplan": o["bron"] == "kookplan"})
    return out


# ---------------------------------------------------------------- push

def _names(names: list[str]) -> str:
    low = [n[:1].lower() + n[1:] for n in names]
    if len(low) == 1:
        return f"de {low[0]}" if not low[0].startswith(("de ", "het ", "een ")) else low[0]
    items = [n if n.startswith(("de ", "het ", "een ")) else f"de {n}" for n in low]
    return ", ".join(items[:-1]) + " en " + items[-1]


def message_for(person: str, d: str, slot: str, names: list[str]) -> dict:
    verb = "was" if len(names) == 1 else "waren"
    return {"title": "Hoe was het eten?", "body": f"Hoe {verb} {_names(names)}?",
            "url": f"/beoordelen?persoon={person}&datum={d}&vak={slot}", "tag": f"beoordelen-{person}-{d}-{slot}"}


def push_job(conn: Connection) -> list[dict]:
    """Every minute: one push per person and moment whose ask time came (at
    most 2 hours late). Snack never gets a push. Never twice for the same moment."""
    sync(conn)
    now = _now()
    rows = conn.execute(
        """SELECT rr.*, r.name AS recipe_name FROM rating_requests rr
           JOIN cook_sessions cs ON cs.id = rr.cook_session_id JOIN recipes r ON r.id = cs.recipe_id
           WHERE rr.status IN ('open', 'niet_gegeten_doorgeschoven') AND rr.no_push = 0 AND rr.pushed_at IS NULL
             AND rr.eat_slot IN ('ontbijt', 'lunch', 'diner') AND rr.due_at <= ? AND rr.due_at >= ?
           ORDER BY rr.person, rr.eat_date, rr.eat_slot, rr.due_at, rr.id""",
        (_stamp(now), _stamp(now - FP.CATCH_UP))).fetchall()
    groups: dict[tuple, list] = {}
    for r in rows:
        groups.setdefault((r["person"], r["eat_date"], r["eat_slot"]), []).append(r)
    sent = []
    for (person, d, slot), items in groups.items():
        ids = [r["id"] for r in items]
        claimed = conn.execute(
            f"UPDATE rating_requests SET pushed_at=? WHERE pushed_at IS NULL AND id IN ({','.join('?' * len(ids))})",
            (_stamp(now), *ids)).rowcount
        conn.commit()
        if not claimed:
            continue
        names = list(dict.fromkeys(r["recipe_name"] for r in items))
        msg = message_for(person, d, slot, names)
        res = FP.send_to_all(conn, msg, kind=f"beoordelen_{slot}", person=person)
        conn.execute(f"UPDATE rating_requests SET push_count=? WHERE id IN ({','.join('?' * len(ids))})",
                     (res["gelukt"], *ids))
        conn.commit()
        sent.append({"persoon": person, "datum": d, "vak": slot, "bericht": msg, **res})
    return sent


FP.EXTRA_TICK_JOBS.append(push_job)


# ---------------------------------------------------------------- export

def _status_without_row(conn: Connection, sid: int, person: str) -> dict:
    stars = conn.execute("SELECT stars FROM ratings WHERE cook_session_id = ? AND user = ?", (sid, person)).fetchone()
    return {"status": "beoordeeld" if stars else "open", "rating": stars["stars"] if stars else None,
            "eetmoment": None}


def export_sessions(conn: Connection, ws: str, we: str) -> list[dict]:
    """Per cook session of this week: eat moment and per person status + rating.
    A session is in a week when it was cooked or first eaten in it."""
    ids = set()
    lo = (date.fromisoformat(ws) - timedelta(days=1)).isoformat()
    hi = (date.fromisoformat(we) + timedelta(days=1)).isoformat()
    for s in conn.execute(
            """SELECT id, cooked_at FROM cook_sessions WHERE finished_at IS NOT NULL
               AND substr(cooked_at, 1, 10) BETWEEN ? AND ?""", (lo, hi)):
        d = (local_stamp(s["cooked_at"]) or "")[:10]
        if ws <= d <= we:
            ids.add(s["id"])
    for r in conn.execute("SELECT DISTINCT cook_session_id FROM rating_requests WHERE eat_date BETWEEN ? AND ?",
                          (ws, we)):
        ids.add(r["cook_session_id"])
    out = []
    for sid in ids:
        s = _session(conn, sid)
        if s is None or s["finished_at"] is None:
            continue
        rows = {r["person"]: r for r in conn.execute("SELECT * FROM rating_requests WHERE cook_session_id = ?", (sid,))}
        persons = {}
        for p in PERSONS:
            r = rows.get(p)
            if r is None:
                persons[p] = _status_without_row(conn, sid, p)
                continue
            stars = conn.execute("SELECT stars FROM ratings WHERE cook_session_id = ? AND user = ?", (sid, p)).fetchone()
            persons[p] = {"status": r["status"], "rating": stars["stars"] if stars else None,
                          "eetmoment": {"datum": r["eat_date"], "vak": r["eat_slot"]} if r["eat_date"] else None}
            if r["skipped_count"]:
                persons[p]["keer_niet_gegeten"] = r["skipped_count"]
        moments = [v["eetmoment"] for v in persons.values() if v.get("eetmoment")]
        first = min(moments, key=lambda m: (m["datum"], SLOT_ORDER[m["vak"]])) if moments else None
        out.append({"sessie_id": sid, "recept": s["recipe_name"], "recept_id": s["recipe_id"],
                    "kookdatum": (local_stamp(s["cooked_at"]) or "")[:10], "eetmoment": first,
                    "eetmoment_bron": next((r["source"] for r in rows.values() if r["source"]), None),
                    "personen": persons})
    out.sort(key=lambda x: (x["kookdatum"], x["sessie_id"]))
    return out


EXPORT_UITLEG = ("kooksessies: per kooksessie het eerste eetmoment (datum + vak) en per persoon de status van de "
                 "beoordelingsvraag: open (nog niet beantwoord), beoordeeld, niet_gegeten_doorgeschoven (wacht op het "
                 "volgende eetmoment), vervallen (niet gegeten en geen volgend moment; telt niet mee) of "
                 "niet_van_toepassing (eet niet mee, of ontbijt/snack die al eerder beoordeeld is). eetmoment_bron: "
                 "kookplan, planner of starttijd.")


# ---------------------------------------------------------------- endpoints

@router.get("/open")
def open_questions(persoon: str, datum: Optional[str] = None, vak: Optional[str] = None,
                   conn: Connection = Depends(get_db)):
    if persoon not in PERSONS:
        raise HTTPException(400, "persoon moet michael of rachel zijn")
    sync(conn)
    rows = _due_pending(conn, persoon, popup_only=False)
    items = [request_out(conn, r) for r in rows]
    if datum and vak:
        mine = [i for i in items if i["eet_datum"] == datum and i["eet_vak"] == vak]
        other = len(items) - len(mine)
        items = mine
    else:
        other = 0
    return {"persoon": persoon, "items": items, "andere_open": other}


@router.post("/{rid:int}/sterren")
def rate(rid: int, payload: dict = Body(...), conn: Connection = Depends(get_db)):
    r = _request(conn, rid)
    stars = payload.get("sterren")
    if isinstance(stars, bool) or not isinstance(stars, (int, float)) or not 1 <= stars <= 5 or (stars * 2) % 1:
        raise HTTPException(400, "Sterren moeten 1 t/m 5 zijn, in stappen van 0,5")
    conn.execute(
        """INSERT INTO ratings (cook_session_id, user, stars) VALUES (?,?,?)
           ON CONFLICT(cook_session_id, user) DO UPDATE SET stars=excluded.stars, rated_at=datetime('now')""",
        (r["cook_session_id"], r["person"], float(stars)))
    mark_rated(conn, r["cook_session_id"], r["person"])
    conn.commit()
    return request_out(conn, _request(conn, rid))


@router.post("/{rid:int}/niet-gegeten")
def skip(rid: int, conn: Connection = Depends(get_db)):
    return not_eaten(conn, rid)


def planned_elsewhere(conn: Connection, recipe_id: int, d: date, days: int) -> bool:
    """True when the recipe already has a planner slot from d up to d+days, or
    a kookplan moment on d. Then a finished cook does not also fill d's diner."""
    end = (d + timedelta(days=days)).isoformat()
    if conn.execute(
            """SELECT 1 FROM plan_slots WHERE recipe_id = ? AND date BETWEEN ? AND ?
               UNION SELECT 1 FROM plan_slot_sides WHERE recipe_id = ? AND date BETWEEN ? AND ?
               UNION SELECT 1 FROM plan_slot_persons WHERE recipe_id = ? AND date BETWEEN ? AND ?""",
            (recipe_id, d.isoformat(), end, recipe_id, d.isoformat(), end,
             recipe_id, d.isoformat(), end)).fetchone():
        return True
    return conn.execute("SELECT 1 FROM cook_plan_items WHERE recipe_id = ? AND date = ?",
                        (recipe_id, d.isoformat())).fetchone() is not None



# ---------------------------------------------------------------- snel beoordelen

QUICK_SLOTS = ("ontbijt", "lunch", "snack")
HIDE_PREFIX = "snel_verborgen:"
HIDE_KEEP_DAYS = 7


def _sessions_on(conn: Connection, recipe_id: int, iso: str) -> list:
    """Finished or not, cook sessions of a recipe whose local date is iso (newest first)."""
    rows = conn.execute("SELECT * FROM cook_sessions WHERE recipe_id = ? ORDER BY id DESC", (recipe_id,)).fetchall()
    return [r for r in rows if (local_stamp(r["cooked_at"]) or "")[:10] == iso]


def _rating_on(conn: Connection, recipe_id: int, iso: str, person: str) -> Optional[float]:
    for s in _sessions_on(conn, recipe_id, iso):
        r = conn.execute("SELECT stars FROM ratings WHERE cook_session_id = ? AND user = ?", (s["id"], person)).fetchone()
        if r:
            return r["stars"]
    return None


def quick_items(conn: Connection, person: str, iso: Optional[str] = None) -> list[dict]:
    """Today's planned ontbijt/lunch/snack dishes of this person whose ask
    time passed, not hidden, not rated today and not asked by the normal
    rating flow for that moment. Diner is never in here."""
    from app import meals
    now = _now()
    iso = iso or now.date().isoformat()
    times = ask_times(conn)
    hidden = {r[0] for r in conn.execute("SELECT key FROM app_settings WHERE key LIKE ?",
                                         (f"{HIDE_PREFIX}{person}:{iso}:%",))}
    items = {r["id"]: r["recipe_id"] for r in conn.execute("SELECT id, recipe_id FROM freezer_items")}
    out, seen = [], set()
    for m in meals.slot_meals(conn, iso, iso):
        slot = m["slot"]
        if m["person"] != person or slot not in QUICK_SLOTS or m["kind"] == "elders":
            continue
        rid = m["recipe_id"] or items.get(m["freezer_item_id"])
        if not rid or (slot, rid) in seen:
            continue
        if iso == now.date().isoformat() and _stamp(now) < f"{iso} {times[slot]}":
            continue
        if iso > now.date().isoformat() or f"{HIDE_PREFIX}{person}:{iso}:{slot}" in hidden:
            continue
        if _rating_on(conn, rid, iso, person) is not None:
            continue
        asked = conn.execute(
            """SELECT 1 FROM rating_requests rr JOIN cook_sessions cs ON cs.id = rr.cook_session_id
               WHERE cs.recipe_id = ? AND rr.person = ? AND rr.eat_date = ? AND rr.eat_slot = ?
                 AND rr.status IN ('open', 'niet_gegeten_doorgeschoven', 'beoordeeld')""",
            (rid, person, iso, slot)).fetchone()
        if asked:
            continue
        seen.add((slot, rid))
        name = conn.execute("SELECT name FROM recipes WHERE id = ?", (rid,)).fetchone()
        last = conn.execute(
            """SELECT rt.stars FROM ratings rt JOIN cook_sessions cs ON cs.id = rt.cook_session_id
               WHERE cs.recipe_id = ? AND rt.user = ? ORDER BY rt.rated_at DESC, rt.id DESC LIMIT 1""",
            (rid, person)).fetchone()
        out.append({"datum": iso, "vak": slot, "recept_id": rid, "recept": name["name"] if name else m["name"],
                    "vorige_beoordeling": last["stars"] if last else None})
    out.sort(key=lambda x: SLOT_ORDER[x["vak"]])
    return out


def quick_rate(conn: Connection, person: str, recipe_id: int, iso: str, slot: str, stars: float) -> dict:
    """Store a rating for a dish eaten on iso: reuses that day's cook session
    of the recipe (made finished if needed) or makes a finished one, like the
    rating import. A new session gets no question for the other person (no
    push or pop-up); they can still rate it. Does not commit."""
    sessions = _sessions_on(conn, recipe_id, iso)
    stamp = _stamp(_now())
    if sessions:
        sid = sessions[0]["id"]
        conn.execute("UPDATE cook_sessions SET finished_at = COALESCE(finished_at, cooked_at) WHERE id = ?", (sid,))
        created = False
    else:
        t = ask_times(conn).get(slot, "12:00")
        when = datetime.combine(date.fromisoformat(iso), time.fromisoformat(t), FP.TZ).astimezone(timezone.utc)
        when_s = when.isoformat()
        sid = conn.execute(
            """INSERT INTO cook_sessions
               (recipe_id, cooked_at, cooked_by, cooking_mode, current_step, finished_at, last_activity_at, notes)
               VALUES (?,?,NULL,1,0,?,?,?)""",
            (recipe_id, when_s, when_s, when_s, f"Snel beoordeeld ({slot})")).lastrowid
        for p in PERSONS:
            conn.execute(
                """INSERT OR IGNORE INTO rating_requests
                   (cook_session_id, person, status, eat_date, eat_slot, source, reason, no_push, popup,
                    created_at, updated_at)
                   VALUES (?,?,?,?,?,'snel',?,1,0,?,?)""",
                (sid, p, "beoordeeld" if p == person else "niet_van_toepassing", iso, slot,
                 None if p == person else "snel_beoordelen", stamp, stamp))
        created = True
    conn.execute(
        """INSERT INTO ratings (cook_session_id, user, stars) VALUES (?,?,?)
           ON CONFLICT(cook_session_id, user) DO UPDATE SET stars=excluded.stars, rated_at=datetime('now')""",
        (sid, person, float(stars)))
    mark_rated(conn, sid, person)
    return {"sessie_id": sid, "nieuwe_sessie": created}


def _hide_key(person: str, iso: str, slot: str) -> str:
    return f"{HIDE_PREFIX}{person}:{iso}:{slot}"


@router.get("/snel")
def quick_list(persoon: str, datum: Optional[str] = None, conn: Connection = Depends(get_db)):
    if persoon not in PERSONS:
        raise HTTPException(400, "persoon moet michael of rachel zijn")
    iso = FP._parse_date(datum) if datum else None
    if datum and not iso:
        raise HTTPException(400, "datum moet JJJJ-MM-DD zijn")
    sync(conn)
    return {"persoon": persoon, "datum": iso or _now().date().isoformat(), "items": quick_items(conn, persoon, iso)}


@router.post("/snel")
def quick_save(payload: dict = Body(...), conn: Connection = Depends(get_db)):
    """{"persoon", "recept_id", "datum" (default today), "vak", "sterren"}."""
    person = payload.get("persoon")
    if person not in PERSONS:
        raise HTTPException(400, "persoon moet michael of rachel zijn")
    slot = payload.get("vak")
    if slot not in SLOTS:
        raise HTTPException(400, "vak moet ontbijt, lunch, diner of snack zijn")
    iso = FP._parse_date(payload.get("datum")) if payload.get("datum") else _now().date().isoformat()
    if not iso or iso > _now().date().isoformat():
        raise HTTPException(400, "datum moet JJJJ-MM-DD zijn en niet in de toekomst")
    rid = payload.get("recept_id")
    if isinstance(rid, bool) or not isinstance(rid, int) or not conn.execute(
            "SELECT 1 FROM recipes WHERE id = ?", (rid,)).fetchone():
        raise HTTPException(400, "recept_id ontbreekt of bestaat niet")
    stars = payload.get("sterren")
    if isinstance(stars, bool) or not isinstance(stars, (int, float)) or not 1 <= stars <= 5 or (stars * 2) % 1:
        raise HTTPException(400, "Sterren moeten 1 t/m 5 zijn, in stappen van 0,5")
    res = quick_rate(conn, person, rid, iso, slot, stars)
    conn.commit()
    return {"persoon": person, "recept_id": rid, "datum": iso, "vak": slot, "sterren": float(stars), **res}


@router.post("/snel/verbergen")
def quick_hide(payload: dict = Body(...), conn: Connection = Depends(get_db)):
    """{"persoon", "datum" (default today), "vak"}: hide the quick cards of
    that slot for that person and day."""
    person = payload.get("persoon")
    slot = payload.get("vak")
    if person not in PERSONS or slot not in SLOTS:
        raise HTTPException(400, "persoon en vak zijn nodig")
    iso = FP._parse_date(payload.get("datum")) if payload.get("datum") else _now().date().isoformat()
    if not iso:
        raise HTTPException(400, "datum moet JJJJ-MM-DD zijn")
    conn.execute("INSERT OR REPLACE INTO app_settings (key, value) VALUES (?, ?)",
                 (_hide_key(person, iso, slot), _stamp(_now())))
    old = (_now().date() - timedelta(days=HIDE_KEEP_DAYS)).isoformat()
    for r in conn.execute("SELECT key FROM app_settings WHERE key LIKE ?", (f"{HIDE_PREFIX}%",)).fetchall():
        if r[0].split(":")[2] < old:
            conn.execute("DELETE FROM app_settings WHERE key = ?", (r[0],))
    conn.commit()
    return {"verborgen": True, "persoon": person, "datum": iso, "vak": slot}
