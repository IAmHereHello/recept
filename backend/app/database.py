import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Optional

DB_PATH = Path(__file__).parent.parent / "receptapp.db"


def backup_db(conn: sqlite3.Connection, reason: str) -> Optional[Path]:
    """Copy the whole database to backups/ before a migration touches it.

    Uses SQLite's online backup API (safe while the file is open), writes next
    to the DB as backups/receptapp-<timestamp>-<reason>.db, and returns the
    path. Does nothing for a brand-new empty database (nothing to lose).
    Backups are never deleted automatically.
    """
    has_tables = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' LIMIT 1"
    ).fetchone()
    if not has_tables:
        return None
    backup_dir = Path(DB_PATH).parent / "backups"
    backup_dir.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    dest_path = backup_dir / f"receptapp-{stamp}-{reason}.db"
    dest = sqlite3.connect(dest_path)
    try:
        conn.backup(dest)
    finally:
        dest.close()
    return dest_path


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone() is not None


def get_db():
    # check_same_thread=False: FastAPI resolves sync dependencies and runs sync
    # endpoint functions via anyio's threadpool, which does not guarantee the same
    # worker thread across those calls. Without this, sqlite3 intermittently raises
    # "SQLite objects created in a thread can only be used in that same thread"
    # (~50% of requests), since this connection is only ever used within one request.
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
    finally:
        conn.close()


DEFAULT_NIET_ETEN = [
    ("Geen schaal- en schelpdieren", "beiden"),
    ("Geen bloemkool", "beiden"),
    ("Geen spruitjes", "beiden"),
    ("Maandag meeneembaar voor beiden", "beiden"),
    ("Woensdag meeneembaar voor Michael", "michael"),
]

OLD_PLAN_DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


def _migrate_weekmenu(conn):
    """Weekmenu support (kcal/eiwit/bron/tags on recipes, a 4-slot planner with
    per-person portions, and the Voorkeuren lists). Purely additive: the old
    meal_plan / meal_plan_sides tables are left untouched as a fallback; their
    rows are copied once into plan_slots as the 'diner' slot of the same date."""
    cols = [row[1] for row in conn.execute("PRAGMA table_info(recipes)").fetchall()]
    if "kcal_per_portion" not in cols:
        conn.execute("ALTER TABLE recipes ADD COLUMN kcal_per_portion REAL")
    if "protein_per_portion" not in cols:
        conn.execute("ALTER TABLE recipes ADD COLUMN protein_per_portion REAL")
    if "source_url" not in cols:
        conn.execute("ALTER TABLE recipes ADD COLUMN source_url TEXT")

    conn.execute("""
        CREATE TABLE IF NOT EXISTS recipe_tags (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            recipe_id INTEGER NOT NULL REFERENCES recipes(id) ON DELETE CASCADE,
            tag TEXT NOT NULL,
            UNIQUE(recipe_id, tag)
        )""")

    if not _table_exists(conn, "plan_slots"):
        conn.execute("""
            CREATE TABLE plan_slots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                date TEXT NOT NULL,
                slot TEXT NOT NULL CHECK(slot IN ('ontbijt','lunch','diner','snack')),
                recipe_id INTEGER REFERENCES recipes(id) ON DELETE SET NULL,
                portions_michael REAL NOT NULL DEFAULT 1,
                portions_rachel REAL NOT NULL DEFAULT 1,
                locked INTEGER NOT NULL DEFAULT 0,
                freezer_item_id INTEGER REFERENCES freezer_items(id) ON DELETE SET NULL,
                UNIQUE(date, slot)
            )""")
        conn.execute("""
            CREATE TABLE plan_slot_sides (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                date TEXT NOT NULL,
                slot TEXT NOT NULL CHECK(slot IN ('ontbijt','lunch','diner','snack')),
                recipe_id INTEGER NOT NULL REFERENCES recipes(id) ON DELETE CASCADE,
                UNIQUE(date, slot, recipe_id)
            )""")

        def _date_of(week_start, day):
            return (date.fromisoformat(week_start) + timedelta(days=OLD_PLAN_DAYS.index(day))).isoformat()

        for row in conn.execute(
            "SELECT week_start, day, recipe_id, locked, freezer_item_id FROM meal_plan"
        ).fetchall():
            conn.execute(
                """INSERT OR IGNORE INTO plan_slots (date, slot, recipe_id, locked, freezer_item_id)
                   VALUES (?, 'diner', ?, ?, ?)""",
                (_date_of(row[0], row[1]), row[2], row[3], row[4]),
            )
        for row in conn.execute("SELECT week_start, day, recipe_id FROM meal_plan_sides").fetchall():
            conn.execute(
                "INSERT OR IGNORE INTO plan_slot_sides (date, slot, recipe_id) VALUES (?, 'diner', ?)",
                (_date_of(row[0], row[1]), row[2]),
            )

    if not _table_exists(conn, "preferences"):
        conn.execute("""
            CREATE TABLE preferences (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                kind TEXT NOT NULL CHECK(kind IN ('niet_eten','geleerd')),
                text TEXT NOT NULL,
                who TEXT CHECK(who IN ('michael','rachel','beiden')),
                noted_on TEXT NOT NULL DEFAULT (date('now')),
                created_at TEXT NOT NULL DEFAULT (datetime('now'))
            )""")
        for text, who in DEFAULT_NIET_ETEN:
            conn.execute(
                "INSERT INTO preferences (kind, text, who) VALUES ('niet_eten', ?, ?)", (text, who)
            )


# (name, points, is_sport, requires_description)
DEFAULT_POINT_ACTIVITIES = [
    ("Sportschool", 10, 1, 0),
    ("Judo", 10, 1, 0),
    ("Overig sporten", 10, 1, 0),
    ("Fietsen (min. 30 min)", 5, 1, 0),
    ("Wandelen (min. 30 min)", 5, 1, 0),
    ("Bruiloft-taak afgerond", 5, 0, 1),
]
DEFAULT_MILESTONES = [250, 500, 1000, 2000]


def _migrate_points(conn):
    """Points system tables.

    point_activities: the editable list (Sportschool, Judo, ...). An activity
    that has entries is switched off instead of deleted.
    point_entries: one row per manual/imported entry. points, is_sport and
    activity_name are copied in at entry time, so later edits of an activity
    never change points already earned. kind 'weekmenu' rows hold the days
    on plan; at most one per person per week (partial unique index).
    point_rules: versioned bonus/automatic rules. A version applies from its
    valid_from week (a Sunday) onward; older weeks keep the rules they had.
    Automatic points (weighing, week bonus, streak bonus) are not stored but
    recalculated from entries + weight_measurements on every read.
    point_milestones: milestone + reward; unlocked_at stays set once reached.
    """
    if _table_exists(conn, "point_entries"):
        return
    conn.execute("""
        CREATE TABLE point_activities (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE COLLATE NOCASE,
            points INTEGER NOT NULL CHECK(points >= 0),
            is_sport INTEGER NOT NULL DEFAULT 0,
            requires_description INTEGER NOT NULL DEFAULT 0,
            active INTEGER NOT NULL DEFAULT 1,
            sort_order INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL DEFAULT (datetime('now'))
        )""")
    conn.execute("""
        CREATE TABLE point_entries (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            person TEXT NOT NULL CHECK(person IN ('michael','rachel')),
            kind TEXT NOT NULL CHECK(kind IN ('activiteit','weekmenu')),
            activity_id INTEGER REFERENCES point_activities(id),
            activity_name TEXT,
            is_sport INTEGER NOT NULL DEFAULT 0,
            points INTEGER NOT NULL,
            entry_date TEXT NOT NULL,
            week_start TEXT NOT NULL,
            days_on_plan INTEGER,
            note TEXT,
            description TEXT,
            source TEXT NOT NULL DEFAULT 'handmatig' CHECK(source IN ('handmatig','import')),
            created_at TEXT NOT NULL DEFAULT (datetime('now'))
        )""")
    conn.execute(
        "CREATE UNIQUE INDEX point_entries_weekmenu ON point_entries(person, week_start) WHERE kind = 'weekmenu'"
    )
    conn.execute("CREATE INDEX point_entries_week ON point_entries(week_start)")
    conn.execute("""
        CREATE TABLE point_rules (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            valid_from TEXT NOT NULL UNIQUE,
            weigh_points INTEGER NOT NULL,
            weekmenu_points_per_day INTEGER NOT NULL,
            weekbonus_points INTEGER NOT NULL,
            weekbonus_min_sport INTEGER NOT NULL,
            streak_weeks INTEGER NOT NULL,
            streak_points INTEGER NOT NULL,
            streak_min_sport INTEGER NOT NULL,
            updated_at TEXT NOT NULL DEFAULT (datetime('now'))
        )""")
    # The first version covers all of history.
    conn.execute(
        """INSERT INTO point_rules (valid_from, weigh_points, weekmenu_points_per_day, weekbonus_points,
           weekbonus_min_sport, streak_weeks, streak_points, streak_min_sport)
           VALUES ('0001-01-01', 5, 2, 15, 2, 4, 25, 1)"""
    )
    conn.execute("""
        CREATE TABLE point_milestones (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            points INTEGER NOT NULL UNIQUE CHECK(points > 0),
            reward TEXT,
            unlocked_at TEXT,
            seen_michael INTEGER NOT NULL DEFAULT 0,
            seen_rachel INTEGER NOT NULL DEFAULT 0,
            done_on TEXT,
            created_at TEXT NOT NULL DEFAULT (datetime('now'))
        )""")
    for i, (name, pts, sport, desc) in enumerate(DEFAULT_POINT_ACTIVITIES):
        conn.execute(
            "INSERT INTO point_activities (name, points, is_sport, requires_description, sort_order) VALUES (?,?,?,?,?)",
            (name, pts, sport, desc, i),
        )
    for pts in DEFAULT_MILESTONES:
        conn.execute("INSERT INTO point_milestones (points) VALUES (?)", (pts,))


def _migrate_shopping(conn):
    """Shopping list (Boodschappen page) tables. Purely additive.

    shop_departments: editable list in walking-route order.
    ingredient_catalog: one row per unique ingredient name (normalized: lower
    case, spaces collapsed) with department, "usually at home" and an
    optional AH product (id, name, package size + unit, last price).
    ingredient_aliases: extra names that point to a catalog item, so
    "scharrel kipfilet" and "kipfilet" end up on one line.
    shopping_lists: one stored list per period (start..end), shared by both
    phones. shopping_lines: its lines; kind 'recept' lines come from the
    planner (catalog item + unit + summed quantity), kind 'handmatig' lines
    are typed in. checked = ticked off; needed = a "usually at home" line
    that was put on the list after all.
    """
    from app.shopping import DEFAULT_DEPARTMENTS, sync_catalog

    if _table_exists(conn, "ingredient_catalog"):
        return
    conn.execute("""
        CREATE TABLE shop_departments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE COLLATE NOCASE,
            sort_order INTEGER NOT NULL DEFAULT 0
        )""")
    conn.execute("""
        CREATE TABLE ingredient_catalog (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            norm_name TEXT NOT NULL UNIQUE,
            department_id INTEGER REFERENCES shop_departments(id) ON DELETE SET NULL,
            department_guessed INTEGER NOT NULL DEFAULT 0,
            usually_home INTEGER NOT NULL DEFAULT 0,
            ah_id INTEGER,
            ah_name TEXT,
            ah_amount REAL,
            ah_unit TEXT,
            ah_price REAL,
            ah_price_updated_at TEXT,
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            updated_at TEXT NOT NULL DEFAULT (datetime('now'))
        )""")
    conn.execute("""
        CREATE TABLE ingredient_aliases (
            norm_name TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            catalog_id INTEGER NOT NULL REFERENCES ingredient_catalog(id) ON DELETE CASCADE
        )""")
    conn.execute("""
        CREATE TABLE shopping_lists (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            start_date TEXT NOT NULL,
            end_date TEXT NOT NULL,
            generated_at TEXT NOT NULL DEFAULT (datetime('now')),
            UNIQUE(start_date, end_date)
        )""")
    conn.execute("""
        CREATE TABLE shopping_lines (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            list_id INTEGER NOT NULL REFERENCES shopping_lists(id) ON DELETE CASCADE,
            kind TEXT NOT NULL CHECK(kind IN ('recept','handmatig')),
            catalog_id INTEGER REFERENCES ingredient_catalog(id) ON DELETE SET NULL,
            unit TEXT,
            quantity REAL,
            recipes_json TEXT NOT NULL DEFAULT '[]',
            text TEXT,
            department_id INTEGER REFERENCES shop_departments(id) ON DELETE SET NULL,
            checked INTEGER NOT NULL DEFAULT 0,
            needed INTEGER NOT NULL DEFAULT 0,
            updated_at TEXT NOT NULL DEFAULT (datetime('now'))
        )""")
    conn.execute("CREATE INDEX shopping_lines_list ON shopping_lines(list_id)")
    for i, name in enumerate(DEFAULT_DEPARTMENTS):
        conn.execute("INSERT INTO shop_departments (name, sort_order) VALUES (?, ?)", (name, i))
    # First guess for every ingredient already in a recipe.
    conn.row_factory = sqlite3.Row
    sync_catalog(conn)


DEFAULT_FIT_PREFERENCES = [
    ("fijn", "Michael: vindt dumbbells fijn", "michael"),
    ("liever_niet", "Michael: liever de Smith machine dan walking lunges (balanceren lastig)", "michael"),
]


def _migrate_fitness(conn):
    """Fitness tracker (workout schemas, live log, exercise preferences). Only
    new tables; points are written through the existing point_entries table.

    fit_schemas: one per import; at most one active per person (partial
    unique index). An older schema is switched off, never deleted, so its
    log stays readable.
    fit_workouts: A, B, C... of a schema, in rotation order (sort_order).
    fit_items: the parts of a workout in order: kind 'kracht' (sets, reps
    range, start weight, rest) or 'cardio' (minutes, role, distance).
    start_changed_at is set only by an "update" import that changes weight or
    reps, so the next workout starts from the new numbers instead of last time.
    fit_alternatives: 0-2 swaps per strength exercise, own start weight.
    fit_sessions: one logged workout. status 'bezig' (open, at most one per
    person), 'gedaan' or 'niet_afgemaakt'. point_entry_id points to the
    Sportschool entry this workout created (SET NULL if removed by hand).
    fit_session_items / fit_sets: what was actually done. Names, targets and
    rest time are copied in, so later schema changes never rewrite history.
    fit_preferences: "fijn" / "liever_niet" lists per person.
    """
    if _table_exists(conn, "fit_schemas"):
        return
    conn.execute("""
        CREATE TABLE fit_schemas (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            person TEXT NOT NULL CHECK(person IN ('michael','rachel')),
            name TEXT NOT NULL,
            start_date TEXT NOT NULL,
            active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            updated_at TEXT NOT NULL DEFAULT (datetime('now'))
        )""")
    conn.execute("CREATE UNIQUE INDEX fit_schemas_active ON fit_schemas(person) WHERE active = 1")
    conn.execute("""
        CREATE TABLE fit_workouts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            schema_id INTEGER NOT NULL REFERENCES fit_schemas(id) ON DELETE CASCADE,
            code TEXT NOT NULL,
            name TEXT,
            sort_order INTEGER NOT NULL,
            UNIQUE(schema_id, code)
        )""")
    conn.execute("""
        CREATE TABLE fit_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            workout_id INTEGER NOT NULL REFERENCES fit_workouts(id) ON DELETE CASCADE,
            sort_order INTEGER NOT NULL,
            kind TEXT NOT NULL CHECK(kind IN ('kracht','cardio')),
            name TEXT NOT NULL,
            explanation TEXT,
            video_url TEXT,
            sets INTEGER,
            reps_min INTEGER,
            reps_max INTEGER,
            weight_kg REAL,
            rest_seconds INTEGER,
            minutes REAL,
            role TEXT CHECK(role IN ('warming-up','afsluiter')),
            distance_km REAL,
            start_changed_at TEXT
        )""")
    conn.execute("""
        CREATE TABLE fit_alternatives (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            item_id INTEGER NOT NULL REFERENCES fit_items(id) ON DELETE CASCADE,
            sort_order INTEGER NOT NULL,
            name TEXT NOT NULL,
            explanation TEXT,
            video_url TEXT,
            weight_kg REAL,
            start_changed_at TEXT
        )""")
    conn.execute("""
        CREATE TABLE fit_sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            person TEXT NOT NULL CHECK(person IN ('michael','rachel')),
            schema_id INTEGER REFERENCES fit_schemas(id) ON DELETE SET NULL,
            workout_id INTEGER REFERENCES fit_workouts(id) ON DELETE SET NULL,
            schema_name TEXT,
            workout_code TEXT NOT NULL,
            workout_name TEXT,
            workout_date TEXT NOT NULL,
            started_at TEXT NOT NULL,
            finished_at TEXT,
            status TEXT NOT NULL DEFAULT 'bezig' CHECK(status IN ('bezig','gedaan','niet_afgemaakt')),
            point_entry_id INTEGER REFERENCES point_entries(id) ON DELETE SET NULL
        )""")
    conn.execute("CREATE UNIQUE INDEX fit_sessions_open ON fit_sessions(person) WHERE status = 'bezig'")
    conn.execute("CREATE INDEX fit_sessions_date ON fit_sessions(person, workout_date)")
    conn.execute("""
        CREATE TABLE fit_session_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id INTEGER NOT NULL REFERENCES fit_sessions(id) ON DELETE CASCADE,
            item_id INTEGER REFERENCES fit_items(id) ON DELETE SET NULL,
            sort_order INTEGER NOT NULL,
            kind TEXT NOT NULL CHECK(kind IN ('kracht','cardio')),
            planned_name TEXT NOT NULL,
            name TEXT NOT NULL,
            alternative_id INTEGER REFERENCES fit_alternatives(id) ON DELETE SET NULL,
            reps_min INTEGER,
            reps_max INTEGER,
            rest_seconds INTEGER,
            role TEXT,
            planned_minutes REAL,
            minutes REAL,
            distance_km REAL,
            done INTEGER NOT NULL DEFAULT 0,
            thumb INTEGER CHECK(thumb IN (-1, 1))
        )""")
    conn.execute("CREATE INDEX fit_session_items_session ON fit_session_items(session_id)")
    conn.execute("""
        CREATE TABLE fit_sets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_item_id INTEGER NOT NULL REFERENCES fit_session_items(id) ON DELETE CASCADE,
            set_no INTEGER NOT NULL,
            weight_kg REAL,
            reps INTEGER,
            done INTEGER NOT NULL DEFAULT 0,
            done_at TEXT
        )""")
    conn.execute("CREATE INDEX fit_sets_item ON fit_sets(session_item_id)")
    conn.execute("""
        CREATE TABLE fit_preferences (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            kind TEXT NOT NULL CHECK(kind IN ('fijn','liever_niet')),
            text TEXT NOT NULL,
            who TEXT NOT NULL CHECK(who IN ('michael','rachel')),
            noted_on TEXT NOT NULL DEFAULT (date('now')),
            created_at TEXT NOT NULL DEFAULT (datetime('now'))
        )""")
    for kind, text, who in DEFAULT_FIT_PREFERENCES:
        conn.execute("INSERT INTO fit_preferences (kind, text, who, noted_on) VALUES (?, ?, ?, date('now', 'localtime'))",
                     (kind, text, who))


def _migrate_freezer_plan(conn):
    """Vriezerplan (freezer reminders) and Web Push subscriptions. Only new
    tables; nothing existing is touched.

    freezer_reminders: one reminder to freeze or take out a dish. recipe_key
    ("id:5" or "naam:chili") + kind + date is the import key, so a second
    import updates instead of duplicating. auto=1 rows are made from planner
    slots with a freezer link; deleting one by hand leaves a hidden tombstone
    (deleted=1) so it is not made again. no_push=1: was already in the past
    when saved, so it is shown but never sent. time_is_default /
    text_is_default follow the settings / generated text until set by hand.
    push_subscriptions: one row per phone that pressed "Meldingen aanzetten".
    app_settings: simple key/value settings (default reminder times).
    """
    if _table_exists(conn, "freezer_reminders"):
        return
    conn.execute("""
        CREATE TABLE freezer_reminders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            kind TEXT NOT NULL CHECK(kind IN ('invriezen','uithalen')),
            recipe_id INTEGER REFERENCES recipes(id) ON DELETE SET NULL,
            recipe_name TEXT NOT NULL,
            recipe_key TEXT NOT NULL,
            portions REAL,
            date TEXT NOT NULL,
            time TEXT NOT NULL,
            time_is_default INTEGER NOT NULL DEFAULT 1,
            text TEXT NOT NULL,
            text_is_default INTEGER NOT NULL DEFAULT 1,
            plan_date TEXT,
            plan_slot TEXT CHECK(plan_slot IS NULL OR plan_slot IN ('ontbijt','lunch','diner','snack')),
            status TEXT NOT NULL DEFAULT 'gepland' CHECK(status IN ('gepland','verstuurd','gedaan','overgeslagen')),
            source TEXT NOT NULL DEFAULT 'handmatig',
            auto INTEGER NOT NULL DEFAULT 0,
            no_push INTEGER NOT NULL DEFAULT 0,
            deleted INTEGER NOT NULL DEFAULT 0,
            sent_at TEXT,
            sent_count INTEGER NOT NULL DEFAULT 0,
            done_at TEXT,
            done_by TEXT,
            created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
            updated_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
            UNIQUE(kind, recipe_key, date)
        )""")
    conn.execute("CREATE INDEX idx_freezer_reminders_due ON freezer_reminders(status, date, time)")
    conn.execute("""
        CREATE TABLE push_subscriptions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            endpoint TEXT NOT NULL UNIQUE,
            p256dh TEXT NOT NULL,
            auth TEXT NOT NULL,
            person TEXT CHECK(person IS NULL OR person IN ('michael','rachel')),
            device_name TEXT,
            created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
            last_success_at TEXT,
            last_error TEXT,
            fail_count INTEGER NOT NULL DEFAULT 0
        )""")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS app_settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        )""")
    conn.execute("INSERT OR IGNORE INTO app_settings (key, value) VALUES ('vriezer_uithalen_tijd', '20:00')")
    conn.execute("INSERT OR IGNORE INTO app_settings (key, value) VALUES ('vriezer_invriezen_tijd', '21:00')")


def _migrate_cook_plan(conn):
    """Kookplan: cooking / prep moments per date with how the portions are
    divided (eat today, lunch box for later, freezer, left over). Only new
    tables plus one nullable column on freezer_reminders that links the
    invriezen/uithalen reminders a cook moment made.

    cook_plan_items: one moment; date + recipe_key + kind is the import key.
    cook_plan_parts: its destinations in order. destination 'vandaag' uses the
    moment's date; 'over' only has portions (michael/rachel stay 0).
    """
    if _table_exists(conn, "cook_plan_items"):
        return
    conn.execute("""
        CREATE TABLE cook_plan_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            date TEXT NOT NULL,
            kind TEXT NOT NULL CHECK(kind IN ('koken','klaarzetten')),
            recipe_id INTEGER REFERENCES recipes(id) ON DELETE SET NULL,
            recipe_name TEXT NOT NULL,
            recipe_key TEXT NOT NULL,
            portions REAL NOT NULL CHECK(portions > 0),
            note TEXT,
            done INTEGER NOT NULL DEFAULT 0,
            done_at TEXT,
            done_by TEXT,
            created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
            updated_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
            UNIQUE(date, recipe_key, kind)
        )""")
    conn.execute("""
        CREATE TABLE cook_plan_parts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            item_id INTEGER NOT NULL REFERENCES cook_plan_items(id) ON DELETE CASCADE,
            sort_order INTEGER NOT NULL DEFAULT 0,
            destination TEXT NOT NULL CHECK(destination IN ('vandaag','bakje','vriezer','over')),
            date TEXT,
            slot TEXT CHECK(slot IS NULL OR slot IN ('ontbijt','lunch','diner','snack')),
            michael REAL NOT NULL DEFAULT 0,
            rachel REAL NOT NULL DEFAULT 0,
            portions REAL
        )""")
    cols = [r[1] for r in conn.execute("PRAGMA table_info(freezer_reminders)").fetchall()]
    if "cook_item_id" not in cols:
        conn.execute("ALTER TABLE freezer_reminders ADD COLUMN cook_item_id INTEGER")
    conn.execute("INSERT OR IGNORE INTO app_settings (key, value) VALUES ('kookplan_klaarzetten_tijd', '21:00')")


def _migrate_rating_requests(conn):
    """Beoordelen na het eten: one row per cook session per person that says
    when that person eats it for the first time (eat_date + eat_slot), when
    to ask (due_at, Amsterdam 'YYYY-MM-DD HH:MM') and the status of the
    question. Ratings themselves stay in the ratings table, untouched.

    Also one column (with a default) on push_subscriptions (muted_kinds: the
    notification kinds switched off on that phone) and the default times.
    beoordelen_oude_sessies_tot: the highest cook session id at migration;
    sessions up to there are 'old' and never get a push for a moment that
    already passed.
    """
    if _table_exists(conn, "rating_requests"):
        return
    conn.execute("""
        CREATE TABLE rating_requests (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            cook_session_id INTEGER NOT NULL REFERENCES cook_sessions(id) ON DELETE CASCADE,
            person TEXT NOT NULL CHECK(person IN ('michael','rachel')),
            status TEXT NOT NULL CHECK(status IN ('open','beoordeeld','niet_gegeten_doorgeschoven',
                                                  'vervallen','niet_van_toepassing')),
            eat_date TEXT,
            eat_slot TEXT CHECK(eat_slot IS NULL OR eat_slot IN ('ontbijt','lunch','diner','snack')),
            due_at TEXT,
            source TEXT,
            reason TEXT,
            legacy INTEGER NOT NULL DEFAULT 0,
            no_push INTEGER NOT NULL DEFAULT 0,
            popup INTEGER NOT NULL DEFAULT 1,
            pushed_at TEXT,
            push_count INTEGER NOT NULL DEFAULT 0,
            skipped_count INTEGER NOT NULL DEFAULT 0,
            answered_at TEXT,
            created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
            updated_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
            UNIQUE(cook_session_id, person)
        )""")
    conn.execute("CREATE INDEX idx_rating_requests_due ON rating_requests(status, due_at)")
    cols = [r[1] for r in conn.execute("PRAGMA table_info(push_subscriptions)").fetchall()]
    if "muted_kinds" not in cols:
        conn.execute("ALTER TABLE push_subscriptions ADD COLUMN muted_kinds TEXT NOT NULL DEFAULT ''")
    max_id = conn.execute("SELECT COALESCE(MAX(id), 0) FROM cook_sessions").fetchone()[0]
    conn.execute("INSERT OR IGNORE INTO app_settings (key, value) VALUES ('beoordelen_oude_sessies_tot', ?)",
                 (str(max_id),))
    for key, value in (("beoordelen_ontbijt_tijd", "10:00"), ("beoordelen_lunch_tijd", "14:00"),
                       ("beoordelen_diner_tijd", "20:30"), ("beoordelen_snack_tijd", "16:00")):
        conn.execute("INSERT OR IGNORE INTO app_settings (key, value) VALUES (?, ?)", (key, value))


def _migrate_vakken_vriezer(conn):
    """Vakken per persoon, elders eten en vriezervoorraad (dec 2026).

    plan_slot_persons: per date + slot + person at most one deviation from the
    shared dish in plan_slots: soort 'recept' (own dish), 'vriezer' (from the
    freezer stock) or 'elders' (eating out; optional estimated kcal). The app
    keeps that person's portions in plan_slots at 0 while a row exists, so
    code that only reads plan_slots stays correct for the shared part.

    freezer_items is rebuilt in place (same ids, same name, so plan_slots
    links keep working) to also hold loose ingredients and dishes without a
    recipe: kind, name, decimal quantities with a unit, kcal/eiwit per
    portion, catalog link. recipe_id becomes optional (SET NULL instead of
    CASCADE, the name is kept). Rows are copied 1:1, nothing is dropped.

    freezer_usage: what was taken out of the freezer stock (per planned meal,
    or per recipe+week for ingredients). Stock is only reserved by the plan;
    it is booked out here after the planned day (or when the uithalen
    reminder is ticked). Booking starts from today: older plans are not
    booked out retroactively (vriezer_afgeboekt_tot).

    recipes.archived_at: archived recipes (e.g. old "(uit de vriezer)" stand-ins)
    are hidden from lists and suggestions but keep ratings and history.

    freezer_reminders.link_*: snapshot of what was in the linked slot when a
    hand-made reminder was tied to it, so it can follow that dish later.

    shopping_lines: manual quantity per line (kept across regenerate per
    catalog item + unit), "al in huis" amount and the computed quantity at the
    time of the manual change.
    """
    if _table_exists(conn, "plan_slot_persons"):
        return
    conn.execute("""
        CREATE TABLE plan_slot_persons (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            date TEXT NOT NULL,
            slot TEXT NOT NULL CHECK(slot IN ('ontbijt','lunch','diner','snack')),
            person TEXT NOT NULL CHECK(person IN ('michael','rachel')),
            kind TEXT NOT NULL CHECK(kind IN ('recept','vriezer','elders')),
            recipe_id INTEGER REFERENCES recipes(id) ON DELETE SET NULL,
            freezer_item_id INTEGER REFERENCES freezer_items(id) ON DELETE SET NULL,
            portions REAL NOT NULL DEFAULT 1,
            label TEXT,
            kcal REAL,
            protein REAL,
            note TEXT,
            created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
            updated_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
            UNIQUE(date, slot, person)
        )""")
    conn.execute("CREATE INDEX idx_plan_slot_persons_date ON plan_slot_persons(date)")

    conn.execute("""
        CREATE TABLE freezer_items_new (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            kind TEXT NOT NULL DEFAULT 'gerecht' CHECK(kind IN ('gerecht','ingredient')),
            name TEXT NOT NULL,
            recipe_id INTEGER REFERENCES recipes(id) ON DELETE SET NULL,
            cook_session_id INTEGER REFERENCES cook_sessions(id) ON DELETE SET NULL,
            portions_total REAL NOT NULL CHECK(portions_total > 0),
            portions_remaining REAL NOT NULL CHECK(portions_remaining >= 0),
            unit TEXT NOT NULL DEFAULT 'portie' CHECK(unit IN ('portie','g','ml','stuk')),
            kcal_per_portion REAL,
            protein_per_portion REAL,
            estimated INTEGER NOT NULL DEFAULT 0,
            catalog_id INTEGER REFERENCES ingredient_catalog(id) ON DELETE SET NULL,
            auto_use INTEGER NOT NULL DEFAULT 1,
            note TEXT,
            frozen_at TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            added_by TEXT CHECK(added_by IN ('michael','rachel')),
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            updated_at TEXT
        )""")
    conn.execute("""
        INSERT INTO freezer_items_new
            (id, kind, name, recipe_id, cook_session_id, portions_total, portions_remaining, unit,
             kcal_per_portion, protein_per_portion, estimated, frozen_at, expires_at, added_by, created_at)
        SELECT fi.id, 'gerecht', COALESCE(r.name, 'Onbekend gerecht'), fi.recipe_id, fi.cook_session_id,
               fi.portions_total, fi.portions_remaining, 'portie',
               r.kcal_per_portion, r.protein_per_portion, 0, fi.frozen_at, fi.expires_at, fi.added_by, fi.created_at
        FROM freezer_items fi LEFT JOIN recipes r ON r.id = fi.recipe_id""")
    before = conn.execute("SELECT COUNT(*) FROM freezer_items").fetchone()[0]
    after = conn.execute("SELECT COUNT(*) FROM freezer_items_new").fetchone()[0]
    if before != after:
        raise RuntimeError(f"freezer_items: {before} rijen, {after} gekopieerd")
    seq = conn.execute("SELECT seq FROM sqlite_sequence WHERE name = 'freezer_items'").fetchone()
    conn.execute("DROP TABLE freezer_items")
    conn.execute("ALTER TABLE freezer_items_new RENAME TO freezer_items")
    if seq:
        conn.execute("UPDATE sqlite_sequence SET seq = max(seq, ?) WHERE name = 'freezer_items'", (seq[0],))

    conn.execute("""
        CREATE TABLE freezer_usage (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            item_id INTEGER NOT NULL REFERENCES freezer_items(id) ON DELETE CASCADE,
            usage_key TEXT NOT NULL UNIQUE,
            date TEXT,
            slot TEXT,
            person TEXT,
            recipe_id INTEGER REFERENCES recipes(id) ON DELETE SET NULL,
            amount REAL NOT NULL,
            unit TEXT NOT NULL,
            reason TEXT NOT NULL DEFAULT 'plan',
            created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
        )""")

    cols = [r[1] for r in conn.execute("PRAGMA table_info(recipes)").fetchall()]
    if "archived_at" not in cols:
        conn.execute("ALTER TABLE recipes ADD COLUMN archived_at TEXT")

    cols = [r[1] for r in conn.execute("PRAGMA table_info(freezer_reminders)").fetchall()]
    for col in ("link_recipe_id INTEGER", "link_freezer_item_id INTEGER", "link_key TEXT",
                "link_status TEXT", "link_note TEXT"):
        if col.split()[0] not in cols:
            conn.execute(f"ALTER TABLE freezer_reminders ADD COLUMN {col}")

    cols = [r[1] for r in conn.execute("PRAGMA table_info(shopping_lines)").fetchall()]
    for col in ("manual_quantity REAL", "have_quantity REAL", "computed_at_manual REAL", "from_freezer REAL"):
        if col.split()[0] not in cols:
            conn.execute(f"ALTER TABLE shopping_lines ADD COLUMN {col}")
    from zoneinfo import ZoneInfo
    yesterday = (datetime.now(ZoneInfo("Europe/Amsterdam")).date() - timedelta(days=1)).isoformat()
    conn.execute("INSERT OR IGNORE INTO app_settings (key, value) VALUES ('vriezer_afgeboekt_tot', ?)", (yesterday,))


def init_db():
    conn = sqlite3.connect(DB_PATH)
    conn.execute("PRAGMA foreign_keys = ON")
    # Safety net: copy an existing database once before a pending migration
    # runs (the Pi auto-updates nightly and runs this on restart). One copy,
    # even when several migrations are pending at the same start.
    reasons = []
    if not _table_exists(conn, "preferences"):
        reasons.append("voor-weekmenu")
    if not _table_exists(conn, "weight_measurements"):
        reasons.append("voor-gewichtstracker")
    if not _table_exists(conn, "point_entries"):
        reasons.append("voor-puntensysteem")
    if not _table_exists(conn, "ingredient_catalog"):
        reasons.append("voor-boodschappenlijst")
    if not _table_exists(conn, "fit_schemas"):
        reasons.append("voor-fitness")
    if not _table_exists(conn, "freezer_reminders"):
        reasons.append("voor-vriezerplan")
    if not _table_exists(conn, "cook_plan_items"):
        reasons.append("voor-kookplan")
    if not _table_exists(conn, "rating_requests"):
        reasons.append("voor-beoordelen-na-eten")
    if not _table_exists(conn, "plan_slot_persons"):
        reasons.append("voor-vakken-vriezervoorraad")
    if reasons:
        backup_db(conn, "-".join(reasons))

    conn.executescript("""
        CREATE TABLE IF NOT EXISTS recipes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            description TEXT,
            cook_time INTEGER,
            difficulty TEXT CHECK(difficulty IN ('easy','medium','hard')),
            cuisine_type TEXT,
            is_vegetarian INTEGER NOT NULL DEFAULT 0,
            is_vegan INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS ingredients (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            recipe_id INTEGER NOT NULL REFERENCES recipes(id) ON DELETE CASCADE,
            name TEXT NOT NULL,
            amount TEXT,
            unit TEXT,
            sort_order INTEGER NOT NULL DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS steps (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            recipe_id INTEGER NOT NULL REFERENCES recipes(id) ON DELETE CASCADE,
            sort_order INTEGER NOT NULL,
            description TEXT NOT NULL,
            wait_time_minutes INTEGER,
            track TEXT NOT NULL DEFAULT 'main' CHECK(track IN ('main','meanwhile'))
        );

        CREATE TABLE IF NOT EXISTS session_groups (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            created_at TEXT NOT NULL DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS step_durations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            recipe_id INTEGER NOT NULL REFERENCES recipes(id) ON DELETE CASCADE,
            track TEXT NOT NULL DEFAULT 'main' CHECK(track IN ('main','meanwhile')),
            sort_order INTEGER NOT NULL,
            avg_seconds REAL NOT NULL,
            stddev_seconds REAL NOT NULL DEFAULT 0,
            sample_count INTEGER NOT NULL DEFAULT 0,
            updated_at TEXT NOT NULL DEFAULT (datetime('now')),
            UNIQUE(recipe_id, track, sort_order)
        );

        CREATE TABLE IF NOT EXISTS step_time_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            recipe_id INTEGER NOT NULL REFERENCES recipes(id) ON DELETE CASCADE,
            track TEXT NOT NULL DEFAULT 'main' CHECK(track IN ('main','meanwhile')),
            sort_order INTEGER NOT NULL,
            cook_session_id INTEGER NOT NULL REFERENCES cook_sessions(id) ON DELETE CASCADE,
            seconds INTEGER NOT NULL,
            counted INTEGER,
            recorded_at TEXT NOT NULL DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS cook_sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            recipe_id INTEGER NOT NULL REFERENCES recipes(id) ON DELETE CASCADE,
            cooked_at TEXT NOT NULL DEFAULT (datetime('now')),
            notes TEXT,
            cooked_by TEXT CHECK(cooked_by IN ('michael','rachel'))
        );

        CREATE TABLE IF NOT EXISTS photos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            cook_session_id INTEGER NOT NULL REFERENCES cook_sessions(id) ON DELETE CASCADE,
            file_path TEXT NOT NULL,
            uploaded_at TEXT NOT NULL DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS ratings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            cook_session_id INTEGER NOT NULL REFERENCES cook_sessions(id) ON DELETE CASCADE,
            user TEXT NOT NULL CHECK(user IN ('michael','rachel')),
            stars INTEGER NOT NULL CHECK(stars BETWEEN 1 AND 5),
            rated_at TEXT NOT NULL DEFAULT (datetime('now')),
            UNIQUE(cook_session_id, user)
        );

        CREATE TABLE IF NOT EXISTS freezer_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            recipe_id INTEGER NOT NULL REFERENCES recipes(id) ON DELETE CASCADE,
            cook_session_id INTEGER REFERENCES cook_sessions(id) ON DELETE SET NULL,
            portions_total INTEGER NOT NULL CHECK(portions_total > 0),
            portions_remaining INTEGER NOT NULL CHECK(portions_remaining >= 0),
            frozen_at TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            added_by TEXT CHECK(added_by IN ('michael','rachel')),
            created_at TEXT NOT NULL DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS meal_plan (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            week_start TEXT NOT NULL,
            day TEXT NOT NULL CHECK(day IN ('mon','tue','wed','thu','fri','sat','sun')),
            recipe_id INTEGER REFERENCES recipes(id) ON DELETE SET NULL,
            locked INTEGER NOT NULL DEFAULT 0,
            UNIQUE(week_start, day)
        );

        CREATE TABLE IF NOT EXISTS meal_plan_sides (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            week_start TEXT NOT NULL,
            day TEXT NOT NULL CHECK(day IN ('mon','tue','wed','thu','fri','sat','sun')),
            recipe_id INTEGER NOT NULL REFERENCES recipes(id) ON DELETE CASCADE,
            UNIQUE(week_start, day, recipe_id)
        );
    """)

    # Migration: cooked_by was added after the initial cook_sessions table;
    # existing databases need the column added since CREATE TABLE IF NOT EXISTS
    # is a no-op when the table already exists.
    cols = [row[1] for row in conn.execute("PRAGMA table_info(cook_sessions)").fetchall()]
    if "cooked_by" not in cols:
        conn.execute("ALTER TABLE cook_sessions ADD COLUMN cooked_by TEXT CHECK(cooked_by IN ('michael','rachel'))")

    # Migration: side dish / baking categories, added after the initial recipes table.
    cols = [row[1] for row in conn.execute("PRAGMA table_info(recipes)").fetchall()]
    if "is_side_dish" not in cols:
        conn.execute("ALTER TABLE recipes ADD COLUMN is_side_dish INTEGER NOT NULL DEFAULT 0")
    if "is_baking" not in cols:
        conn.execute("ALTER TABLE recipes ADD COLUMN is_baking INTEGER NOT NULL DEFAULT 0")
    # Advent category (December baking/treats): never gets a Nutri-Score.
    if "is_advent" not in cols:
        conn.execute("ALTER TABLE recipes ADD COLUMN is_advent INTEGER NOT NULL DEFAULT 0")

    # Migration: photo uploader attribution, added after the initial photos table.
    # Existing photos get NULL (unknown uploader) since there's no way to backfill this.
    cols = [row[1] for row in conn.execute("PRAGMA table_info(photos)").fetchall()]
    if "uploaded_by" not in cols:
        conn.execute("ALTER TABLE photos ADD COLUMN uploaded_by TEXT CHECK(uploaded_by IN ('michael','rachel'))")

    # Migration: cooking mode, added after the initial cook_sessions table.
    # `cooking_mode` distinguishes sessions started via the new guided flow from
    # legacy instant ones — this matters because it's what makes the cook (not
    # just the other person) show up in their own pending-review queue. Existing
    # rows are backfilled to cooking_mode=0 (via the column DEFAULT) and
    # finished_at=cooked_at (immediately "done", matching their old behavior),
    # so upgrading never retroactively surfaces a backlog of self-review prompts.
    cols = [row[1] for row in conn.execute("PRAGMA table_info(cook_sessions)").fetchall()]
    if "cooking_mode" not in cols:
        conn.execute("ALTER TABLE cook_sessions ADD COLUMN cooking_mode INTEGER NOT NULL DEFAULT 0")
    if "current_step" not in cols:
        conn.execute("ALTER TABLE cook_sessions ADD COLUMN current_step INTEGER NOT NULL DEFAULT 0")
    if "step_started_at" not in cols:
        conn.execute("ALTER TABLE cook_sessions ADD COLUMN step_started_at TEXT")
    if "timer_seconds" not in cols:
        conn.execute("ALTER TABLE cook_sessions ADD COLUMN timer_seconds INTEGER")
    if "timer_started_at" not in cols:
        conn.execute("ALTER TABLE cook_sessions ADD COLUMN timer_started_at TEXT")
    if "finished_at" not in cols:
        conn.execute("ALTER TABLE cook_sessions ADD COLUMN finished_at TEXT")
        conn.execute("UPDATE cook_sessions SET finished_at = cooked_at WHERE finished_at IS NULL")

    # Migration: freezer tracking fields, added after the initial recipes table.
    cols = [row[1] for row in conn.execute("PRAGMA table_info(recipes)").fetchall()]
    if "portions" not in cols:
        conn.execute("ALTER TABLE recipes ADD COLUMN portions INTEGER")
    if "is_freezable" not in cols:
        conn.execute("ALTER TABLE recipes ADD COLUMN is_freezable INTEGER NOT NULL DEFAULT 1")
    if "freezer_months" not in cols:
        conn.execute("ALTER TABLE recipes ADD COLUMN freezer_months INTEGER")

    # Migration: link a meal_plan day to the freezer batch it was suggested from.
    # SET NULL on delete so consuming/removing the freezer item detaches the
    # day's badge instead of deleting the day's plan entry.
    cols = [row[1] for row in conn.execute("PRAGMA table_info(meal_plan)").fetchall()]
    if "freezer_item_id" not in cols:
        conn.execute("ALTER TABLE meal_plan ADD COLUMN freezer_item_id INTEGER REFERENCES freezer_items(id) ON DELETE SET NULL")

    # Migration: last_activity_at drives the "close an abandoned cooking
    # session after inactivity" feature — updated on every step/timer action
    # plus a frontend heartbeat while the cooking page is open and visible.
    # Backfill only matters for rows still in progress (finished_at IS NULL);
    # finished sessions never get staleness-checked, so leaving them NULL is fine.
    cols = [row[1] for row in conn.execute("PRAGMA table_info(cook_sessions)").fetchall()]
    if "last_activity_at" not in cols:
        conn.execute("ALTER TABLE cook_sessions ADD COLUMN last_activity_at TEXT")
        conn.execute(
            "UPDATE cook_sessions SET last_activity_at = COALESCE(step_started_at, cooked_at) WHERE finished_at IS NULL"
        )

    # Migration: steps gain an explicit wait time (replacing regex-parsing of
    # the description text) and a track ('main' vs 'meanwhile') so the recipe
    # builder can hold a pool of flexible-timing steps alongside the guided
    # main sequence. Existing rows default to track='main' via the column
    # DEFAULT, which is exactly the old (single-track) behavior.
    cols = [row[1] for row in conn.execute("PRAGMA table_info(steps)").fetchall()]
    if "wait_time_minutes" not in cols:
        conn.execute("ALTER TABLE steps ADD COLUMN wait_time_minutes INTEGER")
    if "track" not in cols:
        conn.execute("ALTER TABLE steps ADD COLUMN track TEXT NOT NULL DEFAULT 'main' CHECK(track IN ('main','meanwhile'))")

    # Migration: cook_sessions gain a nullable group_id linking two sessions
    # started together via "Kook samen met..." (paired multi-recipe cooking).
    # Most sessions are solo and stay NULL.
    cols = [row[1] for row in conn.execute("PRAGMA table_info(cook_sessions)").fetchall()]
    if "group_id" not in cols:
        conn.execute("ALTER TABLE cook_sessions ADD COLUMN group_id INTEGER REFERENCES session_groups(id) ON DELETE SET NULL")

    # Migration: active_seconds is the wall-clock duration of a finished
    # cooking-mode session (cooked_at -> finished_at), stored per session so the
    # median of recent cooks can seed the "time remaining" estimate. It's a
    # recipe-level signal that survives step edits, unlike the per-step
    # step_durations history. NULL for legacy rows and retroactively logged
    # meals (which have finished_at == cooked_at).
    if "active_seconds" not in cols:
        conn.execute("ALTER TABLE cook_sessions ADD COLUMN active_seconds INTEGER")

    # Migration: step_durations gains an EWMA standard deviation alongside the
    # rolling mean, so outlier detection can use +-2 sigma once enough samples
    # exist and the UI can show an estimate range. Old rows default to 0 and
    # get a real value the next time a sample for that step is recorded.
    cols = [row[1] for row in conn.execute("PRAGMA table_info(step_durations)").fetchall()]
    if "stddev_seconds" not in cols:
        conn.execute("ALTER TABLE step_durations ADD COLUMN stddev_seconds REAL NOT NULL DEFAULT 0")

    # Migration: AI healthiness score (0-100) plus its rationale and a
    # "gezonder maken" tip for the recipe detail "lees meer" panel. All
    # nullable — a recipe is simply "not yet scored" until health-review runs,
    # and the planner treats NULL as neutral. The A-E grade is derived from
    # health_score at read time (app/health.py), not stored.
    cols = [row[1] for row in conn.execute("PRAGMA table_info(recipes)").fetchall()]
    if "health_score" not in cols:
        conn.execute("ALTER TABLE recipes ADD COLUMN health_score INTEGER")
    if "health_rationale" not in cols:
        conn.execute("ALTER TABLE recipes ADD COLUMN health_rationale TEXT")
    if "health_tip" not in cols:
        conn.execute("ALTER TABLE recipes ADD COLUMN health_tip TEXT")
    if "health_scored_at" not in cols:
        conn.execute("ALTER TABLE recipes ADD COLUMN health_scored_at TEXT")

    # Migration: prep_time (hands-on minutes, no waiting/oven time) sits
    # alongside cook_time, which now means total time start-to-table. Both
    # nullable; the URL importer fills them from schema.org prepTime/totalTime.
    if "prep_time" not in cols:
        conn.execute("ALTER TABLE recipes ADD COLUMN prep_time INTEGER")

    # Migration: a recipe's own cover image (a "/uploads/<uuid>.<ext>" path
    # served by the static mount, same as cook-session photos). Currently only
    # set by the URL importer, which downloads the source page's schema.org
    # image / og:image into UPLOAD_DIR. A real cook-session photo still wins
    # over this in RecipeOut.cover_photo — the imported image is the fallback
    # shown until someone has actually cooked and photographed the dish.
    if "image_path" not in cols:
        conn.execute("ALTER TABLE recipes ADD COLUMN image_path TEXT")

    # All-or-nothing: if anything in the weekmenu migration fails, SQLite rolls
    # the whole block back (DDL included) so it simply retries next start.
    conn.commit()
    conn.isolation_level = None
    conn.execute("BEGIN")
    try:
        _migrate_weekmenu(conn)
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise

    # Weight tracker (Gewicht page). Only new tables, no existing data touched.
    # One profile row per person, seeded once; kcal_target is meant to be set
    # by an external Claude skill via PUT /weight/profiles/{person}/kcal-target.
    # One measurement per person per week, where a week runs Sunday..Saturday;
    # week_start (that Sunday) is stored so the UNIQUE constraint enforces it.
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS weight_profiles (
            person TEXT PRIMARY KEY CHECK(person IN ('michael','rachel')),
            height_cm INTEGER,
            birth_year INTEGER,
            sex TEXT CHECK(sex IN ('man','vrouw')),
            activity_level TEXT CHECK(activity_level IN ('zittend','licht_actief','matig_actief','zeer_actief')),
            goal_weight_kg REAL,
            kcal_target INTEGER,
            kcal_target_note TEXT,
            kcal_target_updated_at TEXT,
            updated_at TEXT
        );

        CREATE TABLE IF NOT EXISTS weight_measurements (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            person TEXT NOT NULL CHECK(person IN ('michael','rachel')),
            measured_on TEXT NOT NULL,
            week_start TEXT NOT NULL,
            weight_kg REAL NOT NULL CHECK(weight_kg >= 30 AND weight_kg <= 300),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE(person, week_start)
        );

        INSERT OR IGNORE INTO weight_profiles (person) VALUES ('michael'), ('rachel');
    """)
    conn.commit()

    # Points system (Punten page). Only new tables; nothing existing is
    # touched. All-or-nothing like the weekmenu block, so a failure simply
    # retries on the next start.
    conn.isolation_level = None
    conn.execute("BEGIN")
    try:
        _migrate_points(conn)
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise

    # Shopping list (Boodschappen page). Only new tables; recipes, plans and
    # ratings are read, never changed. All-or-nothing, retried next start.
    conn.execute("BEGIN")
    try:
        _migrate_shopping(conn)
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise

    # Fitness tracker. Only new tables, all-or-nothing, retried next start.
    conn.execute("BEGIN")
    try:
        _migrate_fitness(conn)
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise

    # Vriezerplan + push subscriptions. Only new tables, all-or-nothing.
    conn.execute("BEGIN")
    try:
        _migrate_freezer_plan(conn)
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise

    # Kookplan. New tables + one nullable column, all-or-nothing.
    conn.execute("BEGIN")
    try:
        _migrate_cook_plan(conn)
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise

    # Beoordelen na het eten. New table + one column with a default, all-or-nothing.
    conn.execute("BEGIN")
    try:
        _migrate_rating_requests(conn)
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise

    # Vakken per persoon + vriezervoorraad. Rebuilds freezer_items in place,
    # so foreign keys are off during the copy (SQLite's documented way) and
    # checked before commit. All-or-nothing; the backup above is the way back.
    if not _table_exists(conn, "plan_slot_persons"):
        conn.execute("PRAGMA foreign_keys = OFF")
        def _fk_problems():
            out = set()
            for t in ("freezer_items", "plan_slots", "plan_slot_persons", "freezer_usage"):
                if _table_exists(conn, t):
                    out |= {tuple(r) for r in conn.execute(f"PRAGMA foreign_key_check({t})").fetchall()}
            return out

        conn.execute("BEGIN")
        try:
            known = _fk_problems()  # pre-existing problems are not ours to fail on
            _migrate_vakken_vriezer(conn)
            bad = _fk_problems() - known
            if bad:
                raise RuntimeError(f"foreign_key_check na migratie: {sorted(bad)[:5]}")
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.execute("PRAGMA foreign_keys = ON")

    conn.close()
