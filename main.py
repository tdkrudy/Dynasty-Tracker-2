import base64, json, os, sqlite3
from fastapi import FastAPI, UploadFile, File, Form
from fastapi.responses import HTMLResponse
from typing import List
import anthropic

app = FastAPI()
client = anthropic.Anthropic()
DB = "dynasty.db"
MODEL = "claude-sonnet-4-5"

def db():
    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    return con

def init():
    con = db()
    con.executescript("""
    CREATE TABLE IF NOT EXISTS games (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        season TEXT, week TEXT, opponent TEXT
    );
    CREATE TABLE IF NOT EXISTS team_stats (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        game_id INTEGER, team TEXT, stat TEXT, value REAL
    );
    CREATE TABLE IF NOT EXISTS player_stats (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        game_id INTEGER, team TEXT, player TEXT,
        category TEXT, stat TEXT, value REAL
    );
    CREATE TABLE IF NOT EXISTS weights (
        stat TEXT PRIMARY KEY, points REAL
    );
    """)
    defaults = {
        "pass_yards": 0.04, "pass_td": 4, "interceptions": -2,
        "rush_yards": 0.1, "rush_td": 6,
        "rec_yards": 0.1, "rec_td": 6, "receptions": 0.5,
        "tackles": 1, "sacks": 4, "def_int": 6, "forced_fumbles": 3,
    }
    for k, v in defaults.items():
        con.execute("INSERT OR IGNORE INTO weights VALUES (?,?)", (k, v))
    con.commit()
    con.close()

init()

PROMPT = """This is a College Football box score screenshot.
Extract EVERYTHING visible. Return only JSON, no other text, shaped like:
{"team_stats": [{"team": "...", "stat": "...", "value": 0}],
 "player_stats": [{"team": "...", "player": "...", "category": "passing|rushing|receiving|defense|kicking|other", "stat": "...", "value": 0}]}
Use these stat names where they apply: pass_yards, pass_td, interceptions,
rush_yards, rush_td, rec_yards, rec_td, receptions, tackles, sacks,
def_int, forced_fumbles. Any other stat gets a short snake_case name.
Values must be numbers."""

def read_image(data: bytes, media_type: str):
    msg = client.messages.create(
        model=MODEL, max_tokens=4000,
        messages=[{"role": "user", "content": [
            {"type": "image", "source": {"type": "base64",
             "media_type": media_type,
             "data": base64.b64encode(data).decode()}},
            {"type": "text", "text": PROMPT}]}])
    text = msg.content[0].text.strip()
    text = text.removeprefix("```json").removeprefix("```").removesuffix("```")
    return json.loads(text)

@app.post("/upload")
async def upload(season: str = Form(...), week: str = Form(...),
                 opponent: str = Form(...),
                 files: List[UploadFile] = File(...)):
    con = db()
    cur = con.execute("INSERT INTO games (season, week, opponent) VALUES (?,?,?)",
                      (season, week, opponent))
    gid = cur.lastrowid
    for f in files:
        parsed = read_image(await f.read(), f.content_type or "image/png")
        for t in parsed.get("team_stats", []):
            con.execute("INSERT INTO team_stats (game_id, team, stat, value) VALUES (?,?,?,?)",
                        (gid, t["team"], t["stat"], t["value"]))
        for p in parsed.get("player_stats", []):
            con.execute("INSERT INTO player_stats (game_id, team, player, category, stat, value) VALUES (?,?,?,?,?,?)",
                        (gid, p["team"], p["player"], p["category"], p["stat"], p["value"]))
    con.commit()
    con.close()
    return {"ok": True, "game_id": gid}

@app.get("/games")
def games():
    con = db()
    rows = [dict(r) for r in con.execute("SELECT * FROM games ORDER BY season, week")]
    con.close()
    return rows

@app.get("/season/{season}")
def season_totals(season: str):
    con = db()
    rows = con.execute("""
        SELECT p.player, p.stat, SUM(p.value) AS total
        FROM player_stats p JOIN games g ON g.id = p.game_id
        WHERE g.season = ? GROUP BY p.player, p.stat
        ORDER BY p.player""", (season,))
    out = [dict(r) for r in rows]
    con.close()
    return out

@app.get("/weights")
def get_weights():
    con = db()
    out = {r["stat"]: r["points"] for r in con.execute("SELECT * FROM weights")}
    con.close()
    return out

@app.post("/weights")
def set_weights(w: dict):
    con = db()
    for k, v in w.items():
        con.execute("INSERT OR REPLACE INTO weights VALUES (?,?)", (k, float(v)))
    con.commit()
    con.close()
    return {"ok": True}

@app.get("/rankings")
def rankings():
    con = db()
    rows = con.execute("""
        SELECT p.player, SUM(p.value * w.points) AS score
        FROM player_stats p JOIN weights w ON w.stat = p.stat
        GROUP BY p.player ORDER BY score DESC""")
    out = [{"player": r["player"], "score": round(r["score"], 1)} for r in rows]
    con.close()
    return out

@app.get("/", response_class=HTMLResponse)
def home():
    return open("index.html").read()
