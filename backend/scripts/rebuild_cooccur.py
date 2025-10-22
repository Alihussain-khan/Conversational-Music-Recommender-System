# backend/scripts/rebuild_cooccur.py
import os, sys, sqlite3

DB = os.path.join("backend", "db", "mpd.sqlite")
if len(sys.argv) > 1:
    DB = sys.argv[1]

con = sqlite3.connect(DB)
cur = con.cursor()

print(f"Rebuilding co-occur from {DB}...")

# Pragmas to speed up batch work (OK for a one-off rebuild)
cur.executescript("""
PRAGMA journal_mode=WAL;
PRAGMA synchronous=OFF;
PRAGMA temp_store=MEMORY;
PRAGMA cache_size=-500000;
""")

# Fresh table
cur.executescript("""
DROP TABLE IF EXISTS cooccur;
CREATE TABLE cooccur (
  a TEXT NOT NULL,
  b TEXT NOT NULL,
  c INTEGER NOT NULL,
  PRIMARY KEY (a,b)
);
""")

print("Inserting pair counts (this can take a while)...")
# Count each pair once per playlist:
#  - de-dup tracks per playlist (DISTINCT)
#  - use a<b to avoid double counting (a,b) vs (b,a)
cur.execute("BEGIN;")
cur.execute("""
INSERT INTO cooccur(a,b,c)
SELECT t1.track_id AS a,
       t2.track_id AS b,
       COUNT(*)     AS c
FROM (
  SELECT DISTINCT pid, track_id
  FROM mpd_playlist_tracks
) AS t1
JOIN (
  SELECT DISTINCT pid, track_id
  FROM mpd_playlist_tracks
) AS t2
  ON t1.pid = t2.pid
 AND t1.track_id < t2.track_id
GROUP BY a, b;
""")
con.commit()

print("Creating indices...")
cur.executescript("""
CREATE INDEX IF NOT EXISTS cooccur_a ON cooccur(a);
CREATE INDEX IF NOT EXISTS cooccur_b ON cooccur(b);
""")
con.commit()

rows = cur.execute("SELECT COUNT(*) FROM cooccur;").fetchone()[0]
print(f"✅ Done. cooccur rows: {rows:,}")

con.close()
