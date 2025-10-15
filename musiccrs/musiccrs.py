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
import os, json, requests


# OLLAMA_HOST = os.getenv("OLLAMA_HOST", "https://ollama.ux.uis.no")
# OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "llama3.3:70b")
# OLLAMA_API_KEY = os.getenv("OLLAMA_API_KEY", "sk-93a52adf3aed4fa9a71b3fa428aa540c")  
OLLAMA_HOST = "https://ollama.ux.uis.no"
OLLAMA_MODEL = "llama3.3:70b"
OLLAMA_API_KEY = "sk-93a52adf3aed4fa9a71b3fa428aa540c"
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

        # --- NL selection router for R5.2 across recs/search/add/play ---
        text_raw = utterance.text.strip()
        text_lc = text_raw.lower()
        pending = self._get_pending()

        def _ordinal_to_int(tok: str) -> int | None:
            ORD = {"one":1,"two":2,"three":3,"four":4,"five":5,"six":6,"seven":7,"eight":8,"nine":9,"ten":10}
            if tok.isdigit():
                try: return int(tok)
                except: return None
            return ORD.get(tok)

        def _route_nl_selection_if_any() -> str | None:
            if not pending or "kind" not in pending:
                return None
            kind = pending.get("kind")
            options = pending.get("options") or pending.get("recs") or []
            if not options:
                return None

            # ------- CHECK EXCEPT FIRST (artist or title), allow 'execpt' typo -------
            # add/choose/take (all|them|these)? (except|execpt) ... by <artist>
            m_exc_artist = re.search(
                r"\b(add|choose|take)\s+(?:all|them|these)?\s*(?:except|execpt)\s+(?:the\s+)?(?:one|track)?\s*by\s+([^.,;\n]+)",
                text_lc
            )
            if m_exc_artist:
                artist = m_exc_artist.group(2).strip(' "\'')
                return f"pick EXCEPT_ARTIST:{artist}"

            # add/choose/take (all|them|these)? (except|execpt) <title>
            m_exc_title = re.search(
                r"\b(add|choose|take)\s+(?:all|them|these)?\s*(?:except|execpt)\s+([^.,;\n]+)",
                text_lc
            )
            if m_exc_title:
                title = m_exc_title.group(2).strip(' "\'')
                return f"pick EXCEPT_TITLE:{title}"

            # ---------------------- ADD ALL (only if no EXCEPT) ----------------------
            if re.search(r"\b(add|choose|take)\s+(all(\s+of\s+them)?|them\s+all|these\s+all|everything)\b", text_lc):
                return "pick ALL"

            # ---------------------- ADD FIRST N --------------------------------------
            m_first = re.search(
                r"\b(add|choose|take)\s+(?:the\s+)?first\s+(\d+|one|two|three|four|five|six|seven|eight|nine|ten)\b",
                text_lc
            )
            if m_first:
                n = _ordinal_to_int(m_first.group(2))
                if n and n > 0:
                    idxs = " ".join(str(i) for i in range(1, min(n, len(options)) + 1))
                    return f"pick {idxs}"

            # ---------------------- NO SONGS -----------------------------------------
            if re.search(r"\b(don't|do\s*not)\s+add\b|\badd\s+none\b|\bskip\b|\bno\s*songs\b|\badd\s+nothing\b", text_lc):
                return "pick none"

            # ---------------------- PLAY DISAMBIG (kept as before) -------------------
            if kind == "play_by_title":
                if re.search(r"\bplay\s+(the\s+)?first\b", text_lc) or re.search(r"\bplay\s+1\b", text_lc):
                    return "selectp 1"
                m_play_by = re.search(r"\bplay\s+(the\s+)?(one|track)\s+by\s+([^.,;\n]+)", text_lc)
                if m_play_by:
                    artist = m_play_by.group(3).strip(' "\'')
                    idx = _find_index_by_artist(options, artist)
                    if idx:
                        return f"selectp {idx}"

            return None


        _routed = _route_nl_selection_if_any()
        if _routed:
            self.receive_utterance(Utterance(_routed, participant=DialogueParticipant.USER))
            return
        # --- end NL selection router ---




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

        # elif re.match(r"^pick\s+[\d,\s]+$", utterance.text.strip(), re.IGNORECASE):
        #     pending = self._get_pending()
        #     if not pending or pending.get("kind") != "recs":
        #         response = "Nothing to pick. Try `recommend` first."
        #         dialogue_acts = []
        #     else:
        #         nums = re.split(r"[,\s]+", utterance.text.strip().split(" ",1)[1])
        #         idxs = sorted({int(n) for n in nums if n.isdigit()})
        #         recs = pending["options"] if "options" in pending else pending["recs"] if "recs" in pending else pending["options"] if "options" in pending else pending["options"]
        #         # Normalize structure depending on how you stored pending
        #         recs = pending.get("options") or pending.get("recs") or pending["options"] if "options" in pending else pending
        #         added = []
        #         pid = self._active_pid()
        #         for i in idxs:
        #             if 1 <= i <= len(pending["options" if "options" in pending else "recs"]):
        #                 r = (pending.get("options") or pending["recs"])[i-1]
        #                 self._add_track(pid, r["track_id"])
        #                 added.append(f"{r['artist']} — {r['title']}")
        #         if added:
        #             response = "✅ Added:<br/>" + "<br/>".join(added)
        #         else:
        #             response = "No valid indices. Example: `pick 1 3`"
        #         dialogue_acts = []
        #         self._clear_pending()

        elif utterance.text.strip().lower().startswith("pick"):
            pending = self._get_pending()
            allowed_kinds = {"recs", "search_results", "add_by_title"}
            if not pending or pending.get("kind") not in allowed_kinds:
                response = "Nothing to pick. Try `recommend`, `/search <q>`, or `add <title>` first."
                dialogue_acts = []
            else:
                # accepted forms:
                #   pick 1 3
                #   pick 1,3,5
                #   pick ALL
                #   pick EXCEPT_ARTIST:Metallica   (case-insensitive)
                raw = utterance.text.strip()[len("pick"):].strip()
                
                # Allow explicit "no picks" in natural language
                if re.fullmatch(r"(?i)(none|no|skip|nothing|no\s*songs)", raw):
                    self._clear_pending()
                    response = "Okay, I won’t add any of those."
                    dialogue_acts = []
                    self._dialogue_connector.register_agent_utterance(
                        AnnotatedUtterance(response, participant=DialogueParticipant.AGENT, dialogue_acts=dialogue_acts)
                    )
                    return

                options = pending.get("options") or pending.get("recs") or []
                pid = self._active_pid()
                added = []

                if re.fullmatch(r"(?i)all", raw):
                    chosen = options
                elif raw.upper().startswith("EXCEPT_ARTIST:"):
                    ex = raw.split(":", 1)[1].strip().lower()
                    chosen = [r for r in options if r.get("artist", "").lower() != ex]
                elif raw.upper().startswith("EXCEPT_TITLE:"):
                    ex = raw.split(":", 1)[1].strip().lower()
                    chosen = [r for r in options if r.get("title", "").lower() != ex]
                else:
                    nums = re.split(r"[,\s]+", raw)
                    idxs = sorted({int(n) for n in nums if n.isdigit()})
                    chosen = [options[i-1] for i in idxs if 1 <= i <= len(options)]

                for r in chosen:
                    self._add_track(pid, r["track_id"])
                    added.append(f"{r['artist']} — {r['title']}")

                if added:
                    response = "✅ Added:<br/>" + "<br/>".join(added)
                else:
                    response = "No valid picks. Examples: `pick 1 3`, `pick ALL`, `pick EXCEPT_ARTIST:Metallica`"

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
                "- `/cover` → Generate a cover image for the current playlist",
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
            title = self._normalize_text(title)
            pid = self._active_pid()

            candidates = self._search_title_ranked(title, pid=pid, limit=5)
            if not candidates:
                candidates = self._search_title_fuzzy(title, limit=5)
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
                    self._set_pending("search_results", results)
                    options = [f"{i+1}. {r['artist']} — {r['title']}" for i, r in enumerate(results)]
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
                artist, title = self._normalize_text(artist), self._normalize_text(title)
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
                artist, title = self._normalize_text(artist), self._normalize_text(title)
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
            artist, title = self._normalize_text(artist), self._normalize_text(title)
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
            title = self._normalize_text(title)
            pid = self._active_pid()
            cands = self._search_title_ranked_play(title, pid, limit=5)
            if not cands:
                cands = self._search_title_fuzzy(title, limit=5)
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

        elif utterance.text.strip().lower() == "/llmtest":
            msg = self._llm_chat(
                [{"role":"user","content":"Say hello in one short sentence."}],
                num_predict=40, temperature=0.0
            )
            response = msg or "❌ No response from LLM"
            dialogue_acts = []

        elif utterance.text.strip().lower() == "/llminfo":
            masked = (OLLAMA_API_KEY[:6] + "…" + OLLAMA_API_KEY[-4:]) if OLLAMA_API_KEY else "❌"
            response = (
                f"Host: {OLLAMA_HOST}<br/>"
                f"Model: {OLLAMA_MODEL}<br/>"
                f"API key: {'✅ ' + masked if OLLAMA_API_KEY else '❌ missing'}"
            )
            dialogue_acts = []

        else:
            # LLM-based NL fallback (one call per turn)
            parsed = self._nlu_llm(utterance.text)
            if not parsed:
                response = "I'm sorry, I don't understand that command."
            else:
                intent = (parsed.get("intent") or "").strip()
                args = parsed.get("args") or {}
                routed_text = None

                if intent == "add_song":
                    title, artist = args.get("title"), args.get("artist")
                    if title and artist: routed_text = f"add {artist}: {title}"
                    elif title:          routed_text = f"add {title}"
                elif intent == "remove_song":
                    title, artist = args.get("title"), args.get("artist")
                    if title and artist: routed_text = f"remove {artist}: {title}"
                    # (optional) else route to a remove-by-title flow if you add one
                elif intent == "view_playlist":
                    routed_text = "view"
                elif intent == "clear_playlist":
                    routed_text = "clear"
                elif intent == "search":
                    q = args.get("query");            routed_text = f"/search {q}" if q else None
                elif intent == "recommend":
                    routed_text = "recommend"
                elif intent == "pick":
                    if args.get("indices") == "ALL":
                        routed_text = "pick ALL"
                    elif args.get("exclude_artist"):
                        routed_text = f"pick EXCEPT_ARTIST:{args['exclude_artist']}"
                    else:
                        idx = (args.get("indices") or "").strip()
                        routed_text = f"pick {idx}" if idx else None
                elif intent == "make_playlist":
                    desc = args.get("description"); name = args.get("name")
                    if desc and name: routed_text = f'make playlist "{desc}" as "{name}"'
                    elif desc:        routed_text = f'make playlist "{desc}"'
                elif intent == "summary":
                    routed_text = "summary"
                elif intent == "play_song":
                    title, artist = args.get("title"), args.get("artist")
                    if title and artist: routed_text = f"play {artist}: {title}"
                    elif title:          routed_text = f"play {title}"
                elif intent == "who_sings":
                    t = args.get("title");            routed_text = f'who sings "{t}"' if t else None
                elif intent == "album_of":
                    t = args.get("title");            routed_text = f'what album is "{t}" on?' if t else None
                elif intent == "duration_of":
                    t = args.get("title");            routed_text = f'how long is "{t}"?' if t else None
                elif intent == "songs_by":
                    a = args.get("artist");           routed_text = f'list songs by "{a}"' if a else None
                elif intent == "use_playlist":
                    n = args.get("name");             routed_text = f'use playlist "{n}"' if n else None
                elif intent == "new_playlist":
                    n = args.get("name");             routed_text = f'new playlist "{n}"' if n else None
                elif intent == "cover":
                    routed_text = "/cover"
                elif intent == "compilation_query":
                    kw = args.get("keyword");         routed_text = f"/comp {kw}" if kw else None

                if routed_text:
                    # Re-enter once with the synthesized command (no second LLM call)
                    self.receive_utterance(Utterance(routed_text, participant=DialogueParticipant.USER))
                    return
                else:
                    response = "I tried to interpret that but need a bit more detail (e.g., “add Artist: Title”)."


        # else:
        #     response = "I'm sorry, I don't understand that command."

        self._dialogue_connector.register_agent_utterance(
            AnnotatedUtterance(
                response,
                participant=DialogueParticipant.AGENT,
                dialogue_acts=dialogue_acts,
            )
        )

        # self._dialogue_connector.register_agent_utterance(
        #     AnnotatedUtterance(response, participant=DialogueParticipant.AGENT)
        # )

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
        artist = self._normalize_text(artist)
        title  = self._normalize_text(title)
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
        title  = self._normalize_text(title)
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
        if not row:
            fuzzy = self._search_title_fuzzy(title, limit=1)
            if fuzzy:
                return fuzzy[0]
        return dict(row) if row else None

    def _search_title_ranked_play(self, title: str, pid: str, limit: int = 5) -> list[dict]:
        # reuse your ranked search idea for play-disambiguation
        title = self._normalize_text(title)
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

    def _llm_chat(self, messages: list[dict], num_predict: int = 160, temperature: float = 0.0) -> str | None:
        """
        Single call to Ollama /api/chat. Returns assistant text or None on error.
        One call per turn max.
        """
        try:
            url = OLLAMA_HOST.rstrip("/") + "/api/chat"
            headers = {
                "Authorization": f"Bearer {OLLAMA_API_KEY}",
                "Content-Type": "application/json",
            }
            payload = {
                "model": OLLAMA_MODEL,
                "messages": messages,
                "stream": False,
            }
            
            # Add options only if you need them (optional)
            if num_predict or temperature:
                payload["options"] = {}
                if num_predict:
                    payload["options"]["num_predict"] = num_predict
                if temperature is not None:
                    payload["options"]["temperature"] = temperature
            
            r = requests.post(url, headers=headers, json=payload, timeout=20)
            r.raise_for_status()
            data = r.json()
            return (data.get("message") or {}).get("content")
        except Exception as e:
            print(f"LLM Error: {e}")  # Debug
            return None

        
    LLM_INTENT_LIST = [
        "add_song","remove_song","view_playlist","clear_playlist","search",
        "recommend","pick","make_playlist","summary","play_song",
        "who_sings","album_of","duration_of","songs_by",
        "use_playlist","new_playlist","cover","compilation_query"
    ]

    def _nlu_llm(self, user_text: str) -> dict | None:
        """
        Ask the LLM to convert free text into ONE JSON command: {intent, args}.
        Returns dict or None if parse fails.
        """
        system = (
            "You are a router. Convert the user's music message to ONE JSON command only.\n"
            "Respond with STRICT JSON (no code fences, no extra text).\n"
            "Schema: {\"intent\":\"<one_of: " + ",".join(self.LLM_INTENT_LIST) + ">\", \"args\":{...}}\n"
            "Guidelines:\n"
            "- add/remove a track: add_song/remove_song with {title, artist?}\n"
            "- if artist missing, include only {title} (the bot will disambiguate)\n"
            "- search: search {query}\n"
            "- recommend current: recommend {}\n"
            "- selection: 'add the first two' -> pick {indices:\"1 2\"}; 'add all' -> pick {indices:\"ALL\"}; "
            "  'add them except the one by Metallica' -> pick {exclude_artist:\"Metallica\"}\n"
            "- make playlist from description: make_playlist {description, name?}\n"
            "- summary: summary {}\n"
            "- play: play_song {title, artist?}\n"
            "- Q/A: who_sings/album_of/duration_of/songs_by with {title} or {artist}\n"
            "- switch/new playlist: use_playlist/new_playlist with {name}\n"
            "- cover image: cover {}\n"
            "- compilation query like “most often in 'Best of 90s' albums”: compilation_query {keyword}\n"
            "- if the user says “add none / skip / don't add any”, emit pick {} (no indices)"

            "If unclear, choose the closest single intent."
        )
        user = f"User: {user_text}\nReturn JSON now."

        resp = self._llm_chat(
            messages=[{"role":"system","content":system},{"role":"user","content":user}],
            num_predict=200, temperature=0.0
        )
        if not resp: 
            return None
        # Some models prefix/suffix—be strict but forgiving
        resp = resp.strip()
        # Remove possible markdown fences (just in case)
        if resp.startswith("```"):
            resp = resp.strip("`")
            if resp.startswith("json"):
                resp = resp[4:].strip()
        try:
            data = json.loads(resp)
            if isinstance(data, dict) and "intent" in data and "args" in data:
                return data
        except Exception:
            return None
        return None


    def _normalize_text(self, s: str) -> str:
        if not s:
            return s
        table = {
            ord("’"): "'",
            ord("‘"): "'",
            ord("“"): '"',
            ord("”"): '"',
            ord("—"): "-",
            ord("–"): "-",
            160: " ",  # NBSP
        }
        s = s.translate(table)
        s = re.sub(r"\s+", " ", s).strip()
        return s

    def _simplify_title(self, s: str) -> str:
        """Remove (…)/(…) content, featuring clauses, punctuation; collapse spaces."""
        if not s:
            return ""
        txt = s
        # remove bracket/paren groups
        txt = re.sub(r"\([^)]*\)", " ", txt)
        txt = re.sub(r"\[[^\]]*\]", " ", txt)
        # remove featuring clauses like feat., ft., with (and variants)
        txt = re.sub(r"\b(feat\.?|ft\.?|with)\b.*$", " ", txt, flags=re.IGNORECASE)
        # unify quotes/dashes, then strip punctuation
        txt = self._normalize_text(txt)
        txt = re.sub(r"[^\w\s']", " ", txt)  # keep letters/digits/space/apostrophe
        txt = re.sub(r"\s+", " ", txt).strip()
        return txt.lower()

    def _title_tokens(self, s: str) -> list[str]:
        """Tokenize simplified title into distinct nontrivial tokens."""
        simp = self._simplify_title(s)
        toks = [t for t in re.findall(r"[a-z0-9']+", simp) if len(t) > 1]
        # keep unique order
        seen, out = set(), []
        for t in toks:
            if t not in seen:
                seen.add(t); out.append(t)
        return out

    def _search_title_fuzzy(self, title: str, limit: int = 5) -> list[dict]:
        """
        Fallback: find tracks whose titles contain ALL tokens (case-insensitive).
        """
        toks = self._title_tokens(title)
        if not toks:
            return []
        # Build AND chain of LIKEs
        where = " AND ".join([f"LOWER(title) LIKE LOWER(?)" for _ in toks])
        params = tuple(f"%{t}%" for t in toks)
        with self._get_db() as con:
            rows = con.execute(f"""
                SELECT track_id, title, artist, album, duration_ms
                FROM tracks
                WHERE {where}
                ORDER BY title ASC
                LIMIT ?
            """, (*params, limit)).fetchall()
        return [dict(r) for r in rows]


if __name__ == "__main__":
    platform = FlaskSocketPlatform(MusicCRS)
    platform.start()
