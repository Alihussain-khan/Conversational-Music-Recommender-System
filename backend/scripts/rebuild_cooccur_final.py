import sqlite3, os, sys, time

DB = os.path.join("backend", "db", "mpd.sqlite")
BATCH = 1000   # small batch size = safer on 16 GB RAM

if len(sys.argv) > 1:
    DB = sys.argv[1]
if len(sys.argv) > 2:
    BATCH = int(sys.argv[2])

# --- cleanup possible locks ---
for ext in (".sqlite-wal", ".sqlite-shm"):
    try:
        os.remove(DB.replace(".sqlite", ext))
    except FileNotFoundError:
        pass

# --- connect in autocommit mode ---
con = sqlite3.connect(DB, isolation_level=None)
cur = con.cursor()

cur.executescript("""
PRAGMA journal_mode=DELETE;
PRAGMA synchronous=OFF;
PRAGMA temp_store=FILE;
PRAGMA cache_size=10000;
""")

print(f"Rebuilding co-occur from {DB} in batches of {BATCH} playlists...")

# --- reset cooccur table ---
cur.executescript("""
DROP TABLE IF EXISTS cooccur;
CREATE TABLE cooccur (
  a TEXT NOT NULL,
  b TEXT NOT NULL,
  c INTEGER NOT NULL,
  PRIMARY KEY (a,b)
);
""")

# --- count playlists ---
total = cur.execute("SELECT COUNT(*) FROM mpd_playlists").fetchone()[0]
print(f"Total playlists: {total:,}")

# --- cursor for playlist ids ---
cur2 = con.cursor()
cur2.execute("SELECT pid FROM mpd_playlists ORDER BY pid")

processed = 0
batch = 0

while True:
    rows = cur2.fetchmany(BATCH)
    if not rows:
        break
    pids = [r[0] for r in rows]
    batch += 1

    cur.execute("CREATE TEMP TABLE IF NOT EXISTS tmp_pid(pid INTEGER PRIMARY KEY);")
    cur.execute("DELETE FROM tmp_pid;")
    cur.executemany("INSERT INTO tmp_pid(pid) VALUES (?)", [(p,) for p in pids])

    cur.execute("CREATE TEMP TABLE IF NOT EXISTS tmp_pairs(a TEXT,b TEXT,c INTEGER,PRIMARY KEY(a,b));")
    cur.execute("DELETE FROM tmp_pairs;")

    # collect all unique pairs in this batch
    cur.execute("""
      INSERT INTO tmp_pairs(a,b,c)
      SELECT t1.track_id, t2.track_id, COUNT(*)
      FROM (
        SELECT DISTINCT pid, track_id FROM mpd_playlist_tracks
        WHERE pid IN (SELECT pid FROM tmp_pid)
      ) t1
      JOIN (
        SELECT DISTINCT pid, track_id FROM mpd_playlist_tracks
        WHERE pid IN (SELECT pid FROM tmp_pid)
      ) t2
        ON t1.pid=t2.pid AND t1.track_id<t2.track_id
      GROUP BY t1.track_id,t2.track_id;
    """)

    # merge into main cooccur
    cur.execute("BEGIN IMMEDIATE;")
    cur.execute("""
      INSERT OR IGNORE INTO cooccur(a,b,c)
      SELECT a,b,0 FROM tmp_pairs;
    """)
    cur.execute("""
      UPDATE cooccur
         SET c = c + (
           SELECT tp.c FROM tmp_pairs tp
           WHERE tp.a=cooccur.a AND tp.b=cooccur.b
         )
       WHERE EXISTS (SELECT 1 FROM tmp_pairs tp WHERE tp.a=cooccur.a AND tp.b=cooccur.b);
    """)
    con.commit()

    processed += len(pids)
    pct = processed / total * 100
    print(f"Batch {batch:>4}: +{len(pids):,} playlists | {processed:,}/{total:,} ({pct:.1f}%)")
    time.sleep(0.05)

print("Creating indices…")
cur.executescript("""
CREATE INDEX IF NOT EXISTS cooccur_a ON cooccur(a);
CREATE INDEX IF NOT EXISTS cooccur_b ON cooccur(b);
ANALYZE;
""")
con.commit()
con.close()
print("✅ Done.")
