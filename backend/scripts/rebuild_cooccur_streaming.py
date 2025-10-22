# backend/scripts/rebuild_cooccur_streaming.py
# Streaming, sharded co-occurrence rebuild (constant RAM)

import os, sqlite3, itertools, zlib, sys
from contextlib import closing

# --- CONFIG ---
DB_PATH = os.path.join("backend", "db", "mpd.sqlite")
CO_TABLE = "cooccur"              # target table name in main DB
TRACKS_TABLE = "tracks"           # table with (playlist_id, track_id)
BATCH_PLAYLISTS = 200             # how many playlists to process before printing progress
UPSERT_CHUNK = 2000               # how many (a,b) rows per executemany
N_SHARDS = 32                     # number of shard DBs on disk (adjust 16–64)
WORK_DIR = os.path.join("backend", "db", "_co_shards")  # will be created

# --- helpers ---

def _pragma_fast(con: sqlite3.Connection, for_shard=False):
    cur = con.cursor()
    # WAL is nice, but for shards we can even go OFF (fastest) since it's a throwaway DB.
    if for_shard:
        cur.execute("PRAGMA journal_mode=OFF;")
    else:
        cur.execute("PRAGMA journal_mode=WAL;")
    cur.execute("PRAGMA synchronous=OFF;")
    cur.execute("PRAGMA temp_store=FILE;")
    cur.execute("PRAGMA mmap_size=30000000000;")
    cur.execute("PRAGMA cache_size=-100000;")  # ~100MB cache target
    cur.close()

def _ensure_co_table(con: sqlite3.Connection, table: str):
    con.execute(f"""
        CREATE TABLE IF NOT EXISTS {table}(
            a INTEGER NOT NULL,
            b INTEGER NOT NULL,
            c INTEGER NOT NULL,
            PRIMARY KEY(a,b)
        ) WITHOUT ROWID;
    """)
    con.commit()

def _discover_columns(con: sqlite3.Connection):
    # Try to find playlist and track columns robustly
    cols = {r[1] for r in con.execute(f"PRAGMA table_info({TRACKS_TABLE});")}
    pid_candidates = ["playlist_id", "pid", "playlist"]
    tid_candidates = ["track_id", "tid", "track", "uri", "track_uri"]
    pid = next((c for c in pid_candidates if c in cols), None)
    tid = next((c for c in tid_candidates if c in cols), None)
    if not pid or not tid:
        raise RuntimeError(
            f"Could not find required columns on {TRACKS_TABLE}. "
            f"Have={sorted(cols)} Need one of pid={pid_candidates}, tid={tid_candidates}"
        )
    return pid, tid

def _hash_shard(a: int, b: int) -> int:
    # stable partition from pair -> shard
    return zlib.adler32(f"{a}|{b}".encode("utf-8")) % N_SHARDS

def _pair_iter(unique_ids):
    # yield all a<b combinations from a set/list of ids
    # use sorted to enforce stable (a<b) ordering
    ids = sorted(unique_ids)
    for i in range(len(ids)):
        a = ids[i]
        for j in range(i+1, len(ids)):
            yield a, ids[j]

def _open_shard(i: int):
    path = os.path.join(WORK_DIR, f"co_shard_{i}.sqlite")
    con = sqlite3.connect(path, timeout=60)
    _pragma_fast(con, for_shard=True)
    con.execute("""
        CREATE TABLE IF NOT EXISTS co(
            a INTEGER NOT NULL,
            b INTEGER NOT NULL,
            c INTEGER NOT NULL,
            PRIMARY KEY(a,b)
        ) WITHOUT ROWID;
    """)
    return con

def _merge_shard_into_main(shard_con, main_con):
    # Stream rows from shard and upsert into main in chunks
    cur = shard_con.cursor()
    cur2 = main_con.cursor()
    rows = []
    for a,b,c in cur.execute("SELECT a,b,c FROM co"):
        rows.append((a,b,c))
        if len(rows) >= UPSERT_CHUNK:
            cur2.executemany(
                "INSERT INTO cooccur(a,b,c) VALUES(?,?,?) "
                "ON CONFLICT(a,b) DO UPDATE SET c=c+excluded.c;",
                rows
            )
            main_con.commit()
            rows.clear()
    if rows:
        cur2.executemany(
            "INSERT INTO cooccur(a,b,c) VALUES(?,?,?) "
            "ON CONFLICT(a,b) DO UPDATE SET c=c+excluded.c;",
            rows
        )
        main_con.commit()
    cur.close()
    cur2.close()

def main():
    os.makedirs(WORK_DIR, exist_ok=True)

    with closing(sqlite3.connect(DB_PATH, timeout=120)) as main_con:
        _pragma_fast(main_con, for_shard=False)
        pid_col, tid_col = _discover_columns(main_con)
        print(f"Using columns: playlist='{pid_col}', track='{tid_col}'")

        _ensure_co_table(main_con, CO_TABLE)
        main_con.execute(f"DELETE FROM {CO_TABLE};")
        main_con.commit()

        # Prepare shards
        shards = [ _open_shard(i) for i in range(N_SHARDS) ]
        shard_cursors = [ s.cursor() for s in shards ]
        shard_buffers = [ [] for _ in range(N_SHARDS) ]

        # Get playlist id range / iterator
        print("Scanning playlist IDs…")
        pids = [r[0] for r in main_con.execute(
            f"SELECT DISTINCT {pid_col} FROM {TRACKS_TABLE} ORDER BY {pid_col};"
        )]
        total = len(pids)
        print(f"Found {total} playlists.")

        processed = 0
        for idx, pid in enumerate(pids, 1):
            # fetch track ids for that playlist; dedup to count a playlist only once per pair
            tracks = [r[0] for r in main_con.execute(
                f"SELECT {tid_col} FROM {TRACKS_TABLE} WHERE {pid_col}=?;", (pid,)
            )]
            unique_ids = set(tracks)
            if len(unique_ids) > 1:
                for a,b in _pair_iter(unique_ids):
                    shard = _hash_shard(a,b)
                    shard_buffers[shard].append((a,b,1))
                    if len(shard_buffers[shard]) >= UPSERT_CHUNK:
                        shard_cursors[shard].executemany(
                            "INSERT INTO co(a,b,c) VALUES(?,?,?) "
                            "ON CONFLICT(a,b) DO UPDATE SET c=c+excluded.c;",
                            shard_buffers[shard]
                        )
                        shards[shard].commit()
                        shard_buffers[shard].clear()

            processed += 1
            if processed % BATCH_PLAYLISTS == 0:
                print(f"  …{processed}/{total} playlists")
        
        # flush shard buffers
        for shard, (cur, buf, con) in enumerate(zip(shard_cursors, shard_buffers, shards)):
            if buf:
                cur.executemany(
                    "INSERT INTO co(a,b,c) VALUES(?,?,?) "
                    "ON CONFLICT(a,b) DO UPDATE SET c=c+excluded.c;",
                    buf
                )
                con.commit()

        # Merge shards into main
        print("Merging shards into main cooccur…")
        for i, shard_con in enumerate(shards):
            print(f"  merging shard {i+1}/{N_SHARDS}…")
            _merge_shard_into_main(shard_con, main_con)

        # Close shards
        for cur in shard_cursors:
            cur.close()
        for con in shards:
            con.close()

        # Finalize
        print("Creating index (if not exists)…")
        main_con.execute(f"CREATE INDEX IF NOT EXISTS ix_{CO_TABLE}_a ON {CO_TABLE}(a);")
        main_con.execute(f"CREATE INDEX IF NOT EXISTS ix_{CO_TABLE}_b ON {CO_TABLE}(b);")
        main_con.commit()
        print("✅ Done.")

if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print("ERROR:", e)
        sys.exit(1)
