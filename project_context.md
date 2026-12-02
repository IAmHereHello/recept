# ReceptApp — Project Context

Personal recipe manager and weekly meal planner for Rachel and Michael, hosted on a Raspberry Pi 5 via Tailscale.

---

## Stack

| Layer      | Technology                              | Port  |
|------------|-----------------------------------------|-------|
| Frontend   | React 19 + Vite + Tailwind v4 + PWA    | 3001  |
| Backend    | FastAPI (Python) + Uvicorn             | 8001  |
| Database   | SQLite (`backend/receptapp.db`)        | —     |
| AI import  | Claude Haiku (`claude-haiku-4-5-20251001`) | —  |

---

## Running locally

```bash
# Backend
cd backend
python -m venv venv && venv\Scripts\activate  # Windows
pip install -r requirements.txt
uvicorn main:app --reload --port 8001

# Frontend (new terminal)
cd frontend
npm install
npm run dev        # http://localhost:3001
```

Vite proxies `/api/*` and `/uploads/*` to the backend on port 8001.

---

## Project structure

```
ReceptApp/
├── backend/
│   ├── main.py                  # FastAPI app, lifespan, middleware, mounts
│   ├── requirements.txt
│   ├── receptapp.db             # SQLite database (git-ignored)
│   ├── uploads/                 # Uploaded photos (git-ignored)
│   └── app/
│       ├── config.py            # Shared paths (UPLOAD_DIR)
│       ├── notifications.py     # Registry of notification kinds (Instellingen > Meldingen lists them; per phone only switched-off kinds are stored)
│       ├── push.py              # Web Push: VAPID keys (backend/secrets/, not in git), RFC 8291 encryption, send
│       ├── database.py          # SQLite connection, init_db()
│       ├── models.py            # Pydantic schemas
│       └── routers/
│           ├── recipes.py       # CRUD for recipes + ingredients + steps
│           ├── sessions.py      # Cook sessions, ratings, photo uploads
│           ├── planner.py       # Weekly meal plan, suggestions, grocery list
│           ├── import_recipe.py # AI-powered URL → recipe import
│           ├── freezer.py       # Freezer inventory (THT tracking, consume, expiry)
│           ├── preferences.py   # Voorkeuren: 'niet_eten' + 'geleerd' lists
│           ├── weekmenu.py      # JSON import (recept/planning/beoordelingen/voorkeuren) + /export read-out
│           ├── weight.py        # Weight tracker (profiles, weekly weigh-ins, stats, kcal target)
│           ├── points.py        # Punten: team points, automatic weigh/bonus/streak points, milestones, JSON import
│           ├── home.py          # GET /home: points summary, Saturday weigh reminder, today, fitness, open shopping lines
│           ├── fitness.py       # Fitness tracker: schemas (import + bijwerken), live workout log, Sportschool points, history, oefenvoorkeuren, export part
│           ├── cook_plan.py     # Kookplan: cook/prep moments with portion division, import, links vriezerplan reminders, 21:00 prep push (tick job)
│           ├── beoordelen.py    # Beoordelen na het eten: eat moment per cook session per person (kookplan > planner > start time), pop-up queue, combined rating push per moment, "niet gegeten", export part
│           └── freezer_plan.py  # Vriezerplan: invriezen/uithalen reminders, auto from planner freezer links, import, push subscriptions, minute loop (tick)
└── frontend/
    ├── vite.config.js
    ├── vitest.config.js
    ├── vitest.setup.js
    ├── index.html
    └── src/
        ├── App.jsx              # Router setup
        ├── main.jsx
        ├── lib/
        │   ├── api.js           # All fetch calls (BASE = '/api'); /health bypasses it (unprefixed)
        │   ├── user.js          # localStorage identity (michael | rachel)
        │   └── serviceWorker.js # SW registration + proactive update() checks
        ├── components/
        │   ├── Nav.jsx                  # Bottom tab bar
        │   ├── StarRating.jsx           # 1–5 star widget, half-star click/render support
        │   ├── Badge.jsx                # Coloured pill chip
        │   ├── ReviewGate.jsx           # Non-dismissible pending-review modal
        │   ├── PhotoUploader.jsx        # Shared upload button+input (RecipeDetail + CookingMode)
        │   └── ActiveSessionBanner.jsx  # Ambient "X is cooking — nog Y min" banner, polls /sessions/active
        └── pages/
            ├── Home.jsx         # Dashboard: recent + top-rated
            ├── RecipeList.jsx   # Filterable recipe list (vegetarian/baking/difficulty chips)
            ├── RecipeDetail.jsx # Recipe view, cook sessions, edit/delete own ratings+photos
            ├── RecipeForm.jsx   # Create / edit recipe + URL import
            ├── CookingMode.jsx  # Guided step-by-step cooking flow (wake lock, timers, finish+photo)
            ├── Planner.jsx      # Weekly planner (Sun-Sat, 4 slots, portions per person), side dishes, grocery list
            ├── Importeren.jsx   # /importeren/:soort, paste JSON for the weekmenu skill
            ├── Voorkeuren.jsx   # /voorkeuren, editable taste memory
            ├── Overzicht.jsx    # /overzicht?week=, read-out of recipes, ratings, plans
            ├── Vriezer.jsx      # Freezer inventory (THT color-coding, consume/edit/delete, manual add)
            ├── Gewicht.jsx      # Weight tracker: weigh-in, SVG chart + trend line, profiles, "nog niet gewogen" signal
            └── Settings.jsx     # Identity picker + app version + update check
```

Backend tests live in `backend/tests/` (pytest, `pytest.ini`, `requirements-dev.txt`); frontend tests sit next to the code they cover (`*.test.js` / `*.test.jsx`). See **Testing** below.

---

## Data model

```
recipes          — id, name, description, cook_time (total, start→table), prep_time (hands-on only, nullable),
                   difficulty, cuisine_type, is_vegetarian, is_vegan, is_side_dish, is_baking, is_advent,
                   portions, is_freezable (default true), freezer_months (nullable THT override),
                   health_score/health_rationale/health_tip/health_scored_at (nullable), image_path (nullable), created_at
ingredients      — id, recipe_id, name, amount, unit, sort_order
steps            — id, recipe_id, sort_order, description, wait_time_minutes (nullable), track (main|meanwhile)
cook_sessions    — id, recipe_id, cooked_at, notes, cooked_by (michael|rachel, nullable),
                   cooking_mode (bool), current_step, step_started_at, timer_seconds, timer_started_at,
                   last_activity_at, group_id (nullable), active_seconds (nullable — wall-clock of a finished cook),
                   finished_at (nullable — NULL = still cooking)
step_durations   — recipe_id, track, sort_order, avg_seconds, stddev_seconds, sample_count (EWMA per step)
step_time_logs   — raw per-observation seconds, counted (NULL=pending / 1 / 0), keyed by (recipe_id, track, sort_order)
photos           — id, cook_session_id, file_path, uploaded_at, uploaded_by (michael|rachel, nullable)
ratings          — id, cook_session_id, user (michael|rachel), stars (1–5, 0.5 steps), rated_at
                   UNIQUE(cook_session_id, user)
meal_plan        — id, week_start, day (mon–sun), recipe_id, locked, freezer_item_id (nullable FK)
                   UNIQUE(week_start, day)
meal_plan_sides  — id, week_start, day (mon–sun), recipe_id
                   UNIQUE(week_start, day, recipe_id) — multiple side dishes per day
freezer_items    — id, recipe_id (CASCADE), cook_session_id (nullable, SET NULL), portions_total,
                   portions_remaining, frozen_at, expires_at (both bare ISO dates), added_by
                   (michael|rachel, nullable), created_at
weight_profiles  — person PK (michael|rachel, both seeded), height_cm, birth_year, sex (man|vrouw),
                   activity_level (zittend|licht_actief|matig_actief|zeer_actief), goal_weight_kg,
                   kcal_target, kcal_target_note, kcal_target_updated_at, updated_at (all nullable)
weight_measurements — id, person, measured_on (ISO date), week_start (the Sunday of that week),
                   weight_kg (CHECK 30..300), created_at, updated_at; UNIQUE(person, week_start)
```

Note: `ratings.stars` is still declared `INTEGER` in SQLite but stores half-star values fine —
SQLite's column-affinity conversion only coerces a REAL to INTEGER when it's lossless, so `3.5`
is stored untouched and the existing `CHECK(stars BETWEEN 1 AND 5)` already accepts it. No
migration was needed; validation (must be a multiple of 0.5) happens in `RatingIn` instead.

---

## API endpoints

| Method | Path                          | Description                        |
|--------|-------------------------------|------------------------------------|
| GET    | /recipes/                     | List recipes (filterable: vegetarian, vegan, difficulty, cuisine, side_dish, baking, freezable) |
| POST   | /recipes/                     | Create recipe                      |
| GET    | /recipes/{id}                 | Get recipe with ingredients+steps  |
| PUT    | /recipes/{id}                 | Update recipe                      |
| DELETE | /recipes/{id}                 | Delete recipe                      |
| GET    | /sessions/recipe/{id}         | Sessions for a recipe              |
| POST   | /sessions/                    | Start a cook session (`cooked_by`, `cooking_mode`) |
| GET    | /sessions/active              | Currently in-progress cooking-mode session (or `null`), with computed remaining time |
| GET    | /sessions/{id}                | Get a single session                |
| POST   | /sessions/{id}/step           | Advance cooking mode to a step index |
| POST   | /sessions/{id}/timer          | Start a timer for the current step |
| DELETE | /sessions/{id}/timer          | Cancel the active timer            |
| POST   | /sessions/{id}/finish         | Mark cooking mode finished (unblocks the review gate) |
| POST   | /sessions/{id}/rate           | Rate a session                     |
| DELETE | /sessions/{id}/rate/{user}    | Remove a user's rating for a session |
| GET    | /sessions/pending/{user}      | Sessions `user` still owes a review for (each entry now also carries the recipe's `is_freezable`/`portions`, used by `ReviewGate`'s freezer step) |
| POST   | /sessions/{id}/photo          | Upload photo for a session (`uploaded_by` required) |
| DELETE | /sessions/{id}/photo/{photo_id} | Delete a photo (row + file)      |
| GET    | /plan/{week_start}            | Get week plan (ISO date Monday), each day includes `sides` and, if `freezer_item_id` is set, a `freezer` object (`portions_remaining`/`portions_total`/`expires_at`) |
| POST   | /plan/suggest/{week_start}    | Generate suggestions (excludes side/baking recipes); freezer batches within 14 days of THT are boosted ahead of normal scoring, tagged `from_freezer`/`freezer_item_id`/`portions_remaining` |
| PUT    | /plan/{week_start}/{day}      | Set a day's main recipe (400 if it's a side/baking recipe); body may include `freezer_item_id` to link the day to a freezer batch |
| DELETE | /plan/{week_start}/{day}      | Clear a day (also clears its side dishes) |
| POST   | /plan/{week_start}/{day}/sides | Attach a side dish to a day       |
| DELETE | /plan/{week_start}/{day}/sides/{recipe_id} | Remove a side dish from a day |
| POST   | /plan/grocery                 | Grocery list for week (mains + sides, excludes past days): `items` combines same ingredients across recipes, `by_recipe` kept per recipe |
| POST   | /import/                      | Import recipe from URL via AI      |
| GET    | /freezer/                     | List freezer stock, soonest-expiry first |
| POST   | /freezer/                     | Add a freezer batch (`recipe_id`, `portions_total`; `frozen_at`/`expires_at` default to today / recipe's `freezer_months`-or-3-month THT, both overridable) |
| POST   | /freezer/{id}/consume          | Decrement `portions_remaining`; hitting 0 deletes the row (204) |
| POST   | /freezer/{id}/expires          | Manually correct a batch's THT     |
| DELETE | /freezer/{id}                 | Remove a freezer batch entirely    |
| GET    | /print/status                 | `{enabled, printer}`: whether direct Pi printing is configured (`PRINTER_NAME`) |
| POST   | /recipes/{id}/print           | Print a recipe on the Pi's printer, no dialog (503 if no printer set up, 502 on render/CUPS failure) |
| GET    | /dashboard/status             | Read-only snapshot for external polling (active cook + today's planned meal), no auth |
| GET    | /weight/overview              | Weight tracker: per person profile, all measurements, stats (start/current/goal/to-go/4-week pace/8-week trend), `weighed_this_week`. Also read weekly by an external Claude skill |
| PUT    | /weight/profiles/{person}     | Update a profile (full replace of the editable fields) |
| PUT    | /weight/profiles/{person}/kcal-target | Set `kcal_target` (+ optional `note`), stamps `kcal_target_updated_at`; meant for the Claude skill |
| POST   | /weight/measurements/{person} | Add a weigh-in (`measured_on` default today, no future dates); 409 + `detail.existing` if that Sun..Sat week already has one, resend with `overwrite: true` to replace it |
| PUT    | /weight/measurements/{id}     | Correct a weigh-in (same 409/`overwrite` rule if the new date lands in another filled week) |
| DELETE | /weight/measurements/{id}     | Delete a weigh-in |
| GET    | /health                       | Health check + running git short-hash (`version`) |

---

## Testing

**Backend** — pytest + FastAPI `TestClient`, each test gets its own isolated temp SQLite file (no shared state, no need to mock the DB):
```bash
cd backend
venv\Scripts\pytest -q      # Windows
venv/bin/pytest -q          # Linux/Pi
```
Covers recipe/session/planner CRUD, the pending-review gate queue logic (including the cooking-mode vs legacy-session distinction), meal-plan scoring/cooldown/grocery aggregation, side-dish/baking category rules, cooking-mode step/timer/finish/active-session endpoints, half-star rating validation, review/photo edit-delete, mocked AI-import error paths (no real network/Anthropic calls), a direct regression test for the `check_same_thread` fix, and the freezer inventory (CRUD, THT defaulting/override, partial-consume/consume-to-zero, cascade/SET-NULL delete semantics, suggestion-boost windowing, and a migration regression test for the first-ever FK column added via `ALTER TABLE ADD COLUMN`). 93 tests as of the freezer-inventory feature.

**Frontend** — Vitest + Testing Library:
```bash
cd frontend
npm test
```
Covers `ReviewGate`'s modal/queue behavior (including its two-phase rating→freezer flow), the `api.js`/`user.js` helpers, half-star `StarRating` click/render behavior, `PhotoUploader`, `ActiveSessionBanner` polling, `CookingMode`'s step navigation/timer/wake-lock, `RecipeDetail`'s rating/photo edit-delete affordances, `RecipeList`'s baking filter, `RecipeForm`'s freezer field coercion/prefill, `Vriezer`'s THT color thresholds and consume/add flows, and `Planner`'s past-day dimming, side-dish flow, share-button feedback, and freezer suggestion/badge/consume flow. 76 tests as of the freezer-inventory feature. Pinned to `vitest@^2.1.9` + `jsdom@^25` — `vitest@4`'s bundled `vite@8`/rolldown dependency failed to install (native binding + Node-version mismatch) on this project's Windows dev machine; re-evaluate before upgrading, especially on the Pi's ARM64 Linux.

---

## Key design decisions

- **Two fixed users**: Michael and Rachel. Identity stored in `localStorage` per device. Either person can rate on behalf of the other from their own device.
- **Cook sessions**: Every time a recipe is cooked creates a new session, tagged with `cooked_by` (who marked it). Ratings and photos attach to sessions, not recipes. Aggregate rating (`avg_rating`) is computed across all sessions.
- **Review gate**: on app load, `<ReviewGate>` (frontend/src/components/ReviewGate.jsx) checks `GET /sessions/pending/{me}` — finished sessions `me` hasn't rated yet. If any exist, a non-dismissible full-screen modal blocks all interaction (no skip/close) and queues through them one at a time (oldest first); the app becomes usable again once the queue is empty. Historically this only ever prompted the *other* person (not whoever cooked it); see the **Cooking mode** bullet below for how that changed for sessions started via the new guided flow.
- **SQLite connections**: `get_db()` uses `check_same_thread=False` — required because FastAPI runs sync dependencies/endpoints via anyio's threadpool, which does not guarantee the same worker thread across those calls. Without it, requests intermittently (~50% of the time) raised `sqlite3.ProgrammingError: SQLite objects created in a thread can only be used in that same thread`, which surfaced in the UI as recipe pages randomly showing "Niet gevonden." Keep this flag if the connection-per-request pattern in `database.py` ever changes.
- **Meal planner scoring**: base score = avg stars (default 3.0 for unrated), +0.5 bonus for never-rated dishes, −1.5 soft cooldown for dishes cooked within the last 14 days.
- **AI import**: fetches raw HTML (truncated to 40k chars), sends to Haiku with a strict JSON schema prompt. User reviews extracted fields before saving.
- **Grocery list**: built from the current week's meal plan (mains + side dishes), excluding past days. `app/grocery.py` combines same-named ingredients (case/whitespace-insensitive) across recipes, summing amounts in compatible units (kg/g, l/dl/cl/ml, el, tl, stuks, or any other identical unit) and keeping unsummable ones ("snufje", "2-3") as text; a recipe planned twice counts twice. No plural matching ("ui" vs "uien" stay separate). The modal has *Kopieer* and *Deel*: the Pi serves plain http, where `navigator.clipboard` and usually `navigator.share` don't exist, so copying falls back to a hidden-textarea `document.execCommand('copy')`, and *Deel* falls back to copying when there is no share sheet. Status banner stays silent only on a user-cancelled (`AbortError`) share.
- **Photo storage**: uploaded to `backend/uploads/`, served as static files at `/uploads/`. Accepted types: jpg, jpeg, png, webp, heic. Deleting a recipe cascades the `photos` DB rows automatically, but the actual files on disk do not delete themselves — `recipes.py`'s `delete_recipe` explicitly removes them from `UPLOAD_DIR` after the DB commit so they don't leak indefinitely.
- **Ingredient quantities in steps**: `frontend/src/lib/stepIngredients.js` splits step text into text/ingredient parts (`StepText` renders them in CookingMode and RecipeDetail; the print sheet uses `plainStepText`). Steps with tags `@[naam]` / `@[naam|100 g]` use only the tags; steps without tags auto-match ingredient names (whole words, last word of the name, singular/plural). Quantities scale with `?porties=`. The step editor (`IngredientTagTextarea`) opens a list on `@`: recipe ingredients, then catalog names; picking a non-recipe name adds it to the ingredient list. Renaming an ingredient renames its tags. JSON import keeps tags and warns about tags not in `ingredienten`.
- **PWA update checks**: the service worker (`frontend/src/sw.js`) does no fetch-interception/precaching (`injectManifest` with empty `globPatterns`) — its only job is to force every open tab to reload once a *new* SW version activates (`skipWaiting` + `clients.claim()` + `clients.navigate()`). Getting the browser to actually notice a new SW is the hard part: the browser's own background check is throttled to roughly once per 24h, which made real deploys lag on phones. `frontend/src/lib/serviceWorker.js` now calls `registration.update()` explicitly on load and whenever the tab returns to the foreground (`visibilitychange`), bypassing that throttle. Settings also exposes a manual "Controleer op updates" button wired to the same `update()` call — register immediately (not deferred to `window.load`), since the button can be tapped before `load` fires on a slow connection, which previously raced `registrationPromise` and always failed.
- **Version indicator**: both the frontend (git short-hash baked in at build time via `vite.config.js`'s `define: { __APP_VERSION__ }`, computed via `git rev-parse --short HEAD`) and the backend (computed once at import time in `main.py`, exposed via `GET /health`'s `version` field) show the running commit on the Settings page — lets you confirm what's actually deployed without SSHing in.
- **Deploy script (`scripts/update.sh`)**: the desktop shortcut launches it via a non-interactive, non-login `bash -c "..."`, which never sources `~/.bashrc` — since node/npm on the Pi are nvm-managed (added to PATH only there), `npm` was invisible in that context even though it resolves fine over SSH (same class of issue previously fixed for the frontend systemd service in commit `e07609a`). `update.sh` now sources `~/.nvm/nvm.sh` explicitly and `die`s with a clear message if `npm` still isn't found, rather than failing silently mid-script under `set -e`. The desktop shortcut's `Exec=` line (generated by `install.sh`) also used to join every step with `;`, so it always printed "Klaar!" (Done) even when `update.sh` aborted early — fixed to use `&&`/`||` so failure is actually visible. Note: `scripts/update.sh` must stay tracked as executable (`100755`) in git, since the desktop shortcut invokes it as a direct path rather than via `bash update.sh` — this repo is edited from a non-Unix dev machine that doesn't preserve the bit by default, so if it's ever un-set, every `git pull` on the Pi will conflict with the locally-required `chmod +x` until re-fixed with `git update-index --chmod=+x`.
- **Cooking mode** (`CookingMode.jsx`, route `/recipes/:id/cook`) fully replaces the old instant "Gekookt!" log — every cook session now goes through a guided flow: `navigator.wakeLock` keeps the screen on (re-requested on `visibilitychange` since the browser auto-releases it when a tab loses visibility), one recipe step per page with Next/Prev, a regex (`/\d+\s*(minuten|minuut|min)/i`) scans each step's text and offers a tappable timer suggestion (countdown driven by `Date.now()` math, not tick-counting, so backgrounding doesn't desync it — ends with a vibration + synthesized Web Audio beep), and a finish screen prompts for a photo before calling `POST /sessions/{id}/finish`.
  - Rating is **deferred** for both users to the existing `ReviewGate`, not shown immediately — `cook_sessions.cooking_mode` (bool) plus `finished_at` (nullable timestamp, the sole in-progress/done indicator) drive this. `pending_reviews` now reads `finished_at IS NOT NULL AND (cooked_by != user OR cooking_mode = 1)`, so the cook sees their own pending review too, but only for sessions started via the new flow — legacy sessions are backfilled `cooking_mode=0` so the migration doesn't retroactively surface old self-review prompts.
  - The person cooking sees a "nog ~X min · klaar rond HH:MM" line in `CookingMode.jsx`; the other user sees the same estimate as an ambient banner (`ActiveSessionBanner.jsx`, polls `GET /sessions/active` every ~15s: "Koken van X in uitvoering — nog Y minuten"). Estimate math lives in `app/timing.py` (`estimate_remaining`): per step it uses the learned `step_durations` EWMA average if there is one, else the authored `steps.wait_time_minutes`, else a flat share of the remaining budget. Budget = the recipe's learned typical duration (median of recent `cook_sessions.active_seconds`, ≥2 samples) when available, else `cook_time*60`, else no estimate. `estimated_remaining_low/high_seconds` bracket it via the learned per-step spread. A running step timer's remaining seconds replace that step's share.
  - Step-time learning (`app/timing.py` + `routers/sessions.py`): each `advance_step`/`finish` logs `now − step_started_at` for the step being left. First observation is the baseline; within `max(2σ, 90s)` (or `max(15%, 90s)` before 4 samples) it folds into the EWMA silently; further off it's held as a pending `step_time_logs` row (`counted=NULL`) surfaced as `pending_step_confirmation` — shown in `CookingMode` as a *non-blocking* card that never covers the current step. `recompute_step_duration` replays the EWMA from the counted raw logs on every write (new sample / confirm / quit-undo) so it stays exact.
  - **While a timer is counting down, stepping through the recipe is a preview, not a move.** `_timer_is_live(row, now)` gates it: `advance_step` with a live timer just bumps `last_activity_at` — it does not move `current_step`, stop the timer, or log a step time. Frontend mirrors this (`CookingMode.jsx`'s `timerRunning` → local `stepIndex` only, an amber "je kijkt vooruit/terug" hint, the timer chip shows which step it belongs to, "Volgende" on the last step is disabled "Timer loopt nog"). When the timer hits 0 the view snaps back to `timerStepIndex`. A wait step (`wait_time_minutes` set) is also never logged unless its timer actually ran — otherwise the elapsed is just "time until the cook clicked past".
- **Side dishes & baking categories**: `recipes.is_side_dish` / `is_baking` (booleans, same pattern as `is_vegetarian`/`is_vegan`) exclude a recipe from weekly suggestions and from being picked as a day's *main* dish (`PUT /plan/{week_start}/{day}` returns 400 otherwise). Side dishes attach to a day via a separate `meal_plan_sides` table (many per day, unlike the single nullable `recipe_id` on `meal_plan`) through a dedicated picker restricted to `is_side_dish` recipes; baking is browse/filter-only with no day-attachment. The grocery list merges side-dish ingredients into the same flat `by_recipe` dict as mains.
- **Advent category**: `recipes.is_advent` (same boolean pattern). Advent recipes are treats by design: they never get a healthiness score or Nutri-Score (`_fetch_recipe` blanks any old score, `POST /recipes/{id}/health-review` returns 400, bulk review and the form auto-review skip them, the detail page hides the Gezondheid block). Like baking they are excluded from suggestions and from the diner slot. Filter `GET /recipes/?advent=true`; JSON import/export flag `advent`.
- **Review/photo editing**: ratings and photos can now be edited/deleted, but only from the owning identity's own device — there's no auth layer anywhere in this app, so this is UI-only gating (`RecipeDetail.jsx` checks `r.user === getUser()` / `photo.uploaded_by === getUser()`), same trust model as everything else. `photos.uploaded_by` is nullable since historical photos predate this column and have no known uploader.
- **Past planner days**: `Planner.jsx` dims any day whose calendar date is before today and hides its edit affordances (lock/clear/pick), but keeps the assigned recipe name visible as a read-only record. `POST /plan/grocery` independently excludes past days' ingredients server-side (`planner.py::_today()`, wrapped for test freezing via monkeypatch).
- **Freezer inventory** (`freezer.py`, `Vriezer.jsx`, route `/vriezer`, not a bottom-nav tab — reached via a button on `Planner.jsx`): tracks THT (houdbaar tot) per frozen batch. The prompt ("nog over voor de vriezer?") fires as a *second phase* of `ReviewGate`'s modal, right after the star rating, for any `is_freezable` recipe — deliberately not at cooking-mode finish, since the *reviewer* (not necessarily the cook) logs it; a manual "+ Voeg toe" on `/vriezer` covers everything else. THT defaults to `frozen_at` + `recipe.freezer_months` (or a global 3 months), always overridable per batch. `portions_remaining` is tracked separately from `portions_total` so a batch can be partially used across several days; hitting 0 deletes the row (`ON DELETE SET NULL` on `meal_plan.freezer_item_id` then detaches any linked day's badge without deleting the day). `planner.py`'s `suggest_week` runs a **separate priority pass** ahead of `_score_recipes` (not blended into it — freezer boosting answers "eat existing leftovers", not "should I cook this again", and bypasses the cooldown penalty entirely) for batches within `FREEZER_BOOST_WINDOW_DAYS = 14` of `expires_at`, rendered as a light-blue ❄️ suggestion chip distinct from the normal green ✨ one.
- **Bottom-sheet modals need `z-[60]`, not `z-50`, or the fixed `Nav` bar swallows clicks near the sheet's bottom edge.** `Nav` is `z-50` and renders *after* `<Routes>` in `App.jsx`, so at equal z-index it wins stacking ties for any `items-end` sheet whose content reaches the bottom of the viewport — `ReviewGate.jsx` already knew this (`z-[100]`), but it's easy to forget for a new one-off modal added to a page. Not catchable by vitest (jsdom doesn't do real hit-testing/`elementFromPoint`) — only shows up as an unresponsive button in a real browser.
- **`GET /plan/{week_start}` returns raw SQLite rows, so `locked` is `0`/`1` (int), not a JS boolean.** `{entry?.locked && <SomeIcon/>}`-style conditional rendering will print a literal `0` in the DOM for an unlocked day (React only suppresses `false`/`null`/`undefined`, not `0`) — wrap in `Boolean(...)` (or use a ternary) at any new render site that branches on `entry.locked`.
- **Recipe printing** has two paths sharing one A4 layout (`components/RecipePrintSheet.jsx` + the `@media print` block in `index.css`). The sheet is portalled to `<body>` next to `#root`, and print CSS hides every other `body` child, so nothing else in the app (Nav, banners, modals) needs print-specific styling. (1) Direct: the printer icon on `RecipeDetail` asks `GET /print/status`; if a printer is configured, `POST /recipes/{id}/print` makes the backend (`app/printing.py`) run headless Chromium on the bare frontend route `/recipes/:id/print` (`--print-to-pdf`, `--virtual-time-budget` so the recipe fetch finishes first) and hands the PDF to CUPS via `lp`. The CUPS queue is set up by `scripts/setup-printer.sh` (driverless IPP Everywhere, `printer-error-policy=retry-current-job`, so jobs sent while the printer is off wait and print when it's back instead of pausing the queue). (2) Fallback: no printer configured, or the Pi job failed and the user taps "Via browser afdrukken" → the sheet is mounted only while printing (unmounted on `afterprint`, so its text never duplicates the page's in tests or screen readers) and `window.print()` opens the browser dialog. `scripts/setup-printer.sh` must stay tracked as `100755`, same as `update.sh`.
- **`GET /dashboard/status`** (added for an external polling dashboard, not used by the frontend itself): flat JSON, no auth — same no-auth trust model as the rest of the app, and the whole thing is already Tailscale-only, so a static-key header would just be theater. `updated_at` uses `datetime.now().astimezone()` (system-local, not hardcoded to a timezone) rather than the naive-UTC `datetime('now')` SQLite default some columns still use (see `cook_sessions.cooked_at`'s schema default) — do not copy that pattern here, it's the exact naive/aware mismatch that has caused bugs before. Numeric fields default to `0`/`""` instead of `null` when nothing's active/planned; `cooking_recipe_image_path` is the one exception — it's `null` unless a cook is active *and* that recipe has a photo, and holds the photo's `/uploads/...` path (same "latest photo across the recipe's cook sessions" rule as `RecipeOut.cover_photo`), served with a real `image/*` Content-Type by the static mount so a polling dashboard can `<img src>` it directly with no auth. `cook_time_remaining_seconds` is read straight from `sessions.active_session`'s `estimated_remaining_seconds` (called directly as a function, bypassing its `Depends` default, rather than duplicating the timer/step-share math) — that field already folds the current step's live timer into the total, so it must **not** be added on top of `active_timer_remaining_seconds` (that field alone is only the current *step's* countdown, not the whole cook's ETA — mixing the two double-counts). "Today" for the planned-recipe lookup reuses `planner._today()`/`_week_start()` via the module object (not a bound import) so the existing test-freezing convention (`monkeypatch.setattr(planner_module, "_today", ...)`) still works.
- **Weight tracker** (`weight.py`, `Gewicht.jsx`, route `/gewicht`, 5th bottom-nav tab): two fixed profiles, no extra login, both visible on one page. A week runs **Sunday..Saturday** (they weigh in on Saturday); `week_start` is stored so `UNIQUE(person, week_start)` enforces one weigh-in per week. A second one in the same week returns 409 with the existing measurement; the page asks `confirm()` and resends with `overwrite: true` (updates the existing row, keeps its id). `api.js`'s `req()` now puts `status` and the raw `detail` on thrown errors so callers can read such structured 409s; string details behave as before. Stats in `compute_stats`: start = first measurement, to-go = current minus goal (≤0 shown as "Doel bereikt"), 4-week pace = (last − first) / weeks over measurements within 28 days of the latest one, trend = least-squares line over the last 56 days. The chart is hand-drawn SVG (no chart library). Date input uses the *local* date (not `toISOString`, which is UTC). Weight input accepts a Dutch comma. `kcal_target` is written by an external Claude skill through `PUT /weight/profiles/{person}/kcal-target`; saving the profile form only re-stamps it when the value actually changed.
- **DB backups before migrations**: `database.backup_db(conn, reason)` copies the whole DB with SQLite's online backup API to `backend/backups/receptapp-<YYYYmmdd-HHMMSS>-<reason>.db` (git-ignored, never auto-deleted). `init_db()` calls it once, before creating the weight tables for the first time. Reuse it for future migrations that alter existing data.

---

## Environment variables

| Variable             | Required | Description                  |
|----------------------|----------|------------------------------|
| `ANTHROPIC_API_KEY`  | Yes      | For URL-based recipe import  |
| `PRINTER_NAME`       | No       | CUPS queue for one-tap printing (written by `scripts/setup-printer.sh`); unset = browser print dialog |
| `FRONTEND_URL`       | No       | Frontend URL as seen from the Pi, for print rendering (default `http://localhost:3001`) |

- **Weekmenu (Claude skill support)**: weeks run **Sunday-Saturday**. The planner is stored in `plan_slots` (date, slot ontbijt/lunch/diner/snack, recipe, portions_michael, portions_rachel, locked, freezer link) + `plan_slot_sides`; the old `meal_plan`/`meal_plan_sides` tables were copied once into the `diner` slot and are left untouched (unused). Suggestions, cooked-meal sync and the dashboard only look at `diner`. Grocery list buys whole batches: ceil(sum of planned portions / recipe.portions) per recipe. Recipes gained `kcal_per_portion`, `protein_per_portion`, `source_url` and `recipe_tags`. `init_db()` calls `backup_db(conn, reason)` (copy to `backend/backups/`) before a migration runs. `POST /import/json/{recept|planning|beoordelingen|voorkeuren}` validates everything first and writes nothing on any error; `GET /export?week=` returns the read-out JSON. Pages used by Claude in Chrome must not use `confirm()`/`alert()`.
