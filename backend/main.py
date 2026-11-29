import subprocess
from contextlib import asynccontextmanager
from pathlib import Path
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from app.config import UPLOAD_DIR
from app.database import init_db
from app.routers import recipes, sessions, planner, import_recipe, freezer, dashboard, printing, preferences, weekmenu, weight, points, shopping, home, fitness


def _get_git_hash() -> str:
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=Path(__file__).parent,
            stderr=subprocess.DEVNULL,
        ).decode().strip()
    except Exception:
        return "unknown"


GIT_HASH = _get_git_hash()


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    yield


app = FastAPI(title="ReceptApp", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

app.mount("/uploads", StaticFiles(directory=UPLOAD_DIR), name="uploads")

app.include_router(recipes.router)
app.include_router(sessions.router)
app.include_router(planner.router)
app.include_router(import_recipe.router)
app.include_router(freezer.router)
app.include_router(dashboard.router)
app.include_router(printing.router)
app.include_router(preferences.router)
app.include_router(weekmenu.router)
app.include_router(weight.router)
app.include_router(points.router)
app.include_router(shopping.router)
app.include_router(home.router)
app.include_router(fitness.router)


@app.get("/health")
def health():
    return {"status": "ok", "version": GIT_HASH}
