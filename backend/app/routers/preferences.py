from datetime import date
from sqlite3 import Connection
from fastapi import APIRouter, Depends, HTTPException
from app.database import get_db
from app.models import PreferenceIn

router = APIRouter(prefix="/preferences", tags=["preferences"])


def list_preferences(conn: Connection) -> dict:
    rows = conn.execute(
        "SELECT id, kind, text, who, noted_on, created_at FROM preferences ORDER BY noted_on, id"
    ).fetchall()
    out = {"niet_eten": [], "geleerd": []}
    for r in rows:
        out[r["kind"]].append(dict(r))
    return out


def add_preference(conn: Connection, body: PreferenceIn) -> int:
    noted_on = body.noted_on or date.today().isoformat()
    try:
        date.fromisoformat(noted_on)
    except ValueError:
        raise HTTPException(400, f"Ongeldige datum: {noted_on!r} (gebruik JJJJ-MM-DD)")
    cur = conn.execute(
        "INSERT INTO preferences (kind, text, who, noted_on) VALUES (?,?,?,?)",
        (body.kind.value, body.text.strip(), body.who.value if body.who else None, noted_on),
    )
    return cur.lastrowid


@router.get("/")
def get_preferences(conn: Connection = Depends(get_db)):
    return list_preferences(conn)


@router.post("/", status_code=201)
def create_preference(body: PreferenceIn, conn: Connection = Depends(get_db)):
    pid = add_preference(conn, body)
    conn.commit()
    return dict(conn.execute("SELECT * FROM preferences WHERE id = ?", (pid,)).fetchone())


@router.put("/{pref_id}")
def update_preference(pref_id: int, body: PreferenceIn, conn: Connection = Depends(get_db)):
    existing = conn.execute("SELECT * FROM preferences WHERE id = ?", (pref_id,)).fetchone()
    if not existing:
        raise HTTPException(404, "Voorkeur niet gevonden")
    conn.execute(
        "UPDATE preferences SET kind=?, text=?, who=?, noted_on=? WHERE id=?",
        (body.kind.value, body.text.strip(), body.who.value if body.who else None,
         body.noted_on or existing["noted_on"], pref_id),
    )
    conn.commit()
    return dict(conn.execute("SELECT * FROM preferences WHERE id = ?", (pref_id,)).fetchone())


@router.delete("/{pref_id}", status_code=204)
def delete_preference(pref_id: int, conn: Connection = Depends(get_db)):
    conn.execute("DELETE FROM preferences WHERE id = ?", (pref_id,))
    conn.commit()
