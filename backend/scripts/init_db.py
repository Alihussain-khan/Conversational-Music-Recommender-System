import sqlite3
import pathlib

# Path where the DB file will be created
db_path = pathlib.Path("backend/db/mpd.sqlite")

# Connect (creates the file if it doesn’t exist)
con = sqlite3.connect(db_path)

# Read and execute your schema
with open("backend/db/schema.sql", "r", encoding="utf-8") as f:
    con.executescript(f.read())

con.commit()
con.close()

print(f"✅ Database created and schema applied at: {db_path}")
