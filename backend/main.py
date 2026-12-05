import asyncio
import logging
import os
import subprocess
import time
from contextlib import asynccontextmanager
from pathlib import Path
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from app.config import UPLOAD_DIR
from app.database import init_db
from app.routers import recipes, sessions, planner, import_recipe, freezer, dashboard, printing, preferences, weekmenu, weight, points, shopping, home, fitness, freezer_plan, cook_plan, beoordelen, opschonen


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


async def _reminder_loop():
    """Every minute: sync the vriezerplan with the planner and send due push
    notifications. The first round runs right after start, which is also how
    reminders missed while the Pi was off (at most 2 hours) still go out."""
    await asyncio.sleep(5)
    while True:
        try:
            await asyncio.to_thread(freezer_plan.tick)
        except Exception:
            logging.getLogger("vriezerplan").exception("Herinneringen controleren mislukt")
        await asyncio.sleep(60 - time.time() % 60 + 1)


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    task = None
    if os.environ.get("RECEPT_SCHEDULER", "aan") != "uit":
        task = asyncio.create_task(_reminder_loop())
    yield
    if task:
        task.cancel()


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
app.include_router(freezer_plan.router)
app.include_router(cook_plan.router)
app.include_router(beoordelen.router)
app.include_router(opschonen.router)


@app.get("/health")
def health():
    return {"status": "ok", "version": GIT_HASH}
