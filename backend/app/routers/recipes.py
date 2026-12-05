import asyncio
import logging
from datetime import datetime, timezone
from pathlib import Path
from fastapi import APIRouter, Depends, HTTPException, UploadFile, File
from sqlite3 import Connection
from app.ai import complete_json
from app.config import UPLOAD_DIR
from app.database import get_db
from app.health import grade as health_grade
from app.images import ImageError, download_image, save_upload
from app.models import ImageUrlIn, RecipeIn, RecipeOut
from app.timing import recipe_typical_seconds

router = APIRouter(prefix="/recipes", tags=["recipes"])
logger = logging.getLogger("app.recipes")

HEALTH_SYSTEM = """Je bent een voedingsdeskundige. Beoordeel hoe gezond een recept is als doordeweekse avondmaaltijd.
Weeg mee: aandeel groente/fruit/peulvruchten, volkoren vs. wit meel, mager vs. vet/bewerkt vlees,
bereidingswijze (bakken/stomen vs. frituren), toegevoegde suiker, zout, verzadigd vet (room, boter, kaas),
en de balans van het bord.
Antwoord ALLEEN met JSON in exact deze vorm:
{"score": <geheel getal 0-100, 100 = zeer gezond>, "rationale": "<2-3 zinnen NL: de belangrijkste plus- en minpunten>", "tip": "<1 concrete tip om dit gerecht gezonder te maken>"}
Geen markdown, geen tekst buiten de JSON."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


async def _score_health(recipe: dict) -> dict:
    """Ask Haiku for a 0-100 healthiness score + rationale + tip for one recipe."""
    ingredients = "\n".join(
        f"- {(i['amount'] or '')} {(i['unit'] or '')} {i['name']}".strip()
        for i in recipe["ingredients"]
    ) or "(geen ingrediënten opgegeven)"
    steps = "\n".join(
        f"{n}. {s['description']}" for n, s in enumerate(recipe["steps"], 1)
    ) or "(geen stappen opgegeven)"
    user = (
        f"Recept: {recipe['name']}\n"
        f"Porties: {recipe.get('portions') or 'onbekend'}\n\n"
        f"Ingrediënten:\n{ingredients}\n\n"
        f"Bereiding:\n{steps}"
    )
    data = await complete_json(
        HEALTH_SYSTEM, user,
        context="health-score", max_tokens=1024,
        bad_json_message="AI kon de gezondheid van dit recept niet bepalen — probeer het opnieuw.",
    )
    score = data.get("score")
    if not isinstance(score, (int, float)) or isinstance(score, bool) or not 0 <= score <= 100:
        raise HTTPException(502, "AI gaf een ongeldige gezondheidsscore terug.")
    return {
        "score": int(round(score)),
        "rationale": (data.get("rationale") or "").strip() or None,
        "tip": (data.get("tip") or "").strip() or None,
    }


def _save_health(conn: Connection, recipe_id: int, result: dict) -> None:
    conn.execute(
        "UPDATE recipes SET health_score=?, health_rationale=?, health_tip=?, health_scored_at=? WHERE id=?",
        (result["score"], result["rationale"], result["tip"], _now(), recipe_id),
    )


STANDARD_TAGS = ["ontbijt", "lunch", "diner", "snack", "meeneembaar-magnetron", "meal-prep"]


def normalize_tag(tag: str) -> str:
    return "-".join((tag or "").strip().lower().split())


def save_tags(conn: Connection, recipe_id: int, tags) -> None:
    """Replace a recipe's tags. tags=None leaves them untouched."""
    if tags is None:
        return
    conn.execute("DELETE FROM recipe_tags WHERE recipe_id = ?", (recipe_id,))
    for tag in tags:
        t = normalize_tag(tag)
        if t:
            conn.execute("INSERT OR IGNORE INTO recipe_tags (recipe_id, tag) VALUES (?, ?)", (recipe_id, t))


def recipe_tags(conn: Connection, recipe_id: int) -> list[str]:
    return [r["tag"] for r in conn.execute(
        "SELECT tag FROM recipe_tags WHERE recipe_id = ? ORDER BY id", (recipe_id,)
    ).fetchall()]


@router.get("/tags")
def list_tags(conn: Connection = Depends(get_db)):
    """Standard tags first, then any other tag in use."""
    used = [r["tag"] for r in conn.execute("SELECT DISTINCT tag FROM recipe_tags ORDER BY tag").fetchall()]
    return STANDARD_TAGS + [t for t in used if t not in STANDARD_TAGS]


def _fetch_recipe(conn: Connection, recipe_id: int) -> dict:
    row = conn.execute("SELECT * FROM recipes WHERE id = ?", (recipe_id,)).fetchone()
    if not row:
        raise HTTPException(404, "Recipe not found")
    r = dict(row)
    r["ingredients"] = [dict(i) for i in conn.execute(
        "SELECT * FROM ingredients WHERE recipe_id = ? ORDER BY sort_order", (recipe_id,)
    ).fetchall()]
    r["steps"] = [dict(s) for s in conn.execute(
        "SELECT * FROM steps WHERE recipe_id = ? ORDER BY track, sort_order", (recipe_id,)
    ).fetchall()]
    rating_row = conn.execute(
        "SELECT AVG(r.stars) as avg FROM ratings r JOIN cook_sessions cs ON r.cook_session_id = cs.id WHERE cs.recipe_id = ?",
        (recipe_id,)
    ).fetchone()
    r["avg_rating"] = round(rating_row["avg"], 1) if rating_row["avg"] else None
    last = conn.execute(
        "SELECT cooked_at FROM cook_sessions WHERE recipe_id = ? ORDER BY cooked_at DESC LIMIT 1",
        (recipe_id,)
    ).fetchone()
    r["last_cooked"] = last["cooked_at"] if last else None
    photo = conn.execute(
        """SELECT p.file_path FROM photos p
           JOIN cook_sessions cs ON p.cook_session_id = cs.id
           WHERE cs.recipe_id = ? ORDER BY p.uploaded_at DESC LIMIT 1""",
        (recipe_id,)
    ).fetchone()
    # A real photo of this cook's own dish wins; the imported cover image
    # (image_path) is the fallback until such a photo exists.
    r["cover_photo"] = photo["file_path"] if photo else r.get("image_path")
    if r.get("is_advent"):
        # Advent recipes are treats by design: no score, no Nutri-Score.
        for k in ("health_score", "health_rationale", "health_tip", "health_scored_at"):
            r[k] = None
    r["health_grade"] = health_grade(r.get("health_score"))
    r["typical_cook_seconds"] = recipe_typical_seconds(conn, recipe_id)
    r["tags"] = recipe_tags(conn, recipe_id)
    return r


@router.get("/", response_model=list[RecipeOut])
def list_recipes(
    cuisine: str | None = None,
    vegetarian: bool | None = None,
    vegan: bool | None = None,
    difficulty: str | None = None,
    side_dish: bool | None = None,
    baking: bool | None = None,
    advent: bool | None = None,
    freezable: bool | None = None,
    tag: str | None = None,
    archived: bool = False,
    include_archived: bool = False,
    conn: Connection = Depends(get_db),
):
    # Archived recipes (e.g. old "(uit de vriezer)" stand-ins) are hidden by
    # default; archived=true lists only those, include_archived=true all.
    query = "SELECT id FROM recipes WHERE 1=1"
    params: list = []
    if not include_archived:
        query += " AND archived_at IS NOT NULL" if archived else " AND archived_at IS NULL"
    if tag:
        query += " AND id IN (SELECT recipe_id FROM recipe_tags WHERE tag = ?)"
        params.append(normalize_tag(tag))
    if cuisine:
        query += " AND cuisine_type = ?"
        params.append(cuisine)
    if vegetarian is not None:
        query += " AND is_vegetarian = ?"
        params.append(1 if vegetarian else 0)
    if vegan is not None:
        query += " AND is_vegan = ?"
        params.append(1 if vegan else 0)
    if difficulty:
        query += " AND difficulty = ?"
        params.append(difficulty)
    if side_dish is not None:
        query += " AND is_side_dish = ?"
        params.append(1 if side_dish else 0)
    if baking is not None:
        query += " AND is_baking = ?"
        params.append(1 if baking else 0)
    if advent is not None:
        query += " AND is_advent = ?"
        params.append(1 if advent else 0)
    if freezable is not None:
        query += " AND is_freezable = ?"
        params.append(1 if freezable else 0)
    query += " ORDER BY created_at DESC"
    rows = conn.execute(query, params).fetchall()
    return [_fetch_recipe(conn, row["id"]) for row in rows]


def insert_recipe(conn: Connection, body: RecipeIn) -> int:
    """Insert a recipe with its ingredients, steps and tags (no commit)."""
    cur = conn.execute(
        "INSERT INTO recipes (name, description, cook_time, prep_time, difficulty, cuisine_type, is_vegetarian, is_vegan, is_side_dish, is_baking, is_advent, portions, is_freezable, freezer_months, image_path, kcal_per_portion, protein_per_portion, source_url) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (body.name, body.description, body.cook_time, body.prep_time, body.difficulty, body.cuisine_type, int(body.is_vegetarian), int(body.is_vegan), int(body.is_side_dish), int(body.is_baking), int(body.is_advent), body.portions, int(body.is_freezable), body.freezer_months, body.image_path, body.kcal_per_portion, body.protein_per_portion, body.source_url)
    )
    recipe_id = cur.lastrowid
    for ing in body.ingredients:
        conn.execute(
            "INSERT INTO ingredients (recipe_id, name, amount, unit, sort_order) VALUES (?,?,?,?,?)",
            (recipe_id, ing.name, ing.amount, ing.unit, ing.sort_order)
        )
    for step in body.steps:
        conn.execute(
            "INSERT INTO steps (recipe_id, sort_order, description, wait_time_minutes, track) VALUES (?,?,?,?,?)",
            (recipe_id, step.sort_order, step.description, step.wait_time_minutes, step.track.value)
        )
    save_tags(conn, recipe_id, body.tags)
    return recipe_id


@router.post("/", response_model=RecipeOut, status_code=201)
def create_recipe(body: RecipeIn, conn: Connection = Depends(get_db)):
    recipe_id = insert_recipe(conn, body)
    conn.commit()
    return _fetch_recipe(conn, recipe_id)


@router.post("/image")
async def upload_recipe_image(file: UploadFile = File(...)):
    """Store an uploaded (or camera-captured) image and return its "/uploads/..."
    path — the form holds that string and persists it on create/update, exactly
    like an imported cover image."""
    try:
        return {"image_path": await save_upload(await file.read(), file.content_type, file.filename)}
    except ImageError as e:
        raise HTTPException(400, str(e))


@router.post("/image-from-url")
async def recipe_image_from_url(body: ImageUrlIn):
    """Download an image from a user-pasted URL into UPLOAD_DIR and return its
    "/uploads/..." path."""
    path = await download_image(body.url.strip())
    if path is None:
        raise HTTPException(400, "Kon geen afbeelding ophalen van deze URL.")
    return {"image_path": path}


@router.get("/{recipe_id}", response_model=RecipeOut)
def get_recipe(recipe_id: int, conn: Connection = Depends(get_db)):
    return _fetch_recipe(conn, recipe_id)


@router.put("/{recipe_id}", response_model=RecipeOut)
def update_recipe(recipe_id: int, body: RecipeIn, conn: Connection = Depends(get_db)):
    existing = _fetch_recipe(conn, recipe_id)
    conn.execute(
        "UPDATE recipes SET name=?, description=?, cook_time=?, prep_time=?, difficulty=?, cuisine_type=?, is_vegetarian=?, is_vegan=?, is_side_dish=?, is_baking=?, is_advent=?, portions=?, is_freezable=?, freezer_months=?, image_path=?, kcal_per_portion=?, protein_per_portion=?, source_url=? WHERE id=?",
        (body.name, body.description, body.cook_time, body.prep_time, body.difficulty, body.cuisine_type, int(body.is_vegetarian), int(body.is_vegan), int(body.is_side_dish), int(body.is_baking), int(body.is_advent), body.portions, int(body.is_freezable), body.freezer_months, body.image_path, body.kcal_per_portion, body.protein_per_portion, body.source_url, recipe_id)
    )
    save_tags(conn, recipe_id, body.tags)
    # A replaced or removed cover image leaves its file orphaned on disk —
    # clean it up, same as delete_photo does (only our own /uploads files).
    old_image = existing.get("image_path")
    if old_image and old_image != body.image_path and old_image.startswith("/uploads/"):
        (UPLOAD_DIR / Path(old_image).name).unlink(missing_ok=True)
    conn.execute("DELETE FROM ingredients WHERE recipe_id = ?", (recipe_id,))
    conn.execute("DELETE FROM steps WHERE recipe_id = ?", (recipe_id,))
    for ing in body.ingredients:
        conn.execute(
            "INSERT INTO ingredients (recipe_id, name, amount, unit, sort_order) VALUES (?,?,?,?,?)",
            (recipe_id, ing.name, ing.amount, ing.unit, ing.sort_order)
        )
    for step in body.steps:
        conn.execute(
            "INSERT INTO steps (recipe_id, sort_order, description, wait_time_minutes, track) VALUES (?,?,?,?,?)",
            (recipe_id, step.sort_order, step.description, step.wait_time_minutes, step.track.value)
        )
    conn.commit()
    return _fetch_recipe(conn, recipe_id)


@router.delete("/{recipe_id}", status_code=204)
def delete_recipe(recipe_id: int, conn: Connection = Depends(get_db)):
    recipe = _fetch_recipe(conn, recipe_id)
    photo_rows = conn.execute(
        """SELECT p.file_path FROM photos p
           JOIN cook_sessions cs ON p.cook_session_id = cs.id
           WHERE cs.recipe_id = ?""",
        (recipe_id,)
    ).fetchall()
    conn.execute("DELETE FROM recipes WHERE id = ?", (recipe_id,))
    conn.commit()
    # photos cascade-delete at the DB level, but the actual files on disk don't
    # get removed automatically — clean those up now that the rows are gone.
    for row in photo_rows:
        (UPLOAD_DIR / Path(row["file_path"]).name).unlink(missing_ok=True)
    image_path = recipe.get("image_path")
    if image_path and image_path.startswith("/uploads/"):
        (UPLOAD_DIR / Path(image_path).name).unlink(missing_ok=True)


@router.post("/{recipe_id}/archive", response_model=RecipeOut)
def archive_recipe(recipe_id: int, conn: Connection = Depends(get_db)):
    """Hide a recipe from lists, pickers and suggestions. Ratings, history,
    planned slots and freezer links stay."""
    _fetch_recipe(conn, recipe_id)
    conn.execute("UPDATE recipes SET archived_at = COALESCE(archived_at, ?) WHERE id = ?", (_now(), recipe_id))
    conn.commit()
    return _fetch_recipe(conn, recipe_id)


@router.post("/{recipe_id}/unarchive", response_model=RecipeOut)
def unarchive_recipe(recipe_id: int, conn: Connection = Depends(get_db)):
    _fetch_recipe(conn, recipe_id)
    conn.execute("UPDATE recipes SET archived_at = NULL WHERE id = ?", (recipe_id,))
    conn.commit()
    return _fetch_recipe(conn, recipe_id)


@router.post("/health-review/bulk")
async def health_review_bulk(conn: Connection = Depends(get_db)):
    """Score every recipe that has no healthiness score yet, 5 at a time."""
    ids = [row["id"] for row in conn.execute(
        "SELECT id FROM recipes WHERE health_score IS NULL AND is_advent = 0 ORDER BY id"
    ).fetchall()]
    scored = failed = 0
    for start in range(0, len(ids), 5):
        chunk = ids[start:start + 5]
        recipes = [_fetch_recipe(conn, rid) for rid in chunk]
        results = await asyncio.gather(
            *(_score_health(r) for r in recipes), return_exceptions=True
        )
        for rid, result in zip(chunk, results):
            if isinstance(result, Exception):
                failed += 1
                logger.warning("bulk health-review failed for recipe %s: %s", rid, result)
                continue
            _save_health(conn, rid, result)
            scored += 1
        conn.commit()
    return {"scored": scored, "failed": failed, "total": len(ids)}


@router.post("/{recipe_id}/health-review", response_model=RecipeOut)
async def health_review(recipe_id: int, conn: Connection = Depends(get_db)):
    """(Re)score one recipe's healthiness via Haiku."""
    recipe = _fetch_recipe(conn, recipe_id)
    if recipe.get("is_advent"):
        raise HTTPException(400, "Advent-recepten krijgen geen Nutri-Score.")
    _save_health(conn, recipe_id, await _score_health(recipe))
    conn.commit()
    return _fetch_recipe(conn, recipe_id)
