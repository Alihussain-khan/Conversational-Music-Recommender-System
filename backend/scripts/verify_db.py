import sqlite3
from pathlib import Path

DB_PATH = Path("backend/db/mpd.sqlite")

def verify_db(db_path: Path):
    """Check if the tracks table exists and print a summary."""
    if not db_path.exists():
        print(f"❌ Database not found at {db_path}")
        return

    con = sqlite3.connect(db_path)
    cur = con.cursor()

    # Check table existence
    cur.execute("""
        SELECT name FROM sqlite_master 
        WHERE type='table' AND name='tracks';
    """)
    if not cur.fetchone():
        print("❌ 'tracks' table not found in database.")
        return

    # Count tracks
    count = cur.execute("SELECT COUNT(*) FROM tracks").fetchone()[0]
    print(f"✅ Found {count:,} tracks in database.")

    # Print 5 sample rows
    print("\n🎧 Sample tracks:")
    for (title, artist) in cur.execute("SELECT title, artist FROM tracks LIMIT 5"):
        print(f"   - {title} — {artist}")

    con.close()
    print("\n✅ Database verification complete.")

if __name__ == "__main__":
    verify_db(DB_PATH)
