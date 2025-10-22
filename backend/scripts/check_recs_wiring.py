import sqlite3
from pathlib import Path
import re

DB = Path("backend/db/mpd.sqlite")
ACTIVE_PID = "default"

def bare(tid: str) -> str:
    if not tid: return tid
    m = re.match(r"spotify:track:([A-Za-z0-9]+)", tid)
    return m.group(1) if m else tid

def main():
    if not DB.exists():
        print(f"❌ DB not found: {DB}")
        return
    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    cur = con.cursor()

    # counts
    n_tracks = cur.execute("SELECT COUNT(*) FROM tracks").fetchone()[0]
    n_pl = cur.execute("SELECT COUNT(*) FROM playlist_tracks WHERE pid=?", (ACTIVE_PID,)).fetchone()[0]
    n_co = cur.execute("SELECT COUNT(*) FROM cooccur").fetchone()[0]
    print(f"tracks: {n_tracks:,} | playlist_tracks[{ACTIVE_PID}]: {n_pl:,} | cooccur: {n_co:,}")

    # sample seeds
    seeds = [r["track_id"] for r in cur.execute(
        "SELECT track_id FROM playlist_tracks WHERE pid=? LIMIT 10", (ACTIVE_PID,)
    ).fetchall()]
    print("\nSeed sample (raw):", seeds)
    seeds_bare = [bare(s) for s in seeds]
    print("Seed sample (bare):", seeds_bare)

    # sample cooccur pairs
    print("\nTop 5 cooccur pairs:")
    for r in cur.execute("SELECT a,b,c FROM cooccur ORDER BY c DESC LIMIT 5").fetchall():
        print("  ", dict(r))

    # do the seeds match cooccur a/b as-is?
    if seeds:
        placeholders = ",".join("?"*len(seeds))
        hit_as_is = cur.execute(
            f"SELECT SUM(CASE WHEN a IN ({placeholders}) OR b IN ({placeholders}) THEN 1 ELSE 0 END) "
            f"FROM cooccur", (*seeds, *seeds)
        ).fetchone()[0] or 0
        print(f"\ncooccur hits using RAW seeds: {hit_as_is:,}")

        # try with bare normalization
        hit_bare = cur.execute(
            f"SELECT SUM(CASE WHEN a IN ({placeholders}) OR b IN ({placeholders}) THEN 1 ELSE 0 END) "
            f"FROM cooccur", (*seeds_bare, *seeds_bare)
        ).fetchone()[0] or 0
        print(f"cooccur hits using BARE seeds: {hit_bare:,}")

        # check what format cooccur itself seems to use
        sample_a = cur.execute("SELECT a FROM cooccur LIMIT 100").fetchall()
        has_prefix = any(str(r["a"]).startswith("spotify:track:") for r in sample_a)
        print(f"\ncooccur IDs look like: {'FULL URIs' if has_prefix else 'BARE IDs'}")

    con.close()

if __name__ == "__main__":
    main()
