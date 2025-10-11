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





# create schema if needed
python backend\scripts\init_db.py

# load a slice (adjust path if yours differs)
python backend\scripts\load_mpd.py --db backend/db/mpd.sqlite --slice data\data\mpd.slice.0-999.json

# optional: rebuild co-occur from loaded MPD playlists (if needed)
python backend\scripts\rebuild_cooccur.py

# sanity check co-occur
python backend\scripts\check_cooccur.py


python backend\scripts\rebuild_cooccur.py
python backend\scripts\check_cooccur.py
