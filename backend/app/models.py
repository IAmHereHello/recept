from pydantic import BaseModel, Field, field_validator
from typing import Optional, List
from enum import Enum


class Difficulty(str, Enum):
    easy = "easy"
    medium = "medium"
    hard = "hard"


class Day(str, Enum):
    mon = "mon"
    tue = "tue"
    wed = "wed"
    thu = "thu"
    fri = "fri"
    sat = "sat"
    sun = "sun"


class User(str, Enum):
    michael = "michael"
    rachel = "rachel"


class IngredientIn(BaseModel):
    name: str
    amount: Optional[str] = None
    unit: Optional[str] = None
    sort_order: int = 0


class StepTrack(str, Enum):
    main = "main"
    meanwhile = "meanwhile"


class StepIn(BaseModel):
    sort_order: int
    description: str
    wait_time_minutes: Optional[int] = None
    track: StepTrack = StepTrack.main


class RecipeIn(BaseModel):
    name: str
    description: Optional[str] = None
    cook_time: Optional[int] = None  # total time, start to table (minutes)
    prep_time: Optional[int] = None  # hands-on time only, no waiting/oven (minutes)
    difficulty: Optional[Difficulty] = None
    cuisine_type: Optional[str] = None
    is_vegetarian: bool = False
    is_vegan: bool = False
    is_side_dish: bool = False
    is_baking: bool = False
    # Advent recipes have no healthiness score / Nutri-Score at all.
    is_advent: bool = False
    portions: Optional[int] = None
    is_freezable: bool = True
    freezer_months: Optional[int] = None
    # "/uploads/<uuid>.<ext>" cover image, currently only populated by the URL
    # importer. A real cook-session photo overrides this in RecipeOut.cover_photo.
    image_path: Optional[str] = None
    kcal_per_portion: Optional[float] = Field(None, ge=0)
    protein_per_portion: Optional[float] = Field(None, ge=0)
    source_url: Optional[str] = None
    # None = leave the recipe's tags as they are (on update); a list replaces them.
    tags: Optional[List[str]] = None
    ingredients: List[IngredientIn] = []
    steps: List[StepIn] = []


class RecipeOut(RecipeIn):
    id: int
    tags: List[str] = []
    created_at: str
    avg_rating: Optional[float] = None
    last_cooked: Optional[str] = None
    cover_photo: Optional[str] = None
    # Median wall-clock duration of recent finished cooking-mode sessions
    # (>= 2 samples), or None. A learned "this really takes us ~X" that the
    # planner/estimate prefer over the authored cook_time when available.
    typical_cook_seconds: Optional[int] = None
    health_score: Optional[int] = None
    health_grade: Optional[str] = None
    health_rationale: Optional[str] = None
    health_tip: Optional[str] = None
    health_scored_at: Optional[str] = None
    archived_at: Optional[str] = None


class CookSessionIn(BaseModel):
    recipe_id: int
    cooked_at: Optional[str] = None
    notes: Optional[str] = None
    cooked_by: Optional[User] = None
    cooking_mode: bool = False


class PhotoOut(BaseModel):
    id: int
    file_path: str
    uploaded_by: Optional[User] = None


class PendingStepConfirmationOut(BaseModel):
    log_id: int
    track: StepTrack
    sort_order: int
    seconds: int
    # Nullable: another session quitting can withdraw the last sample and
    # delete the step_durations row while this confirmation is still pending.
    avg_seconds: Optional[float] = None


class PlanConflictOut(BaseModel):
    week_start: str
    day: str
    existing_recipe_id: int
    existing_recipe_name: Optional[str] = None
    cooked_recipe_id: int
    cooked_recipe_name: Optional[str] = None


class CookSessionOut(BaseModel):
    id: int
    recipe_id: int
    cooked_at: str
    notes: Optional[str]
    cooked_by: Optional[User] = None
    cooking_mode: bool
    current_step: int
    finished_at: Optional[str] = None
    timer_seconds: Optional[int] = None
    timer_started_at: Optional[str] = None
    is_stale: bool = False
    group_id: Optional[int] = None
    pending_step_confirmation: Optional[PendingStepConfirmationOut] = None
    # Whole-cook time-remaining estimate (only while in progress). low/high
    # bracket it using the learned per-step spread.
    estimated_remaining_seconds: Optional[int] = None
    estimated_remaining_low_seconds: Optional[int] = None
    estimated_remaining_high_seconds: Optional[int] = None
    ratings: List[dict] = []
    photos: List[PhotoOut] = []
    # Set only by /finish and /log when the cooked meal's day already held a
    # different, unlocked meal — the client asks the user before overwriting.
    plan_conflict: Optional[PlanConflictOut] = None


class StepAdvanceIn(BaseModel):
    step_index: int


class TimerStartIn(BaseModel):
    seconds: int


class ActiveSessionOut(BaseModel):
    session_id: int
    recipe_id: int
    recipe_name: str
    cooked_by: User
    current_step: int
    total_steps: int
    active_timer_remaining_seconds: Optional[int] = None
    estimated_remaining_seconds: Optional[int] = None
    estimated_remaining_low_seconds: Optional[int] = None
    estimated_remaining_high_seconds: Optional[int] = None
    is_stale: bool = False
    group_id: Optional[int] = None


class SessionGroupCreateIn(BaseModel):
    recipe_ids: List[int] = Field(..., min_length=2, max_length=2)
    cooked_by: Optional[User] = None


class SessionGroupOut(BaseModel):
    group_id: int
    sessions: List[CookSessionOut]


class StepTimeConfirmIn(BaseModel):
    counted: bool


class GroupSessionOut(BaseModel):
    session_id: int
    recipe_id: int
    recipe_name: str
    finished_at: Optional[str] = None


class PendingReviewOut(BaseModel):
    id: int
    recipe_id: int
    recipe_name: str
    cooked_at: str
    is_freezable: bool
    portions: Optional[int] = None
    request_id: Optional[int] = None
    eet_datum: Optional[str] = None
    eet_vak: Optional[str] = None
    eetmoment: Optional[str] = None
    kookplan: bool = False


class RatingIn(BaseModel):
    user: User
    stars: float = Field(..., ge=1, le=5)

    @field_validator("stars")
    @classmethod
    def stars_must_be_half_step(cls, v: float) -> float:
        if (v * 2) % 1 != 0:
            raise ValueError("stars must be in increments of 0.5")
        return v


class Slot(str, Enum):
    ontbijt = "ontbijt"
    lunch = "lunch"
    diner = "diner"
    snack = "snack"


class PlanSlotIn(BaseModel):
    # recipe_id may be None with a freezer_item_id: a freezer stock dish
    # without a recipe. With only a freezer_item_id, the item's recipe is used.
    recipe_id: Optional[int] = None
    portions_michael: float = Field(1, ge=0, le=20)
    portions_rachel: float = Field(1, ge=0, le=20)
    locked: bool = False
    freezer_item_id: Optional[int] = None


class PreferenceKind(str, Enum):
    niet_eten = "niet_eten"
    geleerd = "geleerd"


class PreferenceWho(str, Enum):
    michael = "michael"
    rachel = "rachel"
    beiden = "beiden"


class PreferenceIn(BaseModel):
    kind: PreferenceKind
    text: str = Field(..., min_length=1)
    who: Optional[PreferenceWho] = None
    noted_on: Optional[str] = None  # ISO date; defaults to today


class SuggestIn(BaseModel):
    # Recipes the user has already seen and rejected this planning round — the
    # "andere suggesties" / per-day 🔄 re-roll passes these so the next pick is
    # genuinely different instead of the same deterministic top scorer.
    exclude_recipe_ids: List[int] = []


class SideDishIn(BaseModel):
    recipe_id: int


class LogMealIn(BaseModel):
    recipe_id: int
    cooked_at: str  # ISO date or datetime — the day the meal was eaten
    cooked_by: Optional[User] = None


class ImportUrlRequest(BaseModel):
    url: str


class ImageUrlIn(BaseModel):
    url: str


class GroceryRequest(BaseModel):
    week_start: str


class FreezerItemIn(BaseModel):
    recipe_id: int
    cook_session_id: Optional[int] = None
    portions_total: float = Field(..., gt=0)
    frozen_at: Optional[str] = None
    expires_at: Optional[str] = None
    added_by: Optional[User] = None


class FreezerItemOut(BaseModel):
    id: int
    # Items without a recipe (stock added by hand) have recipe_id None; then
    # recipe_name is the item's own name, so old clients keep showing a name.
    recipe_id: Optional[int] = None
    recipe_name: str
    cook_session_id: Optional[int] = None
    portions_total: float
    portions_remaining: float
    frozen_at: str
    expires_at: str
    added_by: Optional[User] = None
    created_at: str
    kind: str = "gerecht"
    name: Optional[str] = None
    unit: str = "portie"
    kcal_per_portion: Optional[float] = None
    protein_per_portion: Optional[float] = None
    estimated: bool = False
    catalog_id: Optional[int] = None
    auto_use: bool = True
    note: Optional[str] = None


class FreezerConsumeIn(BaseModel):
    portions: float = Field(..., gt=0)


class FreezerExpiresIn(BaseModel):
    expires_at: str


class DashboardStatusOut(BaseModel):
    cooking_active: bool
    cooking_recipe_id: int = 0
    cooking_recipe_name: str = ""
    # URL path (served by the /uploads static mount, no auth) to the raw image
    # bytes of the recipe being cooked. Only set while cooking_active is true and
    # that recipe actually has a photo; null otherwise.
    cooking_recipe_image_path: Optional[str] = None
    cook_time_remaining_seconds: int = 0
    planned_today_recipe_id: int = 0
    planned_today_recipe_name: str = ""
    updated_at: str


class Sex(str, Enum):
    man = "man"
    vrouw = "vrouw"


class ActivityLevel(str, Enum):
    zittend = "zittend"
    licht_actief = "licht_actief"
    matig_actief = "matig_actief"
    zeer_actief = "zeer_actief"


# Weights outside this range are rejected as typos (e.g. 7.5 or 750 for 75.0).
WEIGHT_MIN_KG = 30
WEIGHT_MAX_KG = 300


class WeightProfileIn(BaseModel):
    height_cm: Optional[int] = Field(None, ge=100, le=250)
    birth_year: Optional[int] = Field(None, ge=1900, le=2100)
    sex: Optional[Sex] = None
    activity_level: Optional[ActivityLevel] = None
    goal_weight_kg: Optional[float] = Field(None, ge=WEIGHT_MIN_KG, le=WEIGHT_MAX_KG)
    kcal_target: Optional[int] = Field(None, ge=800, le=6000)

    @field_validator("goal_weight_kg")
    @classmethod
    def one_decimal(cls, v):
        return None if v is None else round(v, 1)


class KcalTargetIn(BaseModel):
    kcal_target: int = Field(..., ge=800, le=6000)
    # Optional short explanation shown on the Gewicht page, e.g. why it changed.
    note: Optional[str] = Field(None, max_length=500)


class WeightMeasurementIn(BaseModel):
    # ISO date (YYYY-MM-DD); omitted = today. Past dates allowed for a
    # forgotten weigh-in, future dates are rejected by the router.
    measured_on: Optional[str] = None
    weight_kg: float = Field(..., ge=WEIGHT_MIN_KG, le=WEIGHT_MAX_KG)
    # Must be true to replace an existing measurement in the same week
    # (Sunday..Saturday); without it the router answers 409 + the existing one.
    overwrite: bool = False

    @field_validator("weight_kg")
    @classmethod
    def one_decimal(cls, v):
        return round(v, 1)


# ---------------------------------------------------------------- points

class PointEntryIn(BaseModel):
    person: User
    activity_id: int
    # ISO date (YYYY-MM-DD); omitted = today. Future dates are rejected.
    date: Optional[str] = None
    note: Optional[str] = Field(None, max_length=500)
    # Required when the activity asks for it (Bruiloft-taak afgerond).
    description: Optional[str] = Field(None, max_length=200)


class PointActivityIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=80)
    points: int = Field(..., ge=0, le=1000)
    is_sport: bool = False
    requires_description: bool = False
    active: bool = True


class PointRulesIn(BaseModel):
    weigh_points: int = Field(..., ge=0, le=1000)
    weekmenu_points_per_day: int = Field(..., ge=0, le=1000)
    weekbonus_points: int = Field(..., ge=0, le=1000)
    weekbonus_min_sport: int = Field(..., ge=1, le=14)
    streak_weeks: int = Field(..., ge=1, le=52)
    streak_points: int = Field(..., ge=0, le=1000)
    streak_min_sport: int = Field(..., ge=1, le=14)


class MilestoneIn(BaseModel):
    points: int = Field(..., ge=1, le=1_000_000)
    reward: Optional[str] = Field(None, max_length=200)


class MilestoneDoneIn(BaseModel):
    done: bool
    # Date it was done; omitted = today.
    date: Optional[str] = None


class MilestoneSeenIn(BaseModel):
    # Who dismissed the celebration; omitted = both.
    person: Optional[User] = None
