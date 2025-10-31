Starting the proj

-> .\.venv\Scripts\Activate
-> python backend\scripts\verify_db.py
-> python musiccrs\musiccrs.py
-> cd frontend
-> npm install


/help
/search love
add Beyoncé: Crazy In Love
view
recommend
pick 1
summary
/cover
make playlist "energetic gym" as "Gym Hype"
view
play Beyoncé: Halo
playlists





# create schema if needed
python backend\scripts\init_db.py

# load a slice (adjust path if yours differs)
python backend\scripts\load_mpd.py --db backend/db/mpd.sqlite --slice data\mpd.slice.0-999.json

# optional: rebuild co-occur from loaded MPD playlists (if needed)
python backend\scripts\rebuild_cooccur.py

# sanity check co-occur
python backend\scripts\check_cooccur.py


python backend\scripts\rebuild_cooccur.py
python backend\scripts\check_cooccur.py


### to test simulations

curl -X POST http://127.0.0.1:6000/simulate \
  -H 'Content-Type: application/json; charset=utf-8' \
  -d '{"message":"add Beyonce: Crazy In Love"}'

curl -X POST http://127.0.0.1:6000/simulate \
  -H 'Content-Type: application/json; charset=utf-8' \
  -d '{"message":"add Beyonc\u00e9: Crazy In Love"}'

$body = @'
{"message":"add Beyoncé: Crazy In Love"}
'@
Invoke-RestMethod -Uri http://127.0.0.1:6000/simulate -Method Post -Body $body -ContentType "application/json; charset=utf-8"


----------- 

$env:SIM_USE_LLM="true"   # or "false"
python backend\simulator_api.py



-----------

Gives weight 3 → exact title match, 2 → startswith, 1 → contains.


---------------

Who sings “<title>”? → _artists_for_title()

What/which album is “<title>” on? → _albums_for_title()

How long is “<title>”? → _duration_for_title()

List songs by “<artist>” → _songs_by_artist()


--------------------

/comp love

----

4.4 make playlist "chill coding" 30 minutes
4.5 defaut is 15 songs, but you can say 15 minutes


-------------

@"
import sqlite3
con = sqlite3.connect(r"backend/db/mpd.sqlite")
cur = con.cursor()

for table in ["tracks", "mpd_playlists", "mpd_playlist_tracks", "cooccur"]:
    try:
        n = cur.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        print(f"{table:25s} → {n:,}")
    except Exception as e:
        print(f"{table:25s} → (missing)")

con.close()
"@ | python


-------

for ($i = 7000; $i -le 11000; $i += 1000) {
    $j = $i + 999
    $slice = "data\mpd.slice.$i-$j.json"
    Write-Host ">>> Loading $slice (no co-occur) ..."
    python backend\scripts\load_mpd.py --db backend/db/mpd.sqlite --slice $slice --no_co
}


-----------------------------


        # cur.executemany("INSERT OR IGNORE INTO cooccur(a,b,c) VALUES(?,?,?)", rows)