import json, sqlite3, argparse
from pathlib import Path
from collections import defaultdict

def load_slice(db_path: Path, slice_path: Path, build_cooccur: bool = True):
    con = sqlite3.connect(db_path)
    cur = con.cursor()
    data = json.load(open(slice_path, "r", encoding="utf-8"))
    co = defaultdict(int)

    for pl in data["playlists"]:
        pid = pl["pid"]
        name = pl.get("name") or ""
        cur.execute("INSERT OR IGNORE INTO mpd_playlists(pid, name) VALUES(?,?)", (pid, name))
        track_ids = []
        for t in pl["tracks"]:
            # ensure track exists in tracks table
            cur.execute("""INSERT OR IGNORE INTO tracks(track_id, title, artist, album, duration_ms)
                           VALUES (?, ?, ?, ?, ?)""",
                        (t["track_uri"], t["track_name"], t["artist_name"], t.get("album_name"), t.get("duration_ms")))
            track_ids.append(t["track_uri"])
            cur.execute("INSERT INTO mpd_playlist_tracks(pid, track_id) VALUES(?,?)", (pid, t["track_uri"]))

        if build_cooccur:
            # update pair counts (upper triangle to avoid duplicates)
            L = len(track_ids)
            for i in range(L):
                ai = track_ids[i]
                for j in range(i+1, L):
                    bj = track_ids[j]
                    if ai == bj: 
                        continue
                    a,b = (ai,bj) if ai < bj else (bj,ai)
                    co[(a,b)] += 1

    if build_cooccur:
        rows = [(a,b,c) for (a,b),c in co.items() if c > 0]
        # cur.executemany("INSERT OR IGNORE INTO cooccur(a,b,c) VALUES(?,?,?)", rows)
        cur.executemany("""
            INSERT INTO cooccur(a,b,c)
            VALUES (?,?,?)
            ON CONFLICT(a,b) DO UPDATE SET c = c + excluded.c
        """, rows)

    con.commit(); con.close()
    print("Loaded slice and updated co-occurrence (if enabled).")


    

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", required=True)
    ap.add_argument("--slice", required=True)
    ap.add_argument("--no_co", action="store_true", help="Skip co-occurrence building")
    args = ap.parse_args()
    load_slice(Path(args.db), Path(args.slice), build_cooccur=(not args.no_co))
