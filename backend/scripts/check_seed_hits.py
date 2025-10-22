# backend/scripts/check_seed_hits.py
import sqlite3
from pathlib import Path

DB = Path("backend/db/mpd.sqlite")
PID = "default"

con = sqlite3.connect(DB)
con.row_factory = sqlite3.Row
cur = con.cursor()

seeds = [r["track_id"] for r in cur.execute(
    "SELECT track_id FROM playlist_tracks WHERE pid=? ORDER BY added_at DESC LIMIT 20", (PID,)
)]
print("Active PID:", PID)
print("Seed count:", len(seeds))
print("Seed sample:", seeds[:5])

if not seeds:
    print("No seeds, so no recs.")
    raise SystemExit

ph = ",".join("?"*len(seeds))

# How many cooccur rows touch any seed?
hits = cur.execute(
    f"SELECT COUNT(*) AS c FROM cooccur WHERE a IN ({ph}) OR b IN ({ph})",
    (*seeds, *seeds)
).fetchone()["c"]
print("Cooccur rows touching seeds:", hits)

# How many unique candidate IDs seen next to seeds?
cand = cur.execute(
    f"""
    SELECT COUNT(DISTINCT CASE WHEN a IN ({ph}) THEN b ELSE a END) AS n
    FROM cooccur
    WHERE a IN ({ph}) OR b IN ({ph})
    """,
    (*seeds, *seeds, *seeds, *seeds)
).fetchone()["n"]
print("Distinct neighbors (IDs):", cand)

# Of those neighbors, how many exist in tracks?
have = cur.execute(
    f"""
    WITH neigh(cand_id) AS (
      SELECT CASE WHEN a IN ({ph}) THEN b ELSE a END
      FROM cooccur
      WHERE a IN ({ph}) OR b IN ({ph})
    )
    SELECT
      SUM(CASE WHEN t.track_id IS NOT NULL THEN 1 ELSE 0 END) AS present_in_tracks,
      COUNT(*) AS total_checked
    FROM (SELECT DISTINCT cand_id FROM neigh) n
    LEFT JOIN tracks t ON t.track_id = n.cand_id
    """,
    (*seeds, *seeds, *seeds, *seeds, *seeds, *seeds)
).fetchone()
print("Neighbors present in tracks:", have["present_in_tracks"], "/", have["total_checked"])

con.close()
