CREATE TABLE IF NOT EXISTS tracks (
  track_id    TEXT PRIMARY KEY,     -- store MPD track_uri here
  title       TEXT NOT NULL,        -- track_name
  artist      TEXT NOT NULL,        -- artist_name
  album       TEXT,                 -- album_name
  duration_ms INTEGER
);
CREATE INDEX IF NOT EXISTS idx_tracks_title  ON tracks(title);
CREATE INDEX IF NOT EXISTS idx_tracks_artist ON tracks(artist);

CREATE TABLE IF NOT EXISTS playlists (
  pid  TEXT PRIMARY KEY,
  name TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS playlist_tracks (
  pid      TEXT NOT NULL,
  track_id TEXT NOT NULL,
  added_at TEXT DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (pid, track_id)
);

-- MPD playlist structure (from the dataset slices)
CREATE TABLE IF NOT EXISTS mpd_playlists (
  pid INTEGER PRIMARY KEY,
  name TEXT
);
CREATE TABLE IF NOT EXISTS mpd_playlist_tracks (
  pid INTEGER,
  track_id TEXT    -- spotify:track:...
);
CREATE INDEX IF NOT EXISTS idx_mpd_pt_pid      ON mpd_playlist_tracks(pid);
CREATE INDEX IF NOT EXISTS idx_mpd_pt_track_id ON mpd_playlist_tracks(track_id);

-- Optional precomputed co-occurrence (fast at runtime, small slice OK)
CREATE TABLE IF NOT EXISTS cooccur (
  a TEXT,
  b TEXT,
  c INTEGER,
  PRIMARY KEY (a,b)
);
CREATE INDEX IF NOT EXISTS idx_cooccur_b ON cooccur(b);
