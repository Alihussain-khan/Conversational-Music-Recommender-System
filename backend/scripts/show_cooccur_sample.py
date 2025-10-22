import sqlite3
from pathlib import Path

db = Path("backend/db/mpd.sqlite")
if not db.exists():
    print("❌ DB not found:", db)
    raise SystemExit

con = sqlite3.connect(db)
cur = con.cursor()

print("Showing 5 rows from cooccur (a,b):\n")
for a, b in cur.execute("SELECT a, b FROM cooccur LIMIT 5;"):
    print(a, "|", b)

con.close()
