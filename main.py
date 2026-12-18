
import sqlite3
from pathlib import Path
from contextlib import closing
from datetime import date
from fastapi import FastAPI, HTTPException

DB_PATH = Path(__file__).resolve().parent / "acc.db"

app = FastAPI(
    title="ACC Reality Check API",
    description="ACC basketball statistics using ESPN and Bart Torvik data.",
    version="1.0"
)


# Helper function: execute SQL and return JSON-ready records
def query(sql, params=()):
    with closing(sqlite3.connect(
        DB_PATH.as_uri() + "?mode=ro", uri=True
    )) as conn:
        conn.row_factory = sqlite3.Row
        return [dict(row) for row in
                conn.execute(sql, params).fetchall()]


# Shared SQL for team summaries
TEAM_SQL = """
WITH latest AS (
    SELECT *
    FROM ratings
    WHERE snapshot_date = (
        SELECT MAX(snapshot_date) FROM ratings
    )
),
team_summary AS (
    SELECT
        t.espn_team_id AS team_id,
        t.espn_name AS team,
        t.torvik_name,
        COUNT(tg.game_id) AS games,
        SUM(tg.win) AS wins,
        COUNT(tg.game_id) - SUM(tg.win) AS losses,
        ROUND(100.0 * AVG(tg.win), 2) AS win_percentage,
        r.record AS torvik_record,
        r.snapshot_date,
        r.rank AS torvik_rank,
        r.adjoe,
        r.adjde,
        r.efficiency_margin,
        r.barthag,
        r.adjt,
        r.sos,
        ROUND(AVG(oppr.barthag), 4)
            AS avg_opponent_barthag,
        SUM(CASE WHEN tg.game_id IS NOT NULL
                 AND oppr.barthag IS NULL
                 THEN 1 ELSE 0 END)
            AS unrated_opponent_games
    FROM teams t
    LEFT JOIN team_games tg
        ON t.espn_team_id = tg.team_id
    LEFT JOIN latest r
        ON t.torvik_name = r.torvik_name
    LEFT JOIN teams opp
        ON tg.opponent_id = opp.espn_team_id
    LEFT JOIN latest oppr
        ON opp.torvik_name = oppr.torvik_name
    WHERE t.is_acc = 1
    GROUP BY t.espn_team_id
)
SELECT *,
    wins || '-' || losses AS record,
    CASE
        WHEN win_percentage >= 75
             AND avg_opponent_barthag < 0.5
            THEN 'Strong record, weaker opponents'
        WHEN win_percentage >= 75
             AND avg_opponent_barthag >= 0.5
            THEN 'Strong record, tougher opponents'
        WHEN efficiency_margin >= 15
            THEN 'Strong adjusted efficiency'
        ELSE 'Mixed performance'
    END AS label
FROM team_summary
"""


# ROUTE 1: All ACC teams
@app.get("/teams")
def list_teams():
    return query(
        TEAM_SQL + " ORDER BY efficiency_margin DESC"
    )


# Helper: find one ACC team
def find_team(name):
    rows = query(
        TEAM_SQL + """
        WHERE LOWER(team) = LOWER(?)
           OR LOWER(torvik_name) = LOWER(?)
           OR team_id = ?
        """,
        (name, name, name)
    )

    if not rows:
        raise HTTPException(
            status_code=404,
            detail=f"Unknown ACC team: {name}"
        )

    return rows[0]


# ROUTE 2: Individual team and last five games
@app.get("/teams/{team}")
def one_team(team: str):

    summary = find_team(team)

    recent_games = query("""
        SELECT
            tg.game_date,
            opp.espn_name AS opponent,
            tg.location,
            tg.points_for,
            tg.points_against,
            tg.margin,
            CASE WHEN tg.win = 1
                 THEN 'W' ELSE 'L'
            END AS result
        FROM team_games tg
        JOIN teams opp
            ON tg.opponent_id = opp.espn_team_id
        JOIN games g
            ON tg.game_id = g.game_id
        WHERE tg.team_id = ?
        ORDER BY tg.game_date DESC,
                 g.start_time_utc DESC,
                 tg.game_id DESC
        LIMIT 5
    """, (summary["team_id"],))

    return {
        "summary": summary,
        "last_five_games": recent_games
    }


# ROUTE 3: Games on a particular Eastern date
@app.get("/games")
def games_on_date(date: date):

    return query("""
        SELECT
            g.game_id,
            g.game_date,
            h.espn_name AS home_team,
            a.espn_name AS away_team,
            g.home_score,
            g.away_score,
            g.neutral_site
        FROM games g
        JOIN teams h
            ON g.home_team_id = h.espn_team_id
        JOIN teams a
            ON g.away_team_id = a.espn_team_id
        WHERE g.game_date = ?
        ORDER BY g.start_time_utc
    """, (date.isoformat(),))


# ROUTE 4: Compare two ACC teams
@app.get("/matchup")
def matchup(a: str, b: str):

    team_a = find_team(a)
    team_b = find_team(b)

    if team_a["team_id"] == team_b["team_id"]:
        raise HTTPException(
            status_code=400,
            detail="Choose two different teams."
        )

    if team_a["barthag"] > team_b["barthag"]:
        favorite = team_a["team"]
    elif team_b["barthag"] > team_a["barthag"]:
        favorite = team_b["team"]
    else:
        favorite = "Tie"

    gap = round(abs(
        team_a["efficiency_margin"] -
        team_b["efficiency_margin"]
    ), 2)

    return {
        "team_a": team_a,
        "team_b": team_b,
        "favorite": favorite,
        "efficiency_margin_gap": gap,
        "prediction_basis": "Higher current Barthag"
    }


# ROUTE 5: ACC player leaders
@app.get("/leaders")
def leaders(stat: str = "points"):

    allowed_stats = {
        "points": "points",
        "rebounds": "rebounds",
        "assists": "assists",
        "steals": "steals",
        "blocks": "blocks"
    }

    if stat not in allowed_stats:
        raise HTTPException(
            status_code=400,
            detail="Choose points, rebounds, assists, steals or blocks."
        )

    column = allowed_stats[stat]

    return query(f"""
        SELECT
            pg.player_id,
            pg.player_name AS player,
            t.espn_name AS team,
            COUNT(*) AS games_played,
            SUM(pg.{column}) AS total,
            ROUND(AVG(pg.{column}), 2) AS per_game
        FROM player_games pg
        JOIN teams t
            ON pg.team_id = t.espn_team_id
        WHERE t.is_acc = 1
        GROUP BY pg.player_id, pg.team_id
        ORDER BY AVG(pg.{column}) DESC,
                 games_played DESC,
                 player ASC
    """)
