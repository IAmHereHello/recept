"""Points system (Punten page): Michael and Rachel earn points together as a team.

Two kinds of points:
- Stored entries (point_entries): activities entered by hand or via the JSON
  import, and weekmenu points imported by the weekly Claude skill. Their
  points are copied in at entry time, so editing an activity later never
  changes what was already earned.
- Automatic points, never stored but recalculated on every read from the
  entries and the weight tracker, so adding or deleting anything (also
  retroactively) is always reflected correctly:
    * wegen: per person per week with a weigh-in
    * weekbonus: team, both have >= N sport entries in the same week
    * streakbonus: team, after every K weeks in a row in which both weighed
      and both had >= M sport entries
  The amounts and thresholds come from the point_rules version that was valid
  in that week, so changing the rules only affects the current week onward.

Weeks run Sunday..Saturday, like the rest of the app. Same trust model as the
rest of the app: no auth here, the whole site sits behind Cloudflare Access.
"""
import re
from datetime import date, datetime, timedelta
from sqlite3 import Connection, IntegrityError
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException

from app.database import get_db
from app.models import (
    MilestoneDoneIn, MilestoneIn, MilestoneSeenIn, PointActivityIn, PointEntryIn, PointRulesIn,
)
from app.routers.weight import week_start

router = APIRouter(prefix="/points", tags=["points"])

PEOPLE = ("michael", "rachel")
NAMES = {"michael": "Michael", "rachel": "Rachel", "team": "Team"}
RULE_FIELDS = ("weigh_points", "weekmenu_points_per_day", "weekbonus_points", "weekbonus_min_sport",
               "streak_weeks", "streak_points", "streak_min_sport")
MAX_WEEKMENU_DAYS = 7


def _today() -> date:
    # Indirection so tests can freeze "today" via monkeypatch.
    return date.today()


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _ws(d: date) -> str:
    return week_start(d).isoformat()


def _parse_day(value: Optional[str], allow_future=False) -> date:
    if not value:
        return _today()
    try:
        d = date.fromisoformat(str(value))
    except ValueError:
        raise HTTPException(422, "Ongeldige datum, gebruik JJJJ-MM-DD")
    if not allow_future and d > _today():
        raise HTTPException(422, "Datum ligt in de toekomst")
    return d


# ---------------------------------------------------------------- rules

def load_rules(conn: Connection) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT * FROM point_rules ORDER BY valid_from")]


def rule_for(rules: list[dict], ws: str) -> dict:
    """The rules version valid in the week starting ws."""
    current = rules[0]
    for r in rules:
        if r["valid_from"] <= ws:
            current = r
    return current


def _rules_out(r: dict) -> dict:
    return {k: r[k] for k in RULE_FIELDS}


# ---------------------------------------------------------------- calculation

def compute(conn: Connection, today: Optional[date] = None) -> dict:
    """Everything derived: entries, automatic awards, per-week status, streak."""
    today = today or _today()
    current_ws = _ws(today)
    rules = load_rules(conn)

    entries = [dict(r) for r in conn.execute(
        """SELECT e.*, COALESCE(a.name, e.activity_name) AS display_name
           FROM point_entries e LEFT JOIN point_activities a ON a.id = e.activity_id
           ORDER BY e.entry_date, e.id"""
    )]
    weighings = [dict(r) for r in conn.execute(
        "SELECT id, person, measured_on, week_start FROM weight_measurements ORDER BY measured_on, id"
    )]

    # Per week, per person: sorted sport-entry dates and weigh-in date.
    sport: dict[str, dict[str, list[str]]] = {}
    weighed: dict[str, dict[str, str]] = {}
    for e in entries:
        if e["kind"] == "activiteit" and e["is_sport"]:
            sport.setdefault(e["week_start"], {p: [] for p in PEOPLE})[e["person"]].append(e["entry_date"])
    for w in weighings:
        weighed.setdefault(w["week_start"], {})[w["person"]] = w["measured_on"]

    awards = []  # automatic points, same shape as timeline items
    for w in weighings:
        if w["week_start"] > current_ws:
            continue
        pts = rule_for(rules, w["week_start"])["weigh_points"]
        awards.append({
            "key": f"wegen-{w['person']}-{w['week_start']}", "soort": "wegen", "persoon": w["person"],
            "wat": "Gewogen", "punten": pts, "datum": w["measured_on"], "week_start": w["week_start"],
        })

    def kth_date(ws: str, person: str, k: int) -> Optional[str]:
        dates = sport.get(ws, {}).get(person, [])
        return dates[k - 1] if len(dates) >= k else None

    def weekbonus_status(ws: str) -> dict:
        r = rule_for(rules, ws)
        need = r["weekbonus_min_sport"]
        counts = {p: len(sport.get(ws, {}).get(p, [])) for p in PEOPLE}
        hit = [kth_date(ws, p, need) for p in PEOPLE]
        achieved = all(hit)
        return {"behaald": achieved, "nodig_per_persoon": need, "punten": r["weekbonus_points"],
                "sport_michael": counts["michael"], "sport_rachel": counts["rachel"],
                "datum": max(hit) if achieved else None}

    def streak_status(ws: str) -> dict:
        r = rule_for(rules, ws)
        need = r["streak_min_sport"]
        wd = weighed.get(ws, {})
        hits = [kth_date(ws, p, need) for p in PEOPLE] + [wd.get(p) for p in PEOPLE]
        ok = all(hits)
        return {"telt": ok, "datum": max(hits) if ok else None, "nodig_sport_per_persoon": need,
                "gewogen_michael": "michael" in wd, "gewogen_rachel": "rachel" in wd}

    data_weeks = sorted(set(sport) | set(weighed))
    weekbonus = {}
    for ws in data_weeks:
        if ws > current_ws:
            continue
        st = weekbonus_status(ws)
        weekbonus[ws] = st
        if st["behaald"]:
            awards.append({
                "key": f"weekbonus-{ws}", "soort": "weekbonus", "persoon": "team",
                "wat": f"Weekbonus: allebei minstens {st['nodig_per_persoon']}x gesport",
                "punten": st["punten"], "datum": st["datum"], "week_start": ws,
            })

    # Streak: walk every week from the first one with data up to this week.
    run = since_bonus = 0
    current_counts = False
    if data_weeks and data_weeks[0] <= current_ws:
        d = date.fromisoformat(data_weeks[0])
        end = date.fromisoformat(current_ws)
        while d <= end:
            ws = d.isoformat()
            st = streak_status(ws)
            if st["telt"]:
                run += 1
                since_bonus += 1
                r = rule_for(rules, ws)
                if since_bonus >= r["streak_weeks"]:
                    since_bonus = 0
                    awards.append({
                        "key": f"streakbonus-{ws}", "soort": "streakbonus", "persoon": "team",
                        "wat": f"Streakbonus: {run} weken op rij", "punten": r["streak_points"],
                        "datum": st["datum"], "week_start": ws,
                    })
                if ws == current_ws:
                    current_counts = True
            elif ws != current_ws:
                # A missed week resets; the running week only counts once it qualifies.
                run = since_bonus = 0
            d += timedelta(days=7)

    current_rule = rule_for(rules, current_ws)
    return {
        "today": today, "current_ws": current_ws, "rules": rules, "current_rule": current_rule,
        "entries": entries, "awards": awards,
        "weekbonus_status": weekbonus_status, "streak_status": streak_status,
        "streak": {"run": run, "since_bonus": since_bonus, "current_counts": current_counts},
    }


def _entry_item(e: dict) -> dict:
    if e["kind"] == "weekmenu":
        wat = f"Weekmenu: {e['days_on_plan']} dag(en) volgens plan"
        soort = "weekmenu"
    else:
        wat = e["display_name"] or e["activity_name"]
        soort = "activiteit"
    return {
        "id": e["id"], "key": f"invoer-{e['id']}", "soort": soort, "persoon": e["person"], "wat": wat,
        "activiteit": e["display_name"] if e["kind"] == "activiteit" else None,
        "punten": e["points"], "datum": e["entry_date"], "week_start": e["week_start"],
        "notitie": e["note"], "omschrijving": e["description"], "sport": bool(e["is_sport"]),
        "dagen_volgens_plan": e["days_on_plan"], "bron": e["source"], "verwijderbaar": True,
    }


def all_items(c: dict) -> list[dict]:
    items = [_entry_item(e) for e in c["entries"]]
    for a in c["awards"]:
        items.append({**a, "id": None, "activiteit": None, "notitie": None, "omschrijving": None,
                      "sport": False, "dagen_volgens_plan": None, "bron": "automatisch", "verwijderbaar": False})
    order = {"activiteit": 0, "weekmenu": 1, "wegen": 2, "weekbonus": 3, "streakbonus": 4}
    items.sort(key=lambda i: (i["datum"], order[i["soort"]], i["id"] or 0), reverse=True)
    return items


def team_total(conn: Connection) -> int:
    c = compute(conn)
    return sum(i["punten"] for i in all_items(c))


# ---------------------------------------------------------------- milestones

def refresh_milestones(conn: Connection) -> list[dict]:
    """Unlock every milestone the team total has reached. Unlocked stays unlocked.
    Returns the milestones newly unlocked by this call. Caller commits."""
    total = team_total(conn)
    new = [dict(r) for r in conn.execute(
        "SELECT * FROM point_milestones WHERE unlocked_at IS NULL AND points <= ? ORDER BY points", (total,)
    )]
    now = _now_iso()
    for m in new:
        conn.execute("UPDATE point_milestones SET unlocked_at = ?, seen_michael = 0, seen_rachel = 0 WHERE id = ?",
                     (now, m["id"]))
        m["unlocked_at"] = now
    return [_milestone_out(m) for m in new]


def _milestone_out(m: dict) -> dict:
    return {
        "id": m["id"], "punten": m["points"], "beloning": m["reward"],
        "ontgrendeld": m["unlocked_at"] is not None, "ontgrendeld_op": m["unlocked_at"],
        "gedaan": m["done_on"] is not None, "gedaan_op": m["done_on"],
        "gezien_michael": bool(m.get("seen_michael")), "gezien_rachel": bool(m.get("seen_rachel")),
    }


def _milestones(conn: Connection) -> list[dict]:
    return [_milestone_out(dict(r)) for r in conn.execute("SELECT * FROM point_milestones ORDER BY points")]


# ---------------------------------------------------------------- overview

def _activities(conn: Connection) -> list[dict]:
    rows = conn.execute(
        """SELECT a.*, (SELECT COUNT(*) FROM point_entries e WHERE e.activity_id = a.id) AS n
           FROM point_activities a ORDER BY a.sort_order, a.id"""
    )
    return [{"id": r["id"], "naam": r["name"], "punten": r["points"], "sport": bool(r["is_sport"]),
             "omschrijving_verplicht": bool(r["requires_description"]), "actief": bool(r["active"]),
             "aantal_invoeren": r["n"]} for r in rows]


def _sum(items, **filters) -> int:
    return sum(i["punten"] for i in items if all(i[k] == v for k, v in filters.items()))


def _week_block(items: list[dict], ws: str) -> dict:
    wk = [i for i in items if i["week_start"] == ws]
    return {p: _sum(wk, persoon=p) for p in (*PEOPLE, "team")} | {"samen": _sum(wk)}


def _week_status(c: dict, ws: str) -> dict:
    wb = c["weekbonus_status"](ws)
    st = c["streak_status"](ws)
    return {
        "start": ws, "eind": (date.fromisoformat(ws) + timedelta(days=6)).isoformat(),
        "weekbonus_behaald": wb["behaald"] if ws <= c["current_ws"] else False,
        "sport_invoeren": {"michael": wb["sport_michael"], "rachel": wb["sport_rachel"]},
        "weekbonus_nodig_per_persoon": wb["nodig_per_persoon"],
        "gewogen": {"michael": st["gewogen_michael"], "rachel": st["gewogen_rachel"]},
        "telt_voor_streak": st["telt"],
    }


def build_overview(conn: Connection, week: Optional[str] = None, timeline: str = "week") -> dict:
    newly = refresh_milestones(conn)
    conn.commit()
    c = compute(conn)
    items = all_items(c)
    ws = _ws(_parse_day(week, allow_future=True)) if week else c["current_ws"]
    prev = (date.fromisoformat(ws) - timedelta(days=7)).isoformat()
    total = _sum(items)
    this_week, last_week = _week_block(items, ws), _week_block(items, prev)

    per_person = {}
    for p in (*PEOPLE, "team"):
        per_person[p] = {"naam": NAMES[p], "totaal": _sum(items, persoon=p),
                         "week": this_week[p], "vorige_week": last_week[p]}

    kinds: dict[str, dict] = {}
    for i in items:
        label = i["activiteit"] if i["soort"] == "activiteit" else i["soort"]
        k = kinds.setdefault(label, {"soort": label, "michael": 0, "rachel": 0, "team": 0, "totaal": 0})
        k[i["persoon"]] += i["punten"]
        k["totaal"] += i["punten"]

    milestones = _milestones(conn)
    nxt = next((m for m in milestones if not m["ontgrendeld"]), None)
    prev_points = max([m["punten"] for m in milestones if m["ontgrendeld"] and (not nxt or m["punten"] < nxt["punten"])],
                      default=0)
    next_out = None
    if nxt:
        span = max(nxt["punten"] - prev_points, 1)
        next_out = {**nxt, "nog_nodig": max(nxt["punten"] - total, 0), "vanaf": prev_points,
                    "voortgang_procent": max(0, min(100, round((total - prev_points) / span * 100)))}

    r = c["current_rule"]
    st = c["streak"]
    if timeline == "alles":
        tl = items
    else:
        tl = [i for i in items if i["week_start"] in (ws, prev)]

    return {
        "gegenereerd_op": _now_iso(),
        "uitleg": ("Weken lopen van zondag t/m zaterdag. Teamtotaal = alle punten van Michael en Rachel plus "
                   "teambonussen. 'team' = weekbonus en streakbonus. Wegen, weekbonus en streakbonus worden "
                   "automatisch berekend; bedragen en regels komen uit de regels die in die week golden."),
        "vandaag": c["today"].isoformat(),
        "teamtotaal": total,
        "week": _week_status(c, ws) | {"punten": this_week},
        "vorige_week": _week_status(c, prev) | {"punten": last_week},
        "personen": per_person,
        "per_soort": sorted(kinds.values(), key=lambda k: -k["totaal"]),
        "streak": {
            "huidig_weken": st["run"],
            "huidige_week_telt_al_mee": st["current_counts"],
            "bonus_elke_weken": r["streak_weeks"],
            "weken_tot_volgende_bonus": r["streak_weeks"] - st["since_bonus"],
            "bonus_punten": r["streak_points"],
        },
        "volgende_mijlpaal": next_out,
        "mijlpalen": milestones,
        "ontgrendelde_beloningen": [m for m in milestones if m["ontgrendeld"]],
        "nieuw_ontgrendeld": newly,
        "instellingen": {"activiteiten": _activities(conn), "regels": _rules_out(r),
                         "regels_geldig_vanaf": r["valid_from"] if r["valid_from"] != "0001-01-01" else None},
        "tijdlijn": tl,
    }


@router.get("/overview")
def overview(week: Optional[str] = None, tijdlijn: str = "week", conn: Connection = Depends(get_db)):
    return build_overview(conn, week, "alles" if tijdlijn == "alles" else "week")


# ---------------------------------------------------------------- entries

def _activity(conn: Connection, activity_id: int):
    row = conn.execute("SELECT * FROM point_activities WHERE id = ?", (activity_id,)).fetchone()
    if not row:
        raise HTTPException(404, "Activiteit niet gevonden")
    return row


def insert_activity_entry(conn: Connection, person: str, act, d: date, note: Optional[str],
                          description: Optional[str], source: str) -> int:
    return conn.execute(
        """INSERT INTO point_entries (person, kind, activity_id, activity_name, is_sport, points, entry_date,
           week_start, note, description, source) VALUES (?, 'activiteit', ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (person, act["id"], act["name"], act["is_sport"], act["points"], d.isoformat(), _ws(d),
         note, description, source),
    ).lastrowid


def _clean(text: Optional[str]) -> Optional[str]:
    text = (text or "").strip()
    return text or None


@router.post("/entries", status_code=201)
def add_entry(body: PointEntryIn, conn: Connection = Depends(get_db)):
    act = _activity(conn, body.activity_id)
    if not act["active"]:
        raise HTTPException(422, f"'{act['name']}' staat uit")
    description = _clean(body.description)
    if act["requires_description"] and not description:
        raise HTTPException(422, f"Vul een korte omschrijving in voor '{act['name']}'")
    d = _parse_day(body.date)
    eid = insert_activity_entry(conn, body.person.value, act, d, _clean(body.note), description, "handmatig")
    newly = refresh_milestones(conn)
    conn.commit()
    c = compute(conn)
    entry = next(e for e in c["entries"] if e["id"] == eid)
    return {"invoer": _entry_item(entry), "nieuw_ontgrendeld": newly}


@router.delete("/entries/{entry_id}", status_code=204)
def delete_entry(entry_id: int, conn: Connection = Depends(get_db)):
    cur = conn.execute("DELETE FROM point_entries WHERE id = ?", (entry_id,))
    if cur.rowcount == 0:
        raise HTTPException(404, "Invoer niet gevonden")
    conn.commit()


# ---------------------------------------------------------------- settings

@router.post("/activities", status_code=201)
def add_activity(body: PointActivityIn, conn: Connection = Depends(get_db)):
    order = conn.execute("SELECT COALESCE(MAX(sort_order), 0) + 1 FROM point_activities").fetchone()[0]
    try:
        aid = conn.execute(
            """INSERT INTO point_activities (name, points, is_sport, requires_description, active, sort_order)
               VALUES (?,?,?,?,?,?)""",
            (body.name.strip(), body.points, int(body.is_sport), int(body.requires_description),
             int(body.active), order),
        ).lastrowid
    except IntegrityError:
        raise HTTPException(409, f"Er bestaat al een activiteit '{body.name.strip()}'")
    conn.commit()
    return next(a for a in _activities(conn) if a["id"] == aid)


@router.put("/activities/{activity_id}")
def update_activity(activity_id: int, body: PointActivityIn, conn: Connection = Depends(get_db)):
    _activity(conn, activity_id)
    try:
        conn.execute(
            "UPDATE point_activities SET name=?, points=?, is_sport=?, requires_description=?, active=? WHERE id=?",
            (body.name.strip(), body.points, int(body.is_sport), int(body.requires_description),
             int(body.active), activity_id),
        )
    except IntegrityError:
        raise HTTPException(409, f"Er bestaat al een activiteit '{body.name.strip()}'")
    conn.commit()
    return next(a for a in _activities(conn) if a["id"] == activity_id)


@router.delete("/activities/{activity_id}", status_code=204)
def delete_activity(activity_id: int, conn: Connection = Depends(get_db)):
    _activity(conn, activity_id)
    n = conn.execute("SELECT COUNT(*) FROM point_entries WHERE activity_id = ?", (activity_id,)).fetchone()[0]
    if n:
        raise HTTPException(409, f"Er hangen {n} invoer(en) aan deze activiteit; zet hem uit in plaats van verwijderen")
    conn.execute("DELETE FROM point_activities WHERE id = ?", (activity_id,))
    conn.commit()


@router.put("/rules")
def update_rules(body: PointRulesIn, conn: Connection = Depends(get_db)):
    """Store the rules as a new version valid from this week's Sunday on.
    Saving again in the same week replaces that week's version."""
    ws = _ws(_today())
    vals = [getattr(body, f) for f in RULE_FIELDS]
    conn.execute(
        f"""INSERT INTO point_rules (valid_from, {", ".join(RULE_FIELDS)}, updated_at)
            VALUES (?, {", ".join("?" for _ in RULE_FIELDS)}, ?)
            ON CONFLICT(valid_from) DO UPDATE SET {", ".join(f"{f}=excluded.{f}" for f in RULE_FIELDS)},
            updated_at=excluded.updated_at""",
        (ws, *vals, _now_iso()),
    )
    refresh_milestones(conn)
    conn.commit()
    return {"regels": _rules_out(rule_for(load_rules(conn), ws)), "geldig_vanaf": ws}


@router.post("/milestones", status_code=201)
def add_milestone(body: MilestoneIn, conn: Connection = Depends(get_db)):
    try:
        mid = conn.execute("INSERT INTO point_milestones (points, reward) VALUES (?, ?)",
                           (body.points, _clean(body.reward))).lastrowid
    except IntegrityError:
        raise HTTPException(409, f"Er is al een mijlpaal bij {body.points} punten")
    newly = refresh_milestones(conn)
    conn.commit()
    return {"mijlpaal": next(m for m in _milestones(conn) if m["id"] == mid), "nieuw_ontgrendeld": newly}


def _milestone_row(conn: Connection, mid: int):
    row = conn.execute("SELECT * FROM point_milestones WHERE id = ?", (mid,)).fetchone()
    if not row:
        raise HTTPException(404, "Mijlpaal niet gevonden")
    return row


@router.put("/milestones/{mid}")
def update_milestone(mid: int, body: MilestoneIn, conn: Connection = Depends(get_db)):
    row = _milestone_row(conn, mid)
    if row["unlocked_at"] and body.points != row["points"]:
        raise HTTPException(422, "Deze mijlpaal is al ontgrendeld; alleen de beloning kan nog veranderen")
    try:
        conn.execute("UPDATE point_milestones SET points = ?, reward = ? WHERE id = ?",
                     (body.points, _clean(body.reward), mid))
    except IntegrityError:
        raise HTTPException(409, f"Er is al een mijlpaal bij {body.points} punten")
    newly = refresh_milestones(conn)
    conn.commit()
    return {"mijlpaal": next(m for m in _milestones(conn) if m["id"] == mid), "nieuw_ontgrendeld": newly}


@router.delete("/milestones/{mid}", status_code=204)
def delete_milestone(mid: int, conn: Connection = Depends(get_db)):
    _milestone_row(conn, mid)
    conn.execute("DELETE FROM point_milestones WHERE id = ?", (mid,))
    conn.commit()


@router.post("/milestones/{mid}/done")
def mark_milestone_done(mid: int, body: MilestoneDoneIn, conn: Connection = Depends(get_db)):
    row = _milestone_row(conn, mid)
    if not row["unlocked_at"]:
        raise HTTPException(422, "Deze mijlpaal is nog niet ontgrendeld")
    done_on = _parse_day(body.date).isoformat() if body.done else None
    conn.execute("UPDATE point_milestones SET done_on = ? WHERE id = ?", (done_on, mid))
    conn.commit()
    return next(m for m in _milestones(conn) if m["id"] == mid)


@router.post("/milestones/{mid}/seen")
def mark_milestone_seen(mid: int, body: MilestoneSeenIn, conn: Connection = Depends(get_db)):
    _milestone_row(conn, mid)
    people = [body.person.value] if body.person else list(PEOPLE)
    for p in people:
        conn.execute(f"UPDATE point_milestones SET seen_{p} = 1 WHERE id = ?", (mid,))
    conn.commit()
    return next(m for m in _milestones(conn) if m["id"] == mid)


# ---------------------------------------------------------------- JSON import

ITEM_KEYS_WEEKMENU = {"soort", "persoon", "week_start", "dagen_volgens_plan"}
ITEM_KEYS_ACTIVITY = {"soort", "persoon", "datum", "notitie", "omschrijving"}


def _base_name(name: str) -> str:
    return " ".join(re.sub(r"\(.*?\)", " ", name).lower().split())


def _match_activity(acts: list, soort: str):
    key = " ".join(soort.lower().split())
    exact = [a for a in acts if " ".join(a["name"].lower().split()) == key]
    if exact:
        return exact
    return [a for a in acts if _base_name(a["name"]) == _base_name(soort)]


def import_points(conn: Connection, payload: Any, res: dict) -> None:
    """All-or-nothing import of weekmenu points and activities (see module doc).
    Validates everything first; writes nothing when there is any error."""
    errors, warnings = res["fouten"], res["waarschuwingen"]
    items = payload.get("punten") if isinstance(payload, dict) else payload
    if not isinstance(items, list) or not items:
        errors.append("Verwacht een object met een lijst 'punten'")
        return
    acts = [dict(r) for r in conn.execute("SELECT * FROM point_activities")]
    rules = load_rules(conn)
    today = _today()

    weekmenus, activities, seen_weeks = [], [], {}
    for i, it in enumerate(items):
        label = f"Punt {i + 1}"
        if not isinstance(it, dict):
            errors.append(f"{label}: moet een object zijn")
            continue
        person = str(it.get("persoon") or "").strip().lower()
        if person not in PEOPLE:
            errors.append(f"{label}: 'persoon' moet michael of rachel zijn")
        soort = it.get("soort")
        if not isinstance(soort, str) or not soort.strip():
            errors.append(f"{label}: 'soort' ontbreekt (weekmenu of de naam van een activiteit)")
            continue
        if soort.strip().lower() == "weekmenu":
            unknown = sorted(set(it) - ITEM_KEYS_WEEKMENU)
            if unknown:
                warnings.append(f"{label}: onbekende velden genegeerd: {', '.join(unknown)}")
            try:
                raw_ws = date.fromisoformat(str(it.get("week_start")))
            except ValueError:
                errors.append(f"{label}: 'week_start' ontbreekt of is ongeldig (JJJJ-MM-DD)")
                continue
            ws = _ws(raw_ws)
            if ws != raw_ws.isoformat():
                warnings.append(f"{label}: week_start {raw_ws.isoformat()} is geen zondag; week van zondag {ws} gebruikt")
            days = it.get("dagen_volgens_plan")
            if isinstance(days, bool) or not isinstance(days, (int, float)) or days != int(days) \
                    or not 0 <= days <= MAX_WEEKMENU_DAYS:
                errors.append(f"{label}: 'dagen_volgens_plan' moet een heel getal van 0 t/m {MAX_WEEKMENU_DAYS} zijn")
                continue
            if person in PEOPLE:
                if (person, ws) in seen_weeks:
                    errors.append(f"{label}: weekmenu voor {person} in week {ws} staat al in deze invoer "
                                  f"(ook bij {seen_weeks[(person, ws)]})")
                    continue
                seen_weeks[(person, ws)] = label
                weekmenus.append((person, ws, int(days)))
        else:
            unknown = sorted(set(it) - ITEM_KEYS_ACTIVITY)
            if unknown:
                warnings.append(f"{label}: onbekende velden genegeerd: {', '.join(unknown)}")
            matches = _match_activity(acts, soort)
            if not matches:
                names = ", ".join(a["name"] for a in acts if a["active"])
                errors.append(f"{label}: onbekende soort '{soort}'. Kies weekmenu of een activiteit: {names}")
                continue
            if len(matches) > 1:
                errors.append(f"{label}: '{soort}' past bij meerdere activiteiten "
                              f"({', '.join(a['name'] for a in matches)}); gebruik de volledige naam")
                continue
            act = matches[0]
            if not act["active"]:
                errors.append(f"{label}: activiteit '{act['name']}' staat uit")
                continue
            try:
                d = date.fromisoformat(str(it.get("datum")))
            except ValueError:
                errors.append(f"{label}: 'datum' ontbreekt of is ongeldig (JJJJ-MM-DD)")
                continue
            if d > today:
                errors.append(f"{label}: datum {d.isoformat()} ligt in de toekomst")
                continue
            note = it.get("notitie")
            description = it.get("omschrijving")
            if note is not None and not isinstance(note, str):
                errors.append(f"{label}: 'notitie' moet tekst zijn")
                continue
            if description is not None and not isinstance(description, str):
                errors.append(f"{label}: 'omschrijving' moet tekst zijn")
                continue
            note, description = _clean(note), _clean(description)
            if act["requires_description"] and not description:
                errors.append(f"{label}: '{act['name']}' vraagt een korte 'omschrijving'")
                continue
            if (note and len(note) > 500) or (description and len(description) > 200):
                errors.append(f"{label}: notitie (max 500) of omschrijving (max 200 tekens) is te lang")
                continue
            if person in PEOPLE:
                activities.append((person, act, d, note, description))
    if errors:
        return

    for person, ws, days in weekmenus:
        per_day = rule_for(rules, ws)["weekmenu_points_per_day"]
        pts = days * per_day
        old = conn.execute(
            "SELECT * FROM point_entries WHERE kind = 'weekmenu' AND person = ? AND week_start = ?", (person, ws)
        ).fetchone()
        text = f"Weekmenu {NAMES[person]}, week van {ws}: {days} dag(en) = {pts} punten"
        if old:
            conn.execute(
                """UPDATE point_entries SET days_on_plan = ?, points = ?, source = 'import',
                   created_at = datetime('now') WHERE id = ?""", (days, pts, old["id"]))
            eid = old["id"]
            res["bijgewerkt"].append(f"{text} (verving {old['days_on_plan']} dag(en) = {old['points']} punten)")
        else:
            eid = conn.execute(
                """INSERT INTO point_entries (person, kind, points, entry_date, week_start, days_on_plan, source)
                   VALUES (?, 'weekmenu', ?, ?, ?, ?, 'import')""", (person, pts, ws, ws, days)).lastrowid
            res["aangemaakt"].append(text)
        res["items"].append({"id": eid, "soort": "weekmenu", "persoon": person, "week_start": ws,
                             "dagen_volgens_plan": days, "punten": pts})

    # Idempotent for retries: an identical entry (person, activity, date, note,
    # omschrijving) already in the database is not added again. Identical
    # items within one import do all count (e.g. two walks on one day).
    groups: dict[tuple, list] = {}
    for person, act, d, note, description in activities:
        groups.setdefault((person, act["id"], d.isoformat(), note, description), []).append((person, act, d, note, description))
    for (person, aid, iso, note, description), group in groups.items():
        existing = conn.execute(
            """SELECT COUNT(*) FROM point_entries WHERE kind = 'activiteit' AND person = ? AND activity_id = ?
               AND entry_date = ? AND note IS ? AND description IS ?""",
            (person, aid, iso, note, description)).fetchone()[0]
        act = group[0][1]
        text = f"{act['name']} voor {NAMES[person]} op {iso}" + (f" ({description})" if description else "")
        for k, (_, _, d, _, _) in enumerate(group):
            if k < existing:
                res["bestaand"].append(f"{text}: stond er al, niet dubbel geteld")
                continue
            eid = insert_activity_entry(conn, person, act, d, note, description, "import")
            res["aangemaakt"].append(f"{text}: {act['points']} punten")
            res["items"].append({"id": eid, "soort": act["name"], "persoon": person, "datum": iso,
                                 "punten": act["points"]})

    res["mijlpalen_ontgrendeld"] = refresh_milestones(conn)
