from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, Form
from sqlite3 import Connection
from pathlib import Path
from datetime import datetime, timedelta, timezone
from typing import Optional
import aiofiles
import uuid

from app.config import UPLOAD_DIR
from app.database import get_db
from app.models import (
    CookSessionIn, CookSessionOut, RatingIn, PendingReviewOut, User,
    StepAdvanceIn, TimerStartIn, ActiveSessionOut, SessionGroupCreateIn,
    SessionGroupOut, StepTimeConfirmIn, GroupSessionOut, LogMealIn,
)
from app.routers import beoordelen
from app.routers.planner import sync_cooked_meal
from app.timing import (
    estimate_remaining, is_outlier, recipe_typical_seconds, recompute_step_duration,
)

router = APIRouter(prefix="/sessions", tags=["sessions"])

ALLOWED_EXTENSIONS = {'.jpg', '.jpeg', '.png', '.webp', '.heic'}

# A session is considered abandoned once it's been this long since the cook
# last interacted with it — but a running timer's own end time counts as
# activity too, so waiting out a long bake never gets flagged mid-countdown
# (see _is_stale).
INACTIVITY_TIMEOUT_SECONDS = 60 * 60

# Guards against accidental double-taps (e.g. tapping "volgende" twice)
# logging a near-zero-second "step" that would drag the average down.
# (Outlier tolerance + the EWMA learning itself live in app/timing.py.)
MIN_LOGGABLE_SECONDS = 3

_ACTIVE_SESSION_SELECT = """
    SELECT cs.id, cs.recipe_id, cs.cooked_by, cs.current_step,
           cs.timer_seconds, cs.timer_started_at, cs.step_started_at,
           cs.cooked_at, cs.finished_at, cs.last_activity_at, cs.group_id,
           r.name AS recipe_name, r.cook_time
    FROM cook_sessions cs
    JOIN recipes r ON r.id = cs.recipe_id
    WHERE cs.cooking_mode = 1 AND cs.finished_at IS NULL
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _parse_aware(value: str) -> datetime:
    dt = datetime.fromisoformat(value)
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _timer_is_live(row: dict, now: datetime) -> bool:
    """A timer that's been started and hasn't counted down to zero yet."""
    if row["timer_seconds"] is None or row["timer_started_at"] is None:
        return False
    return _parse_aware(row["timer_started_at"]) + timedelta(seconds=row["timer_seconds"]) > now


def _is_stale(row: dict, now: datetime) -> bool:
    if row["finished_at"] is not None:
        return False
    reference_raw = row["last_activity_at"] or row["step_started_at"] or row["cooked_at"]
    reference = _parse_aware(reference_raw)
    if row["timer_seconds"] is not None and row["timer_started_at"] is not None:
        timer_end = _parse_aware(row["timer_started_at"]) + timedelta(seconds=row["timer_seconds"])
        if timer_end > reference:
            reference = timer_end
    return (now - reference).total_seconds() > INACTIVITY_TIMEOUT_SECONDS


def _main_step_rows(conn: Connection, recipe_id: int) -> list[dict]:
    return [dict(r) for r in conn.execute(
        "SELECT sort_order, wait_time_minutes, description FROM steps WHERE recipe_id=? AND track='main' ORDER BY sort_order",
        (recipe_id,)
    ).fetchall()]


def _timer_remaining(row: dict) -> Optional[int]:
    if row["timer_seconds"] is None or row["timer_started_at"] is None:
        return None
    elapsed = (datetime.now(timezone.utc) - _parse_aware(row["timer_started_at"])).total_seconds()
    return max(0, round(row["timer_seconds"] - elapsed))


def _session_estimate(conn: Connection, row: dict, cook_time: Optional[int], main_steps: list[dict]):
    """(mid, low, high) seconds remaining for an in-progress cook, or None.

    Budget is the recipe's learned typical duration when we have one, else the
    authored cook_time; app.timing spreads it over the steps that have neither
    a learned average nor an authored wait time.
    """
    if not main_steps:
        return None
    budget = recipe_typical_seconds(conn, row["recipe_id"])
    if budget is None and cook_time is not None:
        budget = cook_time * 60
    return estimate_remaining(
        conn, row["recipe_id"], budget, main_steps, row["current_step"],
        _timer_remaining(row), row["step_started_at"], datetime.now(timezone.utc),
    )


def _active_session_out(conn: Connection, row: dict) -> dict:
    main_steps = _main_step_rows(conn, row["recipe_id"])
    active_timer_remaining = _timer_remaining(row)
    est = _session_estimate(conn, row, row["cook_time"], main_steps)

    return {
        "session_id": row["id"],
        "recipe_id": row["recipe_id"],
        "recipe_name": row["recipe_name"],
        "cooked_by": row["cooked_by"],
        "current_step": row["current_step"],
        "total_steps": len(main_steps),
        "active_timer_remaining_seconds": active_timer_remaining,
        "estimated_remaining_seconds": est[0] if est else None,
        "estimated_remaining_low_seconds": est[1] if est else None,
        "estimated_remaining_high_seconds": est[2] if est else None,
        "is_stale": _is_stale(row, datetime.now(timezone.utc)),
        "group_id": row["group_id"],
    }


def _log_step_time(conn: Connection, recipe_id: int, track: str, sort_order: int, cook_session_id: int, seconds: int) -> None:
    if seconds < MIN_LOGGABLE_SECONDS:
        return
    existing = conn.execute(
        "SELECT avg_seconds, stddev_seconds, sample_count FROM step_durations WHERE recipe_id=? AND track=? AND sort_order=?",
        (recipe_id, track, sort_order)
    ).fetchone()

    if existing is None or existing["sample_count"] == 0:
        # First-ever observation — nothing to compare against, becomes the baseline.
        counted: Optional[int] = 1
    elif is_outlier(existing["avg_seconds"], existing["stddev_seconds"], existing["sample_count"], seconds):
        # Too far off the running average to fold in silently — held as a
        # pending sample (counted=NULL, untouched average). _fetch_session
        # surfaces it via pending_step_confirmation until the frontend calls
        # /sessions/step-time/{id}/confirm.
        counted = None
    else:
        counted = 1

    conn.execute(
        "INSERT INTO step_time_logs (recipe_id, track, sort_order, cook_session_id, seconds, counted) VALUES (?,?,?,?,?,?)",
        (recipe_id, track, sort_order, cook_session_id, seconds, counted)
    )
    if counted == 1:
        recompute_step_duration(conn, recipe_id, track, sort_order)


def _undo_counted_step_times(conn: Connection, session_id: int) -> None:
    # Quitting mid-cook (the explicit "Stop met koken" button or abandoning a
    # stale session) must not leave this session's step times baked into the
    # learned averages. Drop all of this session's samples, then replay the
    # EWMA for each affected step from whatever's left (or clear the row if
    # this session was the only contributor). Pending/declined samples never
    # touched step_durations, so dropping them is a no-op there.
    affected = conn.execute(
        "SELECT DISTINCT recipe_id, track, sort_order FROM step_time_logs WHERE cook_session_id=? AND counted=1",
        (session_id,)
    ).fetchall()
    conn.execute("DELETE FROM step_time_logs WHERE cook_session_id=?", (session_id,))
    for row in affected:
        recompute_step_duration(conn, row["recipe_id"], row["track"], row["sort_order"])


def _fetch_session(conn: Connection, session_id: int) -> dict:
    row = conn.execute("SELECT * FROM cook_sessions WHERE id = ?", (session_id,)).fetchone()
    if not row:
        raise HTTPException(404, "Session not found")
    s = dict(row)
    s["is_stale"] = _is_stale(s, datetime.now(timezone.utc))
    s["ratings"] = [dict(r) for r in conn.execute(
        "SELECT * FROM ratings WHERE cook_session_id = ?", (session_id,)
    ).fetchall()]
    s["photos"] = [dict(p) for p in conn.execute(
        "SELECT id, file_path, uploaded_by FROM photos WHERE cook_session_id = ? ORDER BY uploaded_at", (session_id,)
    ).fetchall()]
    pending = conn.execute(
        """SELECT stl.id as log_id, stl.track, stl.sort_order, stl.seconds, sd.avg_seconds
           FROM step_time_logs stl
           LEFT JOIN step_durations sd
             ON sd.recipe_id = stl.recipe_id AND sd.track = stl.track AND sd.sort_order = stl.sort_order
           WHERE stl.cook_session_id = ? AND stl.counted IS NULL
           ORDER BY stl.id DESC LIMIT 1""",
        (session_id,)
    ).fetchone()
    s["pending_step_confirmation"] = dict(pending) if pending else None

    # Whole-cook "time remaining" estimate — only meaningful while a
    # cooking-mode session is actually in progress (the person cooking sees
    # this in CookingMode; the other person sees it via /sessions/active).
    s["estimated_remaining_seconds"] = None
    s["estimated_remaining_low_seconds"] = None
    s["estimated_remaining_high_seconds"] = None
    if s["cooking_mode"] and s["finished_at"] is None:
        cook_time = conn.execute(
            "SELECT cook_time FROM recipes WHERE id = ?", (s["recipe_id"],)
        ).fetchone()
        est = _session_estimate(
            conn, s, cook_time["cook_time"] if cook_time else None,
            _main_step_rows(conn, s["recipe_id"]),
        )
        if est:
            (s["estimated_remaining_seconds"],
             s["estimated_remaining_low_seconds"],
             s["estimated_remaining_high_seconds"]) = est
    return s


@router.get("/recipe/{recipe_id}", response_model=list[CookSessionOut])
def list_sessions_for_recipe(recipe_id: int, conn: Connection = Depends(get_db)):
    rows = conn.execute(
        "SELECT id FROM cook_sessions WHERE recipe_id = ? ORDER BY cooked_at DESC", (recipe_id,)
    ).fetchall()
    return [_fetch_session(conn, row["id"]) for row in rows]


@router.post("/", response_model=CookSessionOut, status_code=201)
def create_session(body: CookSessionIn, conn: Connection = Depends(get_db)):
    # Only one *unpaired* in-progress cooking-mode session per person at a
    # time — combining two recipes is only sanctioned via the explicit
    # "Kook samen met..." pairing flow (POST /sessions/group), which creates
    # both sessions together atomically instead of letting them accumulate
    # ad hoc.
    if body.cooking_mode and body.cooked_by is not None:
        existing = conn.execute(
            "SELECT id FROM cook_sessions WHERE cooked_by=? AND cooking_mode=1 AND finished_at IS NULL",
            (body.cooked_by.value,)
        ).fetchone()
        if existing:
            raise HTTPException(
                400,
                "Er is al een kooksessie in uitvoering. Gebruik 'Kook samen met...' om een tweede recept te combineren."
            )

    cooked_at = body.cooked_at or _now()
    # Cooking-mode sessions start "in progress" (finished_at=NULL, on step 0);
    # everything else behaves exactly like the old instant-log flow (done immediately).
    step_started_at = _now() if body.cooking_mode else None
    finished_at = None if body.cooking_mode else cooked_at
    cur = conn.execute(
        """INSERT INTO cook_sessions
           (recipe_id, cooked_at, notes, cooked_by, cooking_mode, current_step, step_started_at, finished_at, last_activity_at)
           VALUES (?,?,?,?,?,?,?,?,?)""",
        (body.recipe_id, cooked_at, body.notes, body.cooked_by, int(body.cooking_mode), 0, step_started_at, finished_at, step_started_at)
    )
    conn.commit()
    return _fetch_session(conn, cur.lastrowid)


@router.post("/log", response_model=CookSessionOut, status_code=201)
def log_meal(body: LogMealIn, conn: Connection = Depends(get_db)):
    """Retroactively record a meal that was eaten (e.g. yesterday).

    Like a finished cooking-mode session: it's done immediately, it lands on
    that day's menu (asking first if the day is taken, via plan_conflict), and
    it expects a rating from BOTH users through the review gate.
    """
    if not conn.execute("SELECT id FROM recipes WHERE id=?", (body.recipe_id,)).fetchone():
        raise HTTPException(404, "Recept niet gevonden")
    when = _parse_aware(body.cooked_at)
    cur = conn.execute(
        """INSERT INTO cook_sessions
           (recipe_id, cooked_at, cooked_by, cooking_mode, current_step, finished_at, last_activity_at)
           VALUES (?,?,?,1,0,?,?)""",
        (body.recipe_id, when.isoformat(),
         body.cooked_by.value if body.cooked_by else None,
         when.isoformat(), when.isoformat()),
    )
    session_id = cur.lastrowid
    conflict = None
    # Already planned that day (any slot): it was eaten there, no dinner conflict.
    if not beoordelen.planned_elsewhere(conn, body.recipe_id, when.date(), 0):
        conflict = sync_cooked_meal(conn, body.recipe_id, when.date())
    conn.commit()
    result = _fetch_session(conn, session_id)
    result["plan_conflict"] = conflict
    return result


@router.post("/group", response_model=SessionGroupOut, status_code=201)
def create_session_group(body: SessionGroupCreateIn, conn: Connection = Depends(get_db)):
    # "Kook samen met..." — starts exactly two linked cooking-mode sessions at
    # once (e.g. the oven dish + the fresh flatbread), so their timers can be
    # tracked together and CookingMode can offer a switcher between them.
    if body.cooked_by is not None:
        existing = conn.execute(
            "SELECT id FROM cook_sessions WHERE cooked_by=? AND cooking_mode=1 AND finished_at IS NULL",
            (body.cooked_by.value,)
        ).fetchone()
        if existing:
            raise HTTPException(400, "Er is al een kooksessie in uitvoering.")

    for recipe_id in body.recipe_ids:
        if not conn.execute("SELECT id FROM recipes WHERE id=?", (recipe_id,)).fetchone():
            raise HTTPException(404, f"Recept {recipe_id} niet gevonden")

    cur = conn.execute("INSERT INTO session_groups DEFAULT VALUES")
    group_id = cur.lastrowid

    session_ids = []
    for recipe_id in body.recipe_ids:
        now = _now()
        cur2 = conn.execute(
            """INSERT INTO cook_sessions
               (recipe_id, cooked_at, cooked_by, cooking_mode, current_step, step_started_at, finished_at, last_activity_at, group_id)
               VALUES (?,?,?,1,0,?,NULL,?,?)""",
            (recipe_id, now, body.cooked_by.value if body.cooked_by else None, now, now, group_id)
        )
        session_ids.append(cur2.lastrowid)
    conn.commit()
    return {"group_id": group_id, "sessions": [_fetch_session(conn, sid) for sid in session_ids]}


@router.get("/group/{group_id}", response_model=list[GroupSessionOut])
def get_session_group(group_id: int, conn: Connection = Depends(get_db)):
    rows = conn.execute(
        """SELECT cs.id as session_id, cs.recipe_id, cs.finished_at, r.name as recipe_name
           FROM cook_sessions cs JOIN recipes r ON r.id = cs.recipe_id
           WHERE cs.group_id=? ORDER BY cs.id""",
        (group_id,)
    ).fetchall()
    if not rows:
        raise HTTPException(404, "Session group not found")
    return [dict(r) for r in rows]


@router.get("/in-progress", response_model=list[ActiveSessionOut])
def in_progress_sessions(conn: Connection = Depends(get_db)):
    # Every cooking-mode session still in progress (both users, any grouping)
    # — powers the app-wide persistent timer bar, which (unlike /active) never
    # collapses multiple concurrent sessions down to just the latest one.
    rows = conn.execute(_ACTIVE_SESSION_SELECT + " ORDER BY cs.last_activity_at DESC").fetchall()
    return [_active_session_out(conn, dict(row)) for row in rows]


@router.get("/active", response_model=Optional[ActiveSessionOut])
def active_session(conn: Connection = Depends(get_db)):
    # Most-recently-active in-progress session. Kept singular (rather than a
    # list) for backward compatibility with the external dashboard endpoint;
    # see /sessions/in-progress for the full list used inside the app.
    row = conn.execute(_ACTIVE_SESSION_SELECT + " ORDER BY cs.last_activity_at DESC LIMIT 1").fetchone()
    if not row:
        return None
    return _active_session_out(conn, dict(row))


@router.post("/{session_id}/step", response_model=CookSessionOut)
def advance_step(session_id: int, body: StepAdvanceIn, conn: Connection = Depends(get_db)):
    session = _fetch_session(conn, session_id)
    if session["finished_at"] is not None:
        raise HTTPException(400, "Cooking session is already finished")
    main_steps = _main_step_rows(conn, session["recipe_id"])
    total_steps = len(main_steps)
    if not (0 <= body.step_index < total_steps):
        raise HTTPException(400, "step_index out of range")

    current_time = datetime.now(timezone.utc)

    # A timer is still counting down on the current step — the cook is looking
    # ahead or back while they wait, not moving on. Don't stop the timer, don't
    # move the tracked step, don't record a (partial) step time. The real
    # advance happens once the timer's done and this is called again.
    if _timer_is_live(session, current_time):
        conn.execute(
            "UPDATE cook_sessions SET last_activity_at=? WHERE id=?",
            (current_time.isoformat(), session_id)
        )
        conn.commit()
        return _fetch_session(conn, session_id)

    if session["step_started_at"] and 0 <= session["current_step"] < total_steps:
        left_step = main_steps[session["current_step"]]
        # A wait step's elapsed time only means something once its timer has
        # actually run — without one it's just "time until the cook clicked
        # past", which is noise. (A live timer already returned above.)
        timer_ran = session["timer_seconds"] is not None
        if not left_step["wait_time_minutes"] or timer_ran:
            elapsed = (current_time - _parse_aware(session["step_started_at"])).total_seconds()
            _log_step_time(conn, session["recipe_id"], "main", left_step["sort_order"], session_id, round(elapsed))

    now = current_time.isoformat()
    conn.execute(
        """UPDATE cook_sessions SET current_step=?, step_started_at=?, timer_seconds=NULL, timer_started_at=NULL, last_activity_at=?
           WHERE id=?""",
        (body.step_index, now, now, session_id)
    )
    conn.commit()
    return _fetch_session(conn, session_id)


@router.post("/step-time/{log_id}/confirm", response_model=CookSessionOut)
def confirm_step_time(log_id: int, body: StepTimeConfirmIn, conn: Connection = Depends(get_db)):
    log = conn.execute("SELECT * FROM step_time_logs WHERE id=?", (log_id,)).fetchone()
    if not log:
        raise HTTPException(404, "Step time log not found")
    if log["counted"] is not None:
        raise HTTPException(400, "This step time was already confirmed")

    conn.execute("UPDATE step_time_logs SET counted=? WHERE id=?", (1 if body.counted else 0, log_id))
    if body.counted:
        recompute_step_duration(conn, log["recipe_id"], log["track"], log["sort_order"])
    conn.commit()
    return _fetch_session(conn, log["cook_session_id"])


@router.post("/{session_id}/timer", response_model=CookSessionOut)
def start_timer(session_id: int, body: TimerStartIn, conn: Connection = Depends(get_db)):
    _fetch_session(conn, session_id)
    now = _now()
    conn.execute(
        "UPDATE cook_sessions SET timer_seconds=?, timer_started_at=?, last_activity_at=? WHERE id=?",
        (body.seconds, now, now, session_id)
    )
    conn.commit()
    return _fetch_session(conn, session_id)


@router.delete("/{session_id}/timer", status_code=204)
def clear_timer(session_id: int, conn: Connection = Depends(get_db)):
    _fetch_session(conn, session_id)
    conn.execute(
        "UPDATE cook_sessions SET timer_seconds=NULL, timer_started_at=NULL, last_activity_at=? WHERE id=?",
        (_now(), session_id)
    )
    conn.commit()


@router.post("/{session_id}/touch", status_code=204)
def touch_session(session_id: int, conn: Connection = Depends(get_db)):
    # Lightweight heartbeat pinged by the frontend while the cooking page is
    # open and visible, so reading a step for a while without pressing
    # anything doesn't get mistaken for having walked away.
    session = _fetch_session(conn, session_id)
    if session["finished_at"] is not None:
        raise HTTPException(400, "Cooking session is already finished")
    conn.execute("UPDATE cook_sessions SET last_activity_at=? WHERE id=?", (_now(), session_id))
    conn.commit()


@router.delete("/{session_id}", status_code=204)
def delete_session(session_id: int, conn: Connection = Depends(get_db)):
    # Abandons an in-progress session — used by both the "restart cooking
    # session?" stale-session dialog and the explicit "Stop met koken"
    # button. Finished sessions carry review/photo/freezer history and must
    # never be deletable this way.
    session = _fetch_session(conn, session_id)
    if session["finished_at"] is not None:
        raise HTTPException(400, "Cannot delete a finished cooking session")
    _undo_counted_step_times(conn, session_id)
    conn.execute("DELETE FROM cook_sessions WHERE id=?", (session_id,))
    conn.commit()


# A cook shorter than this is treated as a mis-tap / instant log, not a real
# timed session, so it doesn't pollute the recipe's learned typical duration.
MIN_ACTIVE_SECONDS = 60


@router.post("/{session_id}/finish", response_model=CookSessionOut)
def finish_cooking(session_id: int, conn: Connection = Depends(get_db)):
    session = _fetch_session(conn, session_id)
    first_finish = session["finished_at"] is None
    now_dt = datetime.now(timezone.utc)
    if first_finish and session["cooking_mode"] and session["step_started_at"] and not _timer_is_live(session, now_dt):
        main_steps = _main_step_rows(conn, session["recipe_id"])
        if 0 <= session["current_step"] < len(main_steps):
            leaving = main_steps[session["current_step"]]
            timer_ran = session["timer_seconds"] is not None
            if not leaving["wait_time_minutes"] or timer_ran:
                elapsed = (now_dt - _parse_aware(session["step_started_at"])).total_seconds()
                _log_step_time(
                    conn, session["recipe_id"], "main", leaving["sort_order"],
                    session_id, round(elapsed)
                )
    if first_finish:
        # Whole-cook wall-clock duration — a recipe-level signal that survives
        # step edits, unlike the per-step step_durations history. Skipped for
        # near-instant sessions (a retroactive log, or a fat-fingered finish).
        active_seconds = None
        if session["cooking_mode"]:
            total = (datetime.now(timezone.utc) - _parse_aware(session["cooked_at"])).total_seconds()
            if total >= MIN_ACTIVE_SECONDS:
                active_seconds = round(total)
        conn.execute(
            "UPDATE cook_sessions SET finished_at=?, active_seconds=? WHERE id=?",
            (_now(), active_seconds, session_id)
        )
    else:
        conn.execute("UPDATE cook_sessions SET finished_at=? WHERE id=?", (_now(), session_id))
    # A finished cook lands on its day's menu (the day it was started), asking
    # first via plan_conflict if that day already holds a different meal.
    # Not when this recipe is already planned this week or in today's kookplan
    # (meal prep: cooked now, eaten later in its own slots).
    cook_day = beoordelen.local_start(session["cooked_at"])[0] or _parse_aware(session["cooked_at"]).date()
    conflict = None
    if not beoordelen.planned_elsewhere(conn, session["recipe_id"], cook_day, beoordelen.PLANNER_WINDOW_DAYS):
        conflict = sync_cooked_meal(conn, session["recipe_id"], _parse_aware(session["cooked_at"]).date())
    conn.commit()
    result = _fetch_session(conn, session_id)
    result["plan_conflict"] = conflict
    return result


@router.get("/pending/{user}", response_model=list[PendingReviewOut])
def pending_reviews(user: User, conn: Connection = Depends(get_db)):
    # The pop-up asks after the first time this person EATS the cook session
    # (see app/routers/beoordelen.py), not right after cooking.
    return beoordelen.pending_for_popup(conn, user.value)


@router.post("/{session_id}/rate", response_model=CookSessionOut)
def rate_session(session_id: int, body: RatingIn, conn: Connection = Depends(get_db)):
    _fetch_session(conn, session_id)
    conn.execute(
        """INSERT INTO ratings (cook_session_id, user, stars)
           VALUES (?,?,?)
           ON CONFLICT(cook_session_id, user) DO UPDATE SET stars=excluded.stars, rated_at=datetime('now')""",
        (session_id, body.user, body.stars)
    )
    beoordelen.mark_rated(conn, session_id, body.user.value)
    conn.commit()
    return _fetch_session(conn, session_id)


@router.delete("/{session_id}/rate/{user}", status_code=204)
def delete_rating(session_id: int, user: User, conn: Connection = Depends(get_db)):
    _fetch_session(conn, session_id)
    conn.execute(
        "DELETE FROM ratings WHERE cook_session_id = ? AND user = ?",
        (session_id, user.value)
    )
    beoordelen.unmark_rated(conn, session_id, user.value)
    conn.commit()


@router.post("/{session_id}/photo", response_model=CookSessionOut)
async def upload_photo(
    session_id: int,
    file: UploadFile = File(...),
    uploaded_by: User = Form(...),
    conn: Connection = Depends(get_db),
):
    _fetch_session(conn, session_id)
    suffix = Path(file.filename).suffix.lower() if file.filename else '.jpg'
    if suffix not in ALLOWED_EXTENSIONS:
        raise HTTPException(400, f"Unsupported file type '{suffix}'. Allowed: {', '.join(sorted(ALLOWED_EXTENSIONS))}")
    filename = f"{uuid.uuid4()}{suffix}"
    dest = UPLOAD_DIR / filename
    async with aiofiles.open(dest, "wb") as f:
        content = await file.read()
        await f.write(content)
    conn.execute(
        "INSERT INTO photos (cook_session_id, file_path, uploaded_by) VALUES (?,?,?)",
        (session_id, f"/uploads/{filename}", uploaded_by.value)
    )
    conn.commit()
    return _fetch_session(conn, session_id)


@router.delete("/{session_id}/photo/{photo_id}", status_code=204)
def delete_photo(session_id: int, photo_id: int, conn: Connection = Depends(get_db)):
    _fetch_session(conn, session_id)
    row = conn.execute(
        "SELECT file_path FROM photos WHERE id = ? AND cook_session_id = ?", (photo_id, session_id)
    ).fetchone()
    if not row:
        raise HTTPException(404, "Photo not found")
    conn.execute("DELETE FROM photos WHERE id = ?", (photo_id,))
    conn.commit()
    (UPLOAD_DIR / Path(row["file_path"]).name).unlink(missing_ok=True)


@router.get("/{session_id}", response_model=CookSessionOut)
def get_session(session_id: int, conn: Connection = Depends(get_db)):
    return _fetch_session(conn, session_id)
