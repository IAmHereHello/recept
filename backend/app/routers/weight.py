"""Weight tracker for the two fixed users (Gewicht page).

One measurement per person per week, where a week runs Sunday..Saturday
(Michael and Rachel weigh in on Saturday, the last day of that week).
GET /weight/overview is both what the page renders and what an external
Claude skill reads weekly; PUT /weight/profiles/{person}/kcal-target is how
that skill writes back its calorie target. Same trust model as the rest of
the app: no auth here, the whole site sits behind Cloudflare Access.
"""
from datetime import date, datetime, timedelta
from sqlite3 import Connection
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException

from app.database import get_db
from app.models import KcalTargetIn, User, WeightMeasurementIn, WeightProfileIn

router = APIRouter(prefix="/weight", tags=["weight"])

DISPLAY_NAMES = {"michael": "Michael", "rachel": "Rachel"}
PACE_WINDOW_DAYS = 28   # "gemiddeld tempo per week over de laatste 4 weken"
TREND_WINDOW_DAYS = 56  # trend line over the last 8 weeks


def _today() -> date:
    # Indirection so tests can freeze "today" via monkeypatch.
    return date.today()


def _now_iso() -> str:
    # System-local, timezone-aware (see the dashboard note in project_context.md).
    return datetime.now().astimezone().isoformat(timespec="seconds")


def week_start(d: date) -> date:
    """Sunday on or before d (weeks run Sunday..Saturday)."""
    return d - timedelta(days=(d.weekday() + 1) % 7)


def _parse_date(value: Optional[str]) -> date:
    if not value:
        return _today()
    try:
        d = date.fromisoformat(value)
    except ValueError:
        raise HTTPException(422, "Ongeldige datum, gebruik JJJJ-MM-DD")
    if d > _today():
        raise HTTPException(422, "Datum ligt in de toekomst")
    return d


def _measurement_dict(row) -> dict:
    return {
        "id": row["id"],
        "measured_on": row["measured_on"],
        "week_start": row["week_start"],
        "weight_kg": row["weight_kg"],
    }


def _r1(x: Optional[float]) -> Optional[float]:
    return None if x is None else round(x, 1)


def _r2(x: Optional[float]) -> Optional[float]:
    return None if x is None else round(x, 2)


def _linear_fit(points: list[tuple[date, float]]):
    """Least-squares line through (date, kg). Returns (slope_per_day, intercept_at_first_date)."""
    t0 = points[0][0]
    xs = [(d - t0).days for d, _ in points]
    ys = [w for _, w in points]
    n = len(points)
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    if sxx == 0:
        return None
    slope = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sxx
    return slope, my - slope * mx


def compute_stats(measurements: list[dict], goal: Optional[float]) -> dict:
    """Derived numbers for one person. measurements must be sorted by date ascending."""
    stats = {
        "start_weight_kg": None, "start_date": None,
        "current_weight_kg": None, "current_date": None,
        "goal_weight_kg": goal,
        "to_go_kg": None,
        "total_change_kg": None,
        "pace_kg_per_week_4w": None,
        "trend_kg_per_week_8w": None,
        "trend_line": None,
        "measurement_count": len(measurements),
    }
    if not measurements:
        return stats
    first, last = measurements[0], measurements[-1]
    stats.update(
        start_weight_kg=first["weight_kg"], start_date=first["measured_on"],
        current_weight_kg=last["weight_kg"], current_date=last["measured_on"],
        total_change_kg=_r1(last["weight_kg"] - first["weight_kg"]),
    )
    if goal is not None:
        stats["to_go_kg"] = _r1(last["weight_kg"] - goal)

    points = [(date.fromisoformat(m["measured_on"]), m["weight_kg"]) for m in measurements]
    last_date = points[-1][0]

    window = [p for p in points if p[0] >= last_date - timedelta(days=PACE_WINDOW_DAYS)]
    if len(window) >= 2:
        days = (window[-1][0] - window[0][0]).days
        if days > 0:
            stats["pace_kg_per_week_4w"] = _r2((window[-1][1] - window[0][1]) / days * 7)

    trend_pts = [p for p in points if p[0] >= last_date - timedelta(days=TREND_WINDOW_DAYS)]
    if len(trend_pts) >= 2:
        fit = _linear_fit(trend_pts)
        if fit:
            slope, intercept = fit
            span = (trend_pts[-1][0] - trend_pts[0][0]).days
            stats["trend_kg_per_week_8w"] = _r2(slope * 7)
            stats["trend_line"] = {
                "from_date": trend_pts[0][0].isoformat(),
                "from_kg": _r2(intercept),
                "to_date": trend_pts[-1][0].isoformat(),
                "to_kg": _r2(intercept + slope * span),
            }
    return stats


def _person_overview(conn: Connection, person: str, today: date) -> dict:
    prof = dict(conn.execute("SELECT * FROM weight_profiles WHERE person = ?", (person,)).fetchone())
    rows = conn.execute(
        "SELECT * FROM weight_measurements WHERE person = ? ORDER BY measured_on ASC", (person,)
    ).fetchall()
    measurements = [_measurement_dict(r) for r in rows]
    stats = compute_stats(measurements, prof["goal_weight_kg"])

    if prof["height_cm"] and stats["current_weight_kg"]:
        stats["bmi"] = round(stats["current_weight_kg"] / (prof["height_cm"] / 100) ** 2, 1)
    else:
        stats["bmi"] = None

    ws = week_start(today).isoformat()
    this_week = next((m for m in measurements if m["week_start"] == ws), None)
    return {
        "person": person,
        "name": DISPLAY_NAMES[person],
        "profile": {
            "height_cm": prof["height_cm"],
            "birth_year": prof["birth_year"],
            "age": (today.year - prof["birth_year"]) if prof["birth_year"] else None,
            "sex": prof["sex"],
            "activity_level": prof["activity_level"],
            "goal_weight_kg": prof["goal_weight_kg"],
            "kcal_target": prof["kcal_target"],
            "kcal_target_note": prof["kcal_target_note"],
            "kcal_target_updated_at": prof["kcal_target_updated_at"],
        },
        "weighed_this_week": this_week is not None,
        "this_week_measurement": this_week,
        "stats": stats,
        "measurements": measurements,
    }


@router.get("/overview")
def overview(conn: Connection = Depends(get_db)):
    today = _today()
    ws = week_start(today)
    return {
        "generated_at": _now_iso(),
        "today": today.isoformat(),
        "current_week": {"start": ws.isoformat(), "end": (ws + timedelta(days=6)).isoformat()},
        "units": {"weight": "kg", "pace": "kg per week, negatief = afvallen"},
        "people": [_person_overview(conn, p, today) for p in ("michael", "rachel")],
    }


@router.put("/profiles/{person}")
def update_profile(person: User, body: WeightProfileIn, conn: Connection = Depends(get_db)):
    p = body.model_dump()
    conn.execute(
        """UPDATE weight_profiles SET height_cm=?, birth_year=?, sex=?, activity_level=?,
           goal_weight_kg=?, updated_at=? WHERE person=?""",
        (p["height_cm"], p["birth_year"], p["sex"].value if p["sex"] else None,
         p["activity_level"].value if p["activity_level"] else None,
         p["goal_weight_kg"], _now_iso(), person.value),
    )
    # kcal_target only changes (and gets a new timestamp) when it actually differs,
    # so saving the rest of the profile doesn't look like a fresh Claude update.
    current = conn.execute(
        "SELECT kcal_target FROM weight_profiles WHERE person=?", (person.value,)
    ).fetchone()["kcal_target"]
    if p["kcal_target"] != current:
        conn.execute(
            "UPDATE weight_profiles SET kcal_target=?, kcal_target_note=NULL, kcal_target_updated_at=? WHERE person=?",
            (p["kcal_target"], _now_iso(), person.value),
        )
    conn.commit()
    return _person_overview(conn, person.value, _today())


@router.put("/profiles/{person}/kcal-target")
def set_kcal_target(person: User, body: KcalTargetIn, conn: Connection = Depends(get_db)):
    conn.execute(
        "UPDATE weight_profiles SET kcal_target=?, kcal_target_note=?, kcal_target_updated_at=? WHERE person=?",
        (body.kcal_target, body.note, _now_iso(), person.value),
    )
    conn.commit()
    return _person_overview(conn, person.value, _today())["profile"]


def _existing_in_week(conn: Connection, person: str, ws: str, exclude_id: Optional[int] = None):
    row = conn.execute(
        "SELECT * FROM weight_measurements WHERE person=? AND week_start=? AND id IS NOT ?",
        (person, ws, exclude_id),
    ).fetchone()
    return row


def _refresh_points(conn: Connection) -> None:
    # A weigh-in earns automatic points (Punten page); unlock any milestone
    # it reaches right away. Local import: points.py imports week_start from here.
    from app.routers.points import refresh_milestones
    refresh_milestones(conn)
    conn.commit()


def _conflict(row):
    raise HTTPException(409, {
        "message": "Er is deze week al een meting",
        "existing": _measurement_dict(row),
    })


@router.post("/measurements/{person}", status_code=201)
def add_measurement(person: User, body: WeightMeasurementIn, conn: Connection = Depends(get_db)):
    d = _parse_date(body.measured_on)
    ws = week_start(d).isoformat()
    now = _now_iso()
    existing = _existing_in_week(conn, person.value, ws)
    if existing:
        if not body.overwrite:
            _conflict(existing)
        conn.execute(
            "UPDATE weight_measurements SET measured_on=?, weight_kg=?, updated_at=? WHERE id=?",
            (d.isoformat(), body.weight_kg, now, existing["id"]),
        )
        mid = existing["id"]
    else:
        cur = conn.execute(
            """INSERT INTO weight_measurements (person, measured_on, week_start, weight_kg, created_at, updated_at)
               VALUES (?,?,?,?,?,?)""",
            (person.value, d.isoformat(), ws, body.weight_kg, now, now),
        )
        mid = cur.lastrowid
    conn.commit()
    _refresh_points(conn)
    return _measurement_dict(conn.execute("SELECT * FROM weight_measurements WHERE id=?", (mid,)).fetchone())


@router.put("/measurements/{measurement_id}")
def update_measurement(measurement_id: int, body: WeightMeasurementIn, conn: Connection = Depends(get_db)):
    row = conn.execute("SELECT * FROM weight_measurements WHERE id=?", (measurement_id,)).fetchone()
    if not row:
        raise HTTPException(404, "Meting niet gevonden")
    d = _parse_date(body.measured_on) if body.measured_on else date.fromisoformat(row["measured_on"])
    ws = week_start(d).isoformat()
    other = _existing_in_week(conn, row["person"], ws, exclude_id=measurement_id)
    if other:
        if not body.overwrite:
            _conflict(other)
        conn.execute("DELETE FROM weight_measurements WHERE id=?", (other["id"],))
    conn.execute(
        "UPDATE weight_measurements SET measured_on=?, week_start=?, weight_kg=?, updated_at=? WHERE id=?",
        (d.isoformat(), ws, body.weight_kg, _now_iso(), measurement_id),
    )
    conn.commit()
    _refresh_points(conn)
    return _measurement_dict(conn.execute("SELECT * FROM weight_measurements WHERE id=?", (measurement_id,)).fetchone())


@router.delete("/measurements/{measurement_id}", status_code=204)
def delete_measurement(measurement_id: int, conn: Connection = Depends(get_db)):
    cur = conn.execute("DELETE FROM weight_measurements WHERE id=?", (measurement_id,))
    if cur.rowcount == 0:
        raise HTTPException(404, "Meting niet gevonden")
    conn.commit()
