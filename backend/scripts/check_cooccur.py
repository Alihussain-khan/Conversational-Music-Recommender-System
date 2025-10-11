import sqlite3
from pathlib import Path

DB = Path("backend/db/mpd.sqlite")

def main():
    if not DB.exists():
        print(f"❌ DB not found: {DB}")
        return

    con = sqlite3.connect(DB)
    cur = con.cursor()

    def table_exists(name: str) -> bool:
        cur.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?;", (name,))
        return cur.fetchone() is not None

    for t in ["tracks", "mpd_playlists", "mpd_playlist_tracks", "cooccur"]:
        print(f"Table {t:24} ->", "✅ exists" if table_exists(t) else "❌ missing")

    if table_exists("cooccur"):
        cur.execute("PRAGMA table_info(cooccur);")
        print("\ncooccur schema:", cur.fetchall())
        cur.execute("SELECT COUNT(*) FROM cooccur;")
        print("cooccur rows:", cur.fetchone()[0])

        print("\nSample pairs:")
        cur.execute("""
            SELECT a, b, c
            FROM cooccur
            ORDER BY c DESC
            LIMIT 5;
        """)
        for row in cur.fetchall():
            print("  ", row)

    con.close()

if __name__ == "__main__":
    main()
    