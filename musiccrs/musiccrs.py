"""MusicCRS conversational agent."""

import ollama
from dialoguekit.core.annotated_utterance import AnnotatedUtterance
from dialoguekit.core.dialogue_act import DialogueAct
from dialoguekit.core.intent import Intent
from dialoguekit.core.slot_value_annotation import SlotValueAnnotation
from dialoguekit.core.utterance import Utterance
from dialoguekit.participant.agent import Agent
from dialoguekit.participant.participant import DialogueParticipant
from dialoguekit.platforms import FlaskSocketPlatform
import sqlite3
from pathlib import Path
import re
from datetime import datetime
import base64, mimetypes
import urllib.parse
from collections import Counter



OLLAMA_HOST = "https://ollama.ux.uis.no"
OLLAMA_MODEL = "llama3.3:70b"
OLLAMA_API_KEY = ""
DB_PATH = Path("backend/db/mpd.sqlite")


_INTENT_OPTIONS = Intent("OPTIONS")


class MusicCRS(Agent):
    def __init__(self, use_llm: bool = True):
        """Initialize MusicCRS agent."""
        super().__init__(id="MusicCRS")
        self._pending = None
        
        def _set_pending(self, kind: str, options: list[dict]):
            self._pending = {"kind": kind, "options": options}

        def _get_pending(self):
            return getattr(self, "_pending", None)

        def _clear_pending(self):
            self._pending = None

        if use_llm:
            self._llm = ollama.Client(
                host=OLLAMA_HOST,
                headers={"Authorization": f"Bearer {OLLAMA_API_KEY}"},
            )
        else:
            self._llm = None

        self._playlist = []  # Stores the current playlist

    def welcome(self) -> None:
        """Sends the agent's welcome message."""
        utterance = AnnotatedUtterance(
            "Hello, I'm MusicCRS. What are you in the mood for?",
            participant=DialogueParticipant.AGENT,
        )
        self._dialogue_connector.register_agent_utterance(utterance)

    def goodbye(self) -> None:
        """Quits the conversation."""
        utterance = AnnotatedUtterance(
            "It was nice talking to you. Bye",
            dialogue_acts=[DialogueAct(intent=self.stop_intent)],
            participant=DialogueParticipant.AGENT,
        )
        self._dialogue_connector.register_agent_utterance(utterance)

    def receive_utterance(self, utterance: Utterance) -> None:
        """Gets called each time there is a new user utterance.

        For now the agent only understands specific command.

        Args:
            utterance: User utterance.
        """
        response = ""
        dialogue_acts = []
        if utterance.text.startswith("/info"):
            response = self._info()
        elif utterance.text.startswith("/ask_llm "):
            prompt = utterance.text[9:]
            response = self._ask_llm(prompt)
        elif utterance.text.startswith("/options"):
            options = [
                "Play some jazz music",
                "Recommend me some pop songs",
                "Create a workout playlist",
            ]
            response = self._options(options)
            dialogue_acts = [
                DialogueAct(
                    intent=_INTENT_OPTIONS,
                    annotations=[
                        SlotValueAnnotation("option", option) for option in options
                    ],
                )
            ]

        elif utterance.text.strip().lower() in {"recommend", "/recommend"}:
            pid = self._active_pid()
            recs = self._recommend_cooccur(pid, k=5)
            if not recs:
                response = "Add a few tracks first (`search` → `add`) to get recommendations."
                dialogue_acts = []
            else:
                self._set_pending("recs", recs)
                lines = [f"{i+1}. {r['artist']} — {r['title']}<br/><i>{r['why']}</i>" 
                        for i, r in enumerate(recs)]
                response = "🎯 **Recommended for you**<br/>" + "<br/><br/>".join(lines) + \
                        "<br/><br/>Type `pick 1 3` (space/comma) to add selections."
                # Quick buttons (add/remove for each suggestion)
                opts = []
                for r in recs:
                    opts.append(f"add {r['artist']}: {r['title']}")
                dialogue_acts = [DialogueAct(
                    intent=_INTENT_OPTIONS,
                    annotations=[SlotValueAnnotation("option", o) for o in opts]
                )]

        elif utterance.text.strip().lower() == "/pending":
            p = self._get_pending()
            response = f"Pending: {p!r}"
            dialogue_acts = []

        elif re.match(r"^pick\s+[\d,\s]+$", utterance.text.strip(), re.IGNORECASE):
            pending = self._get_pending()
            if not pending or pending.get("kind") != "recs":
                response = "Nothing to pick. Try `recommend` first."
                dialogue_acts = []
            else:
                nums = re.split(r"[,\s]+", utterance.text.strip().split(" ",1)[1])
                idxs = sorted({int(n) for n in nums if n.isdigit()})
                recs = pending["options"] if "options" in pending else pending["recs"] if "recs" in pending else pending["options"] if "options" in pending else pending["options"]
                # Normalize structure depending on how you stored pending
                recs = pending.get("options") or pending.get("recs") or pending["options"] if "options" in pending else pending
                added = []
                pid = self._active_pid()
                for i in idxs:
                    if 1 <= i <= len(pending["options" if "options" in pending else "recs"]):
                        r = (pending.get("options") or pending["recs"])[i-1]
                        self._add_track(pid, r["track_id"])
                        added.append(f"{r['artist']} — {r['title']}")
                if added:
                    response = "✅ Added:<br/>" + "<br/>".join(added)
                else:
                    response = "No valid indices. Example: `pick 1 3`"
                dialogue_acts = []
                self._clear_pending()

        elif re.match(r"^(make|create|generate)\s+playlist", utterance.text.strip(), re.IGNORECASE):
            text = utterance.text.strip()

            # optional explicit name: ... as "Name"
            mname = re.search(r'\bas\s+"([^"]+)"', text, flags=re.IGNORECASE)
            explicit_name = mname.group(1).strip() if mname else None
            if explicit_name:
                text = re.sub(r'\bas\s+"[^"]+"', "", text, flags=re.IGNORECASE)

            # description (quoted or unquoted)
            m = re.search(r'^(?:make|create|generate)\s+playlist\s+"([^"]+)"', text, flags=re.IGNORECASE) \
                or re.search(r'^(?:make|create|generate)\s+playlist\s+(.+)$', text, flags=re.IGNORECASE)
            if not m:
                response = 'Usage: make playlist "sad love songs" [as "Late Night Feels"]'
                dialogue_acts = []
            else:
                desc = m.group(1).strip()
                kws = self._extract_keywords(desc)
                n = self._infer_length(desc, default=15)
                cands = self._score_tracks_for_desc(kws, top_k=200)

                if not cands:
                    response = f"I couldn't find songs for “{desc}”. Try different words."
                    dialogue_acts = []
                else:
                    chosen = cands[:n]
                    name = explicit_name or self._auto_name(desc, chosen)
                    self._set_active_playlist(name)
                    pid = self._active_pid()
                    for c in chosen:
                        self._add_track(pid, c["track_id"])

                    lines = [f"{i+1}. {c['artist']} — {c['title']}" for i,c in enumerate(chosen[:10])]
                    more = len(chosen) - 10
                    response = (
                        f"🛠️ Created playlist **{name}** ({len(chosen)} tracks) from “{desc}”.<br/>"
                        + "<br/>".join(lines) + (f"<br/>… and {more} more." if more > 0 else "")
                    )
                    dialogue_acts = []


        elif utterance.text == "/quit":
            self.goodbye()
            return
        elif utterance.text.startswith("/help"):
            options = [
                "🎵 **MusicCRS Help Menu** 🎵\n",
                "- `/info` → About the system\n",
                "- `/ask_llm [your question]` → Ask the language model\n",
                "- `/options` → Show sample choices\n",
                "- `/help` → Show this help message\n",
                "\n",
                "- `add [artist]: [title]` → Add song to playlist\n",
                "- `remove [artist]: [title]` → Remove song from playlist\n",
                "- `view` → View current playlist\n",
                "- `clear` → Clear playlist\n",
                "- `/cover` → Generate a cover image for the current playlist`",
                "- `summary` → Show stats for the current playlist",
                "- `/comp <keyword>` → Top artists in albums whose name contains <keyword> e.g., /comp Best of 90s",
                "- play Artist: Title",
                " - play <title>  (then: selectp 1-5)"
                ]
            response = self._options(options)
            dialogue_acts = [
                    DialogueAct(
                        intent=_INTENT_OPTIONS,
                        annotations=[
                            SlotValueAnnotation("option", option) for option in options
                        ],
                    )
                ]
            
                # R3.1: "add <title>" (no artist) -> disambiguate
        elif re.match(r"^add\s+[^:]+$", utterance.text.strip(), re.IGNORECASE):
            # Extract the title part after 'add '
            title = utterance.text.strip()[len("add "):].strip()
            pid = self._active_pid()

            candidates = self._search_title_ranked(title, pid=pid, limit=5)
            if not candidates:
                response = f"No matches for title '{title}'. Try /search {title}"
                dialogue_acts = []
            elif len(candidates) == 1:
                # Only one good match -> add directly
                t = candidates[0]
                self._add_track(pid, t["track_id"])
                response = f"✅ Added: {t['artist']} — {t['title']}"
                dialogue_acts = []
                self._clear_pending()
            else:
                # Ask user to select
                self._set_pending("add_by_title", candidates)
                lines = [f"{i+1}. {t['artist']} — {t['title']}" + (f"  ({t['album']})" if t.get('album') else "")
                        for i, t in enumerate(candidates)]
                response = (
                    f"Found multiple matches for **{title}**. Please type `select 1-5`:<br/>"
                    + "<br/>".join(lines)
                )
                dialogue_acts = []

                # R3.1 follow-up: "select N" to finalize
        elif re.match(r"^select\s+\d+$", utterance.text.strip(), re.IGNORECASE):
            pending = self._get_pending()
            if not pending or pending.get("kind") != "add_by_title":
                response = "There's nothing to select right now. Try `add <title>` first."
                dialogue_acts = []
            else:
                n = int(utterance.text.strip().split()[-1])
                options = pending["options"]
                if n < 1 or n > len(options):
                    response = f"Please choose a number between 1 and {len(options)}."
                    dialogue_acts = []
                else:
                    choice = options[n-1]
                    pid = self._active_pid()
                    self._add_track(pid, choice["track_id"])
                    response = f"✅ Added: {choice['artist']} — {choice['title']}"
                    dialogue_acts = []
                    self._clear_pending()

        elif utterance.text.startswith("/search "):
            query = utterance.text[len("/search "):].strip()
            if not query:
                response = "Usage: /search <keyword>\nExample: /search love"
                dialogue_acts = []
            else:
                results = self._search_tracks(query, limit=5)
                if not results:
                    response = f"No matches for '{query}'. Try another keyword."
                    dialogue_acts = []
                else:
           # Keep the numbered options in text
                    options = [f"{i+1}. {r['artist']} — {r['title']}" for i, r in enumerate(results)]

                    # Force line breaks with <br/> so it doesn't look crammed
                    response = (
                        f"🎵 **Top results for '{query}'** 🎵<br/>"
                        + "<br/>".join(options)
                        + "<br/><br/>type: `add [artist]: [title]` to include it in your playlist."
                    )

                    # Clickable options still work
                    dialogue_acts = [
                        DialogueAct(
                            intent=_INTENT_OPTIONS,
                            annotations=[SlotValueAnnotation("option", opt) for opt in options],
                        )
                    ]

        elif utterance.text.lower().startswith("add "):
            # Syntax: add Artist: Title
            m = re.match(r"^add\s+(.+?)\s*:\s*(.+)$", utterance.text.strip(), re.IGNORECASE)
            if not m:
                response = "Usage: add [artist]: [title]\nExample: add Coldplay: Yellow"
            else:
                artist, title = m.group(1), m.group(2)
                track = self._find_track_exact(artist, title)
                if not track:
                    response = f"Could not find '{title}' by '{artist}' in the database."
                else:
                    pid = self._active_pid()
                    self._add_track(pid, track["track_id"])
                    response = f"✅ Added: {track['artist']} — {track['title']}"

        elif utterance.text.lower().strip() == "view":
            pid = self._active_pid()
            tracks = self._playlist_tracks(pid)
            pname = self._active_name()
            if not tracks:
                response = f"Your playlist **{pname}** is empty."
            else:
                lines = [f"{i+1}. {t['artist']} — {t['title']}" for i, t in enumerate(tracks)]
                response = f"🎧 **{pname}**<br/>" + "<br/>".join(lines)

        elif utterance.text.lower().strip() == "clear":
            pid = self._active_pid()
            n = self._clear_playlist(pid)
            response = f"🧹 Cleared {n} track(s)."

        elif utterance.text.lower().startswith("remove "):
            # Syntax: remove Artist: Title
            m = re.match(r"^remove\s+(.+?)\s*:\s*(.+)$", utterance.text.strip(), re.IGNORECASE)
            if not m:
                response = "Usage: remove [artist]: [title]\nExample: remove Coldplay: Yellow"
            else:
                artist, title = m.group(1), m.group(2)
                pid = self._active_pid()
                n = self._remove_track(pid, artist, title)
                response = f"🗑️ Removed {n} track(s)." if n else f"Not found in playlist: {artist} — {title}"

        elif utterance.text.lower().startswith("new playlist"):
            # Accept: new playlist "Gym Mix"  OR  new playlist Gym Mix
            m = re.match(r'^new\s+playlist\s+"([^"]+)"\s*$', utterance.text.strip(), re.IGNORECASE) \
                or re.match(r"^new\s+playlist\s+(.+)$", utterance.text.strip(), re.IGNORECASE)
            if not m:
                response = 'Usage: new playlist "Name"'
            else:
                name = m.group(1).strip()
                self._set_active_playlist(name)
                response = f'🆕 Created & using playlist: **{self._active_name()}**'

        elif utterance.text.lower().startswith("use playlist"):
            # Accept: use playlist "Gym Mix"  OR  use playlist Gym Mix
            m = re.match(r'^use\s+playlist\s+"([^"]+)"\s*$', utterance.text.strip(), re.IGNORECASE) \
                or re.match(r"^use\s+playlist\s+(.+)$", utterance.text.strip(), re.IGNORECASE)
            if not m:
                response = 'Usage: use playlist "Name"'
            else:
                name = m.group(1).strip()
                self._set_active_playlist(name)  # creates if missing
                response = f'✅ Now using playlist: **{self._active_name()}**'

        elif utterance.text.lower().strip() == "playlists":
            pls = self._list_playlists()
            active = self._active_name()
            if not pls:
                response = "You have no playlists yet. Create one with: new playlist \"My Mix\""
            else:
                lines = []
                for i, p in enumerate(pls, 1):
                    marker = " (active)" if p["name"] == active else ""
                    lines.append(f'{i}. {p["name"]}{marker}')
                response = "📜 **Your playlists**<br/>" + "<br/>".join(lines)

        elif utterance.text.lower().strip() == "/cover":
            pid = self._active_pid()
            pname = self._active_name()

            cover_path = self._pick_cover_path(pid)
            if not cover_path:
                response = (
                    "No static covers found. Add a few images to "
                    "`backend/static/covers/` (jpg/png) and try `/cover` again."
                )
                dialogue_acts = []
            else:
                data_url = self._file_to_data_url(cover_path)
                response = (
                    f"🖼️ **Cover for '{pname}'**<br/>"
                    f"<img src=\"{data_url}\" alt=\"cover\" "
                    f"style=\"max-width: 480px; border-radius: 12px;\"/>"
                )
                dialogue_acts = []

        # ---- Q/A: who sings <title>? ----
        elif re.match(r"^\s*who\s+(sings|is\s+the\s+artist\s+of)\s+", utterance.text.strip(), re.IGNORECASE):
            title = self._extract_name(utterance.text.split("of")[-1] if "artist of" in utterance.text.lower() else utterance.text)
            title = title.replace("who sings", "").strip().strip("?").strip('"\' ')
            if not title:
                response = "Try: who sings \"Yellow\"?"
            else:
                artists = self._artists_for_title(title)
                if not artists:
                    response = f"I couldn't find an artist for '{title}'."
                else:
                    response = f"Artist(s) for **{title}**:<br/>" + "<br/>".join(artists)

        # ---- Q/A: what/which album is <title> on/from? ----
        elif re.match(r"^\s*(what|which)\s+album\s+is\s+", utterance.text.strip(), re.IGNORECASE):
            title = self._extract_name(utterance.text)
            if not title:
                response = "Try: what album is \"Yellow\" on?"
            else:
                albums = self._albums_for_title(title)
                if not albums:
                    response = f"I couldn't find an album for '{title}'."
                else:
                    response = f"Album(s) for **{title}**:<br/>" + "<br/>".join(albums)

        # ---- Q/A: how long is <title>? ----
        elif re.match(r"^\s*how\s+long\s+is\s+", utterance.text.strip(), re.IGNORECASE):
            title = self._extract_name(utterance.text)
            if not title:
                response = "Try: how long is \"Yellow\"?"
            else:
                ms = self._duration_for_title(title)
                if not ms:
                    response = f"I couldn't find a duration for '{title}'."
                else:
                    response = f"**{title}** is {self._format_ms(ms)}."

        # ---- Q/A: list songs by <artist> / songs by <artist> ----
        elif re.match(r"^\s*(list\s+songs\s+by|songs\s+by)\s+", utterance.text.strip(), re.IGNORECASE):
            # extract after 'by'
            artist = utterance.text.lower().split("by", 1)[-1].strip().strip('"\' ?')
            if not artist:
                response = "Try: list songs by \"Coldplay\""
            else:
                titles = self._songs_by_artist(artist, limit=20)
                if not titles:
                    response = f"No songs found by '{artist}'."
                else:
                    response = f"Songs by **{artist}**:<br/>" + "<br/>".join(titles)

        elif utterance.text.strip().lower() in {"/qa", "qa help", "/qa help"}:
            response = (
                "Q/A I can answer:\n"
                "- who sings \"<title>\"?\n"
                "- what/which album is \"<title>\" on?\n"
                "- how long is \"<title>\"?\n"
                "- list songs by \"<artist>\""
            )

        elif utterance.text.strip().lower() in {"summary", "/summary"}:
            pid = self._active_pid()
            pname = self._active_name()
            stats = self._playlist_summary(pid)

            if stats["n_tracks"] == 0:
                response = f"Playlist **{pname}** is empty. Try `/search <q>` then `add Artist: Title`."
                dialogue_acts = []
            else:
                # format top lists
                ta = "<br/>".join([f"{i+1}. {row['artist']} ({row['c']})" 
                                for i, row in enumerate(stats["top_artists"])]) or "—"
                talb = "<br/>".join([f"{i+1}. {row['album']} ({row['c']})"
                                    for i, row in enumerate(stats["top_albums"])]) or "—"

                response = (
                    f"📊 **Summary — {pname}**<br/>"
                    f"- Tracks: **{stats['n_tracks']}**<br/>"
                    f"- Unique artists: **{stats['n_artists']}**<br/>"
                    f"- Total duration: **{self._fmt_hms(stats['total_ms'])}**<br/><br/>"
                    f"**Top artists**<br/>{ta}<br/><br/>"
                    f"**Top albums**<br/>{talb}"
                )
                dialogue_acts = []

        # --- R3.4: Compilation album question ---

        # Simple command: /comp <keyword>
        elif re.match(r"^/comp\s+.+", utterance.text.strip(), re.IGNORECASE):
            keyword = utterance.text.strip()[len("/comp"):].strip().strip('"\' ')
            results = self._top_artists_in_compilation(keyword, limit=5)
            if not results:
                response = f"No matches for albums containing **{keyword}**."
            else:
                lines = [f"{i+1}. {r['artist']} ({r['c']})" for i, r in enumerate(results)]
                response = (
                    f"🏷️ **Top artists in albums containing “{keyword}”**<br/>"
                    + "<br/>".join(lines)
                )
            dialogue_acts = []

        # Natural language: "which artist appears most often in '<keyword>' albums"
        elif re.match(r".*appears\s+most\s+often\s+in\s+['\"].+['\"]\s+albums\??", utterance.text.strip(), re.IGNORECASE):
            # extract the quoted keyword
            m = re.search(r"['\"]([^'\"]+)['\"]", utterance.text)
            keyword = (m.group(1) if m else "").strip()
            if not keyword:
                response = "Try: Which artist appears most often in 'Best of 90s' albums?"
            else:
                results = self._top_artists_in_compilation(keyword, limit=5)
                if not results:
                    response = f"No matches for albums containing **{keyword}**."
                else:
                    top = results[0]
                    more = ", ".join([f"{r['artist']} ({r['c']})" for r in results[1:]]) or "—"
                    response = (
                        f"🥇 **{top['artist']}** appears most often ({top['c']} tracks) "
                        f"in albums containing **{keyword}**.<br/>"
                        f"Others: {more}"
                    )
            dialogue_acts = []

        elif re.match(r"^play\s+.+?:.+$", utterance.text.strip(), re.IGNORECASE):
            m = re.match(r"^play\s+(.+?)\s*:\s*(.+)$", utterance.text.strip(), re.IGNORECASE)
            artist, title = m.group(1), m.group(2)
            tr = self._find_track_exact(artist, title)
            if not tr:
                response = f"Could not find '{title}' by '{artist}' in the database."
                dialogue_acts = []
            else:
                embed = self._spotify_embed_html(tr["track_id"])
                if embed:
                    response = f"▶️ **Playing:** {tr['artist']} — {tr['title']}<br/>{embed}"
                else:
                    y = self._youtube_search_url(tr["artist"], tr["title"])
                    response = f"▶️ **Open to play:** <a href=\"{y}\" target=\"_blank\">YouTube search</a>"
                dialogue_acts = []

        elif re.match(r"^play\s+[^:]+$", utterance.text.strip(), re.IGNORECASE):
            title = utterance.text.strip()[len("play "):].strip()
            pid = self._active_pid()
            cands = self._search_title_ranked_play(title, pid, limit=5)
            if not cands:
                response = f"No matches for title '{title}'. Try /search {title}"
                dialogue_acts = []
            elif len(cands) == 1:
                tr = cands[0]
                embed = self._spotify_embed_html(tr["track_id"])
                if embed:
                    response = f"▶️ **Playing:** {tr['artist']} — {tr['title']}<br/>{embed}"
                else:
                    y = self._youtube_search_url(tr["artist"], tr["title"])
                    response = f"▶️ **Open to play:** <a href=\"{y}\" target=\"_blank\">YouTube search</a>"
                dialogue_acts = []
            else:
                self._set_pending("play_by_title", cands)
                lines = [f"{i+1}. {t['artist']} — {t['title']}" for i, t in enumerate(cands)]
                response = "Multiple matches. Type `selectp 1-5` to play:<br/>" + "<br/>".join(lines)
                dialogue_acts = []

        elif re.match(r"^selectp\s+\d+$", utterance.text.strip(), re.IGNORECASE):
            pending = self._get_pending()
            if not pending or pending.get("kind") != "play_by_title":
                response = "Nothing to select for play. Try `play <title>` first."
                dialogue_acts = []
            else:
                n = int(utterance.text.strip().split()[-1])
                options = pending["options"]
                if n < 1 or n > len(options):
                    response = f"Choose a number between 1 and {len(options)}."
                    dialogue_acts = []
                else:
                    tr = options[n-1]
                    embed = self._spotify_embed_html(tr["track_id"])
                    if embed:
                        response = f"▶️ **Playing:** {tr['artist']} — {tr['title']}<br/>{embed}"
                    else:
                        y = self._youtube_search_url(tr["artist"], tr["title"])
                        response = f"▶️ **Open to play:** <a href=\"{y}\" target=\"_blank\">YouTube search</a>"
                    dialogue_acts = []
                    self._clear_pending()


        else:
            response = "I'm sorry, I don't understand that command."

        self._dialogue_connector.register_agent_utterance(
            AnnotatedUtterance(
                response,
                participant=DialogueParticipant.AGENT,
                dialogue_acts=dialogue_acts,
            )
        )

    # --- Response handlers ---


    def _info(self) -> str:
        """Gives information about the agent."""
        return "I am MusicCRS, a conversational recommender system for music."

    def _ask_llm(self, prompt: str) -> str:
        """Calls a large language model (LLM) with the given prompt.

        Args:
            prompt: Prompt to send to the LLM.

        Returns:
            Response from the LLM.
        """
        if not self._llm:
            return "The agent is not configured to use an LLM"

        llm_response = self._llm.generate(
            model=OLLAMA_MODEL,
            prompt=prompt,
            options={
                "stream": False,
                "temperature": 0.7,  # optional: controls randomness
                "max_tokens": 100,  # optional: limits the length of the response
            },
        )

        return f"LLM response: {llm_response['response']}"

    def _options(self, options: list[str]) -> str:
        """Presents options to the user."""
        return (
            "Here are some options:\n<ol>\n"
            + "\n".join([f"<li>{option}</li>" for option in options])
            + "</ol>\n"
        )
    
    def _get_db(self):
        """Open a SQLite connection (per call)."""
        con = sqlite3.connect(DB_PATH)
        con.row_factory = sqlite3.Row
        return con

    def _search_tracks(self, query: str, limit: int = 5) -> list[dict]:
        """Search tracks by title or artist (case-insensitive)."""
        q = f"%{query}%"
        with self._get_db() as con:
            rows = con.execute(
                """
                SELECT track_id, title, artist, album, duration_ms
                FROM tracks
                WHERE title LIKE ? COLLATE NOCASE
                OR artist LIKE ? COLLATE NOCASE
                LIMIT ?
                """,
                (q, q, limit),
            ).fetchall()
        return [dict(r) for r in rows]
    def _ensure_playlist(self, name: str = "default") -> str:
        """Create playlist if missing; return pid (slug)."""
        pid = re.sub(r"[^a-z0-9\-]+", "-", name.lower()).strip("-") or "default"
        with self._get_db() as con:
            con.execute("INSERT OR IGNORE INTO playlists(pid, name) VALUES(?,?)", (pid, name))
        return pid

    def _active_pid(self) -> str:
        # super simple: always use 'default' for now
        return self._ensure_playlist("default")

    def _find_track_exact(self, artist: str, title: str):
        with self._get_db() as con:
            row = con.execute(
                """SELECT track_id, title, artist, album, duration_ms
                FROM tracks
                WHERE title = ? COLLATE NOCASE AND artist = ? COLLATE NOCASE
                LIMIT 1""",
                (title.strip(), artist.strip()),
            ).fetchone()
        return dict(row) if row else None

    def _playlist_tracks(self, pid: str):
        with self._get_db() as con:
            rows = con.execute(
                """SELECT t.track_id, t.title, t.artist, t.album, t.duration_ms, pt.added_at
                FROM playlist_tracks pt
                JOIN tracks t ON t.track_id = pt.track_id
                WHERE pt.pid = ?
                ORDER BY pt.added_at DESC""",
                (pid,),
            ).fetchall()
        return [dict(r) for r in rows]

    def _add_track(self, pid: str, track_id: str):
        with self._get_db() as con:
            con.execute(
                "INSERT OR IGNORE INTO playlist_tracks(pid, track_id, added_at) VALUES(?,?,?)",
                (pid, track_id, datetime.utcnow().isoformat(timespec="seconds"))
            )

    def _remove_track(self, pid: str, artist: str, title: str) -> int:
        # remove by exact artist+title
        with self._get_db() as con:
            row = con.execute(
                "SELECT track_id FROM tracks WHERE title = ? COLLATE NOCASE AND artist = ? COLLATE NOCASE LIMIT 1",
                (title.strip(), artist.strip()),
            ).fetchone()
            if not row:
                return 0
            cur = con.execute("DELETE FROM playlist_tracks WHERE pid = ? AND track_id = ?", (pid, row["track_id"]))
            return cur.rowcount

    def _clear_playlist(self, pid: str) -> int:
        with self._get_db() as con:
            cur = con.execute("DELETE FROM playlist_tracks WHERE pid = ?", (pid,))
            return cur.rowcount

    def _slug(self, name: str) -> str:
        return re.sub(r"[^a-z0-9\-]+", "-", name.lower()).strip("-") or "default"

    def _ensure_playlist(self, name: str = "default") -> str:
        """Create playlist if missing; return pid."""
        pid = self._slug(name)
        with self._get_db() as con:
            con.execute("INSERT OR IGNORE INTO playlists(pid, name) VALUES(?,?)", (pid, name))
        return pid

    def _set_active_playlist(self, name: str):
        """Set (and ensure) active playlist."""
        pid = self._ensure_playlist(name)
        self._active = {"pid": pid, "name": name}

    def _active_pid(self) -> str:
        """Return active playlist pid (default if none set)."""
        if not hasattr(self, "_active") or not self._active:
            self._set_active_playlist("default")
        return self._active["pid"]

    def _active_name(self) -> str:
        if not hasattr(self, "_active") or not self._active:
            self._set_active_playlist("default")
        return self._active["name"]

    def _list_playlists(self):
        with self._get_db() as con:
            rows = con.execute("SELECT pid, name FROM playlists ORDER BY name").fetchall()
        return [dict(r) for r in rows]
    _COVER_DIR = Path("backend/static/covers")
    def _cover_files(self) -> list[Path]:
        if not self._COVER_DIR.exists():
            return []
        return sorted([p for p in self._COVER_DIR.iterdir() if p.suffix.lower() in {".jpg",".jpeg",".png",".gif"}])

    def _pick_cover_path(self, pid: str) -> Path | None:
        files = self._cover_files()
        if not files:
            return None
        # deterministic pick based on playlist id hash
        idx = abs(hash(pid)) % len(files)
        return files[idx]

    def _file_to_data_url(self, path: Path) -> str:
        mime, _ = mimetypes.guess_type(path.name)
        if not mime:
            mime = "image/png"
        b = path.read_bytes()
        b64 = base64.b64encode(b).decode("ascii")
        return f"data:{mime};base64,{b64}"
    
    # ===== R3: Disambiguation + Ranking =====
    def _playlist_artists(self, pid: str) -> set[str]:
        """Artists already in the active playlist (for biasing)."""
        with self._get_db() as con:
            rows = con.execute("""
                SELECT DISTINCT t.artist
                FROM tracks t
                JOIN playlist_tracks pt ON pt.track_id = t.track_id
                WHERE pt.pid = ?
            """, (pid,)).fetchall()
        return {r["artist"] for r in rows}

    def _search_title_ranked(self, title: str, pid: str, limit: int = 5) -> list[dict]:
        """
        Return matching tracks ranked by:
        1) exact title match (case-insensitive)
        2) title startswith(query)
        3) title contains(query)
        + artist bias: artists already in playlist come first
        """
        q = f"%{title}%"
        with self._get_db() as con:
            rows = con.execute("""
                SELECT
                    t.track_id, t.title, t.artist, t.album, t.duration_ms,
                    CASE WHEN LOWER(t.title) = LOWER(?) THEN 3
                        WHEN LOWER(t.title) LIKE LOWER(? || '%') THEN 2
                        WHEN LOWER(t.title) LIKE LOWER(?) THEN 1
                        ELSE 0 END AS title_score,
                    CASE WHEN t.artist IN (
                        SELECT DISTINCT t2.artist
                        FROM tracks t2
                        JOIN playlist_tracks pt2 ON pt2.track_id = t2.track_id
                        WHERE pt2.pid = ?
                    ) THEN 1 ELSE 0 END AS artist_bias
                FROM tracks t
                WHERE LOWER(t.title) LIKE LOWER(?)
                OR LOWER(t.title) = LOWER(?)
                OR LOWER(t.title) LIKE LOWER(? || '%')
                GROUP BY t.track_id
                ORDER BY artist_bias DESC, title_score DESC, t.title ASC
                LIMIT ?
            """, (title, title, q, pid, q, title, title, limit)).fetchall()
        return [dict(r) for r in rows]

    def _clear_pending(self):
        self._pending = None

    def _set_pending(self, kind: str, options: list[dict]):
        # kind: "add_by_title"; options: list of track dicts
        self._pending = {"kind": kind, "options": options}

    def _get_pending(self):
        return getattr(self, "_pending", None)
    
    import re

    # ---- Q/A helpers ----
    def _format_ms(self, ms: int | None) -> str:
        if not ms:
            return "unknown length"
        secs = int(ms // 1000)
        m, s = divmod(secs, 60)
        h, m = divmod(m, 60)
        return f"{h:d}:{m:02d}:{s:02d}" if h else f"{m:d}:{s:02d}"

    def _artists_for_title(self, title: str, limit: int = 5) -> list[str]:
        with self._get_db() as con:
            rows = con.execute(
                """SELECT DISTINCT artist
                FROM tracks WHERE title = ? COLLATE NOCASE
                LIMIT ?""", (title, limit)
            ).fetchall()
        return [r["artist"] for r in rows]

    def _albums_for_title(self, title: str, limit: int = 5) -> list[str]:
        with self._get_db() as con:
            rows = con.execute(
                """SELECT DISTINCT album
                FROM tracks WHERE title = ? COLLATE NOCASE
                AND album IS NOT NULL AND album <> ''
                LIMIT ?""", (title, limit)
            ).fetchall()
        return [r["album"] for r in rows]

    def _duration_for_title(self, title: str) -> int | None:
        with self._get_db() as con:
            row = con.execute(
                """SELECT duration_ms
                FROM tracks WHERE title = ? COLLATE NOCASE
                AND duration_ms IS NOT NULL
                LIMIT 1""", (title,)
            ).fetchone()
        return row["duration_ms"] if row else None

    def _songs_by_artist(self, artist: str, limit: int = 20) -> list[str]:
        with self._get_db() as con:
            rows = con.execute(
                """SELECT title
                FROM tracks WHERE artist = ? COLLATE NOCASE
                GROUP BY title
                ORDER BY title
                LIMIT ?""", (artist, limit)
            ).fetchall()
        return [r["title"] for r in rows]

    def _extract_name(self, text: str) -> str:
    # supports: "Yellow", 'Yellow', Yellow
        m = re.search(r'"([^"]+)"|\'([^\']+)\'|([^\?]+)', text)
        if not m:
            return ""
        for g in m.groups():
            if g:
                return g.strip()
        return ""


    def _playlist_summary(self, pid: str) -> dict:
        with self._get_db() as con:
            # basic counts
            row = con.execute("""
                SELECT COUNT(*) AS n_tracks,
                    COUNT(DISTINCT t.artist) AS n_artists,
                    SUM(t.duration_ms) AS total_ms
                FROM playlist_tracks pt
                JOIN tracks t ON t.track_id = pt.track_id
                WHERE pt.pid = ?
            """, (pid,)).fetchone()
            n_tracks   = row["n_tracks"] or 0
            n_artists  = row["n_artists"] or 0
            total_ms   = row["total_ms"] or 0

            # top artists (by frequency)
            top_artists = con.execute("""
                SELECT t.artist, COUNT(*) AS c
                FROM playlist_tracks pt
                JOIN tracks t ON t.track_id = pt.track_id
                WHERE pt.pid = ?
                GROUP BY t.artist
                ORDER BY c DESC, t.artist ASC
                LIMIT 5
            """, (pid,)).fetchall()

            # top albums (optional – handy when you have many tracks)
            top_albums = con.execute("""
                SELECT COALESCE(t.album, '(unknown)') AS album, COUNT(*) AS c
                FROM playlist_tracks pt
                JOIN tracks t ON t.track_id = pt.track_id
                WHERE pt.pid = ?
                GROUP BY album
                ORDER BY c DESC, album ASC
                LIMIT 5
            """, (pid,)).fetchall()

        return {
            "n_tracks": n_tracks,
            "n_artists": n_artists,
            "total_ms": total_ms,
            "top_artists": [dict(r) for r in top_artists],
            "top_albums": [dict(r) for r in top_albums],
        }

    def _fmt_hms(self, ms: int) -> str:
        s = (ms or 0) // 1000
        m, s = divmod(s, 60)
        h, m = divmod(m, 60)
        return f"{h:d}:{m:02d}:{s:02d}" if h else f"{m:d}:{s:02d}"

    def _top_artists_in_compilation(self, keyword: str, limit: int = 5) -> list[dict]:
        """
        Return artists that appear most often on albums whose name contains `keyword`.
        """
        like = f"%{keyword}%"
        with self._get_db() as con:
            rows = con.execute(
                """
                SELECT t.artist AS artist, COUNT(*) AS c
                FROM tracks t
                WHERE t.album IS NOT NULL AND t.album <> '' AND t.album LIKE ? ESCAPE '\\'
                GROUP BY t.artist
                ORDER BY c DESC, artist ASC
                LIMIT ?
                """,
                (like, limit),
            ).fetchall()
        return [dict(r) for r in rows]

    def _spotify_track_id_from_uri(self, track_uri: str | None) -> str | None:
        # MPD stores URIs as "spotify:track:<id>"
        if not track_uri:
            return None
        m = re.match(r"spotify:track:([A-Za-z0-9]+)", track_uri)
        return m.group(1) if m else None

    def _spotify_embed_html(self, track_uri: str | None, width: int = 380, height: int = 152) -> str | None:
        tid = self._spotify_track_id_from_uri(track_uri)
        if not tid:
            return None
        src = f"https://open.spotify.com/embed/track/{tid}"
        return f'<iframe style="border-radius:12px" src="{src}" width="{width}" height="{height}" frameborder="0" allowtransparency="true" allow="encrypted-media; clipboard-write;"></iframe>'

    def _youtube_search_url(self, artist: str, title: str) -> str:
        q = urllib.parse.quote_plus(f"{artist} {title}")
        return f"https://www.youtube.com/results?search_query={q}"

    def _find_track_exact(self, artist: str, title: str):
        with self._get_db() as con:
            row = con.execute(
                """SELECT track_id, title, artist, album, duration_ms
                FROM tracks
                WHERE title = ? COLLATE NOCASE AND artist = ? COLLATE NOCASE
                LIMIT 1""",
                (title.strip(), artist.strip()),
            ).fetchone()
        return dict(row) if row else None

    def _search_title_ranked_play(self, title: str, pid: str, limit: int = 5) -> list[dict]:
        # reuse your ranked search idea for play-disambiguation
        q = f"%{title}%"
        with self._get_db() as con:
            rows = con.execute("""
                SELECT t.track_id, t.title, t.artist, t.album, t.duration_ms,
                    CASE WHEN LOWER(t.title) = LOWER(?) THEN 3
                            WHEN LOWER(t.title) LIKE LOWER(? || '%') THEN 2
                            WHEN LOWER(t.title) LIKE LOWER(?) THEN 1
                            ELSE 0 END AS title_score,
                    CASE WHEN t.artist IN (
                            SELECT DISTINCT t2.artist FROM tracks t2
                            JOIN playlist_tracks pt2 ON pt2.track_id = t2.track_id
                            WHERE pt2.pid = ?
                    ) THEN 1 ELSE 0 END AS artist_bias
                FROM tracks t
                WHERE LOWER(t.title) LIKE LOWER(?)
                OR LOWER(t.title) = LOWER(?)
                OR LOWER(t.title) LIKE LOWER(? || '%')
                GROUP BY t.track_id
                ORDER BY artist_bias DESC, title_score DESC, t.title ASC
                LIMIT ?
            """, (title, title, q, pid, q, title, title, limit)).fetchall()
        return [dict(r) for r in rows]
    

    def _playlist_track_ids(self, pid: str) -> list[str]:
        with self._get_db() as con:
            rows = con.execute("""
                SELECT t.track_id
                FROM playlist_tracks pt JOIN tracks t ON t.track_id = pt.track_id
                WHERE pt.pid = ?
            """, (pid,)).fetchall()
        return [r["track_id"] for r in rows]

    def _recommend_cooccur(self, pid: str, k: int = 5) -> list[dict]:
        """
        Recommend tracks using co-occurrence counts with the user's current playlist.
        - Uses cooccur(a,b,c) where c is the count of playlists where (a,b) appear together.
        - Ranks by MAX co-occurrence with any seed track, then whether the artist already
        appears in the playlist (small bonus), then title.
        """
        seeds = self._playlist_track_ids(pid)
        if not seeds:
            return []

        placeholders = ",".join("?" * len(seeds))
        with self._get_db() as con:
            # Build neighbor set for all seeds and keep the best co-occurrence per candidate.
            rows = con.execute(f"""
                WITH seed(track_id) AS (
                    SELECT track_id FROM tracks WHERE track_id IN ({placeholders})
                ),
                neigh AS (
                    SELECT 
                        CASE WHEN c.a IN (SELECT track_id FROM seed) THEN c.b ELSE c.a END AS cand_id,
                        c.c AS co_count
                    FROM cooccur c
                    WHERE c.a IN (SELECT track_id FROM seed)
                    OR c.b IN (SELECT track_id FROM seed)
                ),
                best AS (
                    SELECT cand_id, MAX(co_count) AS co_max
                    FROM neigh
                    GROUP BY cand_id
                ),
                dedup AS (
                    SELECT b.cand_id AS track_id, b.co_max
                    FROM best b
                    WHERE b.cand_id NOT IN ({placeholders})   -- do not recommend existing tracks
                )
                SELECT 
                    d.track_id,
                    d.co_max,
                    t.title,
                    t.artist,
                    t.album,
                    -- artist already in playlist?
                    (EXISTS (
                        SELECT 1
                        FROM playlist_tracks pt2
                        JOIN tracks t2 ON t2.track_id = pt2.track_id
                        WHERE pt2.pid = ? AND t2.artist = t.artist
                    )) AS artist_in_pl
                FROM dedup d
                JOIN tracks t ON t.track_id = d.track_id
                ORDER BY d.co_max DESC, artist_in_pl DESC, t.title ASC
                LIMIT ?
            """, (*seeds, *seeds, pid, k)).fetchall()

        recs = []
        for r in rows:
            why = [f"co-occurs with your tracks in **{r['co_max']}** playlists"]
            if r["artist_in_pl"]:
                why.append("same artist already in your playlist")
            recs.append({
                "track_id": r["track_id"],
                "title": r["title"],
                "artist": r["artist"],
                "album": r["album"],
                "score": r["co_max"] + (0.1 if r["artist_in_pl"] else 0.0),
                "why": "; ".join(why),
            })
        return recs

    def _track_by_id(self, track_id: str) -> dict | None:
        with self._get_db() as con:
            row = con.execute("SELECT track_id, title, artist, album FROM tracks WHERE track_id = ?",
                            (track_id,)).fetchone()
        return dict(row) if row else None
    
    # 4.4 4.6
    STOPWORDS = {"a","an","the","and","or","for","with","of","to","in","on","at",
             "my","your","playlist","songs","music","mix","vibes","tracks","track","song"}

    MOOD_MAP = {
        "sad":["sad","heartbreak","melancholy","blue","down"],
        "happy":["happy","joy","feelgood","smile","cheerful"],
        "chill":["chill","lofi","calm","relax","soft","ambient"],
        "energetic":["energetic","hype","intense","pump","power","upbeat"],
        "romance":["love","romance","romantic","date","valentine"],
        "study":["study","focus","concentration","coding","work"],
        "gym":["gym","workout","run","lift","training"],
    }

    def _extract_keywords(self, desc: str) -> list[str]:
        words = re.findall(r"[a-z0-9']+", desc.lower())
        kws = [w for w in words if w not in self.STOPWORDS and len(w) > 2]
        expanded = set(kws)
        for mood, syns in self.MOOD_MAP.items():
            if any(w in kws for w in [mood, *syns]):
                expanded.update([mood, *syns])
        return list(expanded)

    def _infer_length(self, desc: str, default: int = 15) -> int:
        d = desc.lower()
        if any(w in d for w in ["mini","short","quick","snack","brief"]): return 8
        if any(w in d for w in ["long","extended","marathon","deep","all-nighter"]): return 25
        m = re.search(r"(\d+)\s*(min|mins|minute|minutes)", d)
        if m:
            minutes = int(m.group(1))
            avg_sec = 200  # ≈3m20s
            return max(6, min(40, round((minutes*60)/avg_sec)))
        return default

    def _score_tracks_for_desc(self, keywords: list[str], top_k: int = 200) -> list[dict]:
        if not keywords:
            return []
        like_terms = [f"%{k}%" for k in keywords]

        # Build the dynamic pieces
        sel_title_hits = " + ".join(["(LOWER(title)  LIKE LOWER(?)) * 2" for _ in keywords]) or "0"
        sel_artist_hits = " + ".join(["(LOWER(artist) LIKE LOWER(?))"    for _ in keywords]) or "0"
        where_clauses = " OR ".join(
            ["(LOWER(title) LIKE LOWER(?) OR LOWER(artist) LIKE LOWER(?))" for _ in keywords]
        ) or "1=0"

        sql = f"""
            SELECT track_id, title, artist, album,
                ({sel_title_hits} + {sel_artist_hits}) AS s
            FROM tracks
            WHERE {where_clauses}
            ORDER BY s DESC, title ASC
            LIMIT ?
        """

        # Params order must match the placeholders order:
        #  [title hits N] + [artist hits N] + [WHERE title/artist 2N] + [LIMIT 1]
        params = (
            tuple(like_terms) +                 # for sel_title_hits (N)
            tuple(like_terms) +                 # for sel_artist_hits (N)
            tuple(sum(([t, t] for t in like_terms), [])) +  # for WHERE (2N)
            (top_k,)                            # LIMIT
        )

        with self._get_db() as con:
            rows = con.execute(sql, params).fetchall()

            # bonus by MPD playlist names (optional)
            bonus = {}
            if keywords:
                mpd_where = " OR ".join(["LOWER(mp.name) LIKE LOWER(?)" for _ in keywords])
                mpd_sql = f"""
                    SELECT mpt.track_id, COUNT(*) AS c
                    FROM mpd_playlists mp
                    JOIN mpd_playlist_tracks mpt ON mpt.pid = mp.pid
                    WHERE {mpd_where}
                    GROUP BY mpt.track_id
                """
                for tid, cnt in con.execute(mpd_sql, tuple(like_terms)).fetchall():
                    bonus[tid] = cnt

        seen, scored = set(), []
        for tid, title, artist, album, s in rows:
            if tid in seen:
                continue
            seen.add(tid)
            scored.append({
                "track_id": tid,
                "title": title,
                "artist": artist,
                "album": album,
                "score": (s or 0) + bonus.get(tid, 0),
            })
        scored.sort(key=lambda x: (-x["score"], x["title"]))
        return scored


    def _auto_name(self, desc: str, chosen: list[dict]) -> str:
        artists = [c["artist"] for c in chosen[:2]]
        words = [w.capitalize() for w in self._extract_keywords(desc) if w not in self.MOOD_MAP]
        base = " ".join(words[:2]) if words else "Custom"
        return f"{base} • {artists[0]}" if artists else f"{base} Mix"

    # Intents the LLM may return (keep names aligned with your handlers)
    LLM_INTENTS = {
        "add_song",          # args: {artist?, title}
        "remove_song",       # args: {artist?, title}
        "view_playlist",     # args: {}
        "clear_playlist",    # args: {}
        "search",            # args: {query}
        "recommend",         # args: {}
        "pick",              # args: {indices: "1 3" or "2,4"}
        "make_playlist",     # args: {description, name?}
        "summary",           # args: {}
        "play_song",         # args: {artist?, title}
        "who_sings",         # args: {title}
        "album_of",          # args: {title}
        "duration_of",       # args: {title}
        "songs_by",          # args: {artist},
        "use_playlist",      # args: {name}
        "new_playlist",      # args: {name}
        "cover",             # args: {}
        "compilation_query", # args: {keyword}
    }


if __name__ == "__main__":
    platform = FlaskSocketPlatform(MusicCRS)
    platform.start()
    platform.start()
