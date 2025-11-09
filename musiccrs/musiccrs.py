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

OLLAMA_HOST = "https://ollama.ux.uis.no"
OLLAMA_MODEL = "llama3.3:70b"
OLLAMA_API_KEY = ""
DB_PATH = Path("backend/db/mpd.sqlite")

_INTENT_OPTIONS = Intent("OPTIONS")

class MusicCRS(Agent):
    def __init__(self, use_llm: bool = True):
        super().__init__(id="MusicCRS")
        self._pending = None
        if use_llm:
            self._llm = ollama.Client(
                host=OLLAMA_HOST,
                headers={"Authorization": f"Bearer {OLLAMA_API_KEY}"},
            )
        else:
            self._llm = None
        self._playlist = []

    def welcome(self) -> None:
        utterance = AnnotatedUtterance(
            "Hello, I'm MusicCRS. What are you in the mood for?",
            participant=DialogueParticipant.AGENT,
        )
        self._dialogue_connector.register_agent_utterance(utterance)

    def goodbye(self) -> None:
        utterance = AnnotatedUtterance(
            "It was nice talking to you. Bye",
            dialogue_acts=[DialogueAct(intent=self.stop_intent)],
            participant=DialogueParticipant.AGENT,
        )
        self._dialogue_connector.register_agent_utterance(utterance)

    def receive_utterance(self, utterance: Utterance) -> None:
        response = ""
        dialogue_acts = []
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
            
            # ENHANCED: "except the one by Artist" - NO QUOTES REQUIRED
            m_exc_artist = re.search(
                r"\b(add|choose|take|select)\s+(?:all|them|these)?\s*(?:except|but not|without)\s+(?:the\s+)?(?:one|ones|track|tracks|song|songs)?\s*(?:by|from)\s+([^.,;\n]+?)(?:\s*$|[.,;])",
                text_lc, re.IGNORECASE
            )
            if m_exc_artist:
                artist = m_exc_artist.group(2).strip(' "\'"')
                return f"pick EXCEPT_ARTIST:{artist}"
            
            # ENHANCED: "except Title" - NO QUOTES REQUIRED  
            m_exc_title = re.search(
                r"\b(add|choose|take|select)\s+(?:all|them|these)?\s*(?:except|but not|without)\s+([^.,;\n]+?)(?:\s*$|[.,;])",
                text_lc, re.IGNORECASE
            )
            if m_exc_title:
                potential = m_exc_title.group(2).strip(' "\'"')
                # Check if it's "except the one/track by" pattern (already handled above)
                if not re.search(r"\b(one|ones|track|tracks|song|songs)\s*(?:by|from)\b", potential, re.IGNORECASE):
                    return f"pick EXCEPT_TITLE:{potential}"
            
            
            # ENHANCED: "add the first N" variations
            m_first = re.search(
                r"\b(add|choose|take|select)\s+(?:the\s+)?(?:first|top)\s+(\d+|one|two|three|four|five|six|seven|eight|nine|ten)\b",
                text_lc
            )
            if m_first:
                n = _ordinal_to_int(m_first.group(2))
                if n and n > 0:
                    idxs = " ".join(str(i) for i in range(1, min(n, len(options)) + 1))
                    return f"pick {idxs}"
            
            # ENHANCED: "add the last N"
            m_last = re.search(
                r"\b(add|choose|take|select)\s+(?:the\s+)?last\s+(\d+|one|two|three|four|five)\b",
                text_lc
            )
            if m_last:
                n = _ordinal_to_int(m_last.group(2))
                if n and n > 0:
                    start = max(1, len(options) - n + 1)
                    idxs = " ".join(str(i) for i in range(start, len(options) + 1))
                    return f"pick {idxs}"
            
            # ENHANCED: "add 1 and 3" or "add 1, 2, and 5"
            m_nums = re.search(
                r"\b(add|choose|take|select)\s+([\d,\s]+(?:\s+and\s+\d+)?)\b",
                text_lc
            )
            if m_nums:
                nums_str = m_nums.group(2)
                nums_str = nums_str.replace("and", " ").replace(",", " ")
                return f"pick {nums_str}"
            
            # ENHANCED: "don't add any" variations
            if re.search(r"\b(don't|do\s*not|never)\s+(add|include|want)|\b(add|include)\s+(none|nothing|no\s+songs?)|\b(skip|pass)\s+(them|these|all|it)?\b", text_lc):
                return "pick none"
            
            # ENHANCED: "add all" variations
            if re.search(r"\b(add|choose|take|select)\s+(all(\s+of\s+(them|these|those|it))?|them\s+all|these\s+all|everything|every\s+one)\b", text_lc):
                return "pick ALL"
            
            # For play_by_title kind
            if kind == "play_by_title":
                if re.search(r"\bplay\s+(the\s+)?first\b", text_lc) or re.search(r"\bplay\s+1\b", text_lc):
                    return "selectp 1"
                m_play_by = re.search(r"\bplay\s+(?:the\s+)?(?:one|track|song)\s+by\s+([^.,;\n]+)", text_lc)
                if m_play_by:
                    artist = m_play_by.group(1).strip(' "\'"')
                    idx = _find_index_by_artist(options, artist)
                    if idx:
                        return f"selectp {idx}"
            
            return None

        def _norm_artist(self, artist: str) -> str:
            """Normalize artist name for comparison."""
            if not artist:
                return ""
            # Remove "The" prefix
            txt = re.sub(r"^the\s+", "", artist.lower().strip())
            # Remove special characters
            txt = re.sub(r"[^\w\s']", "", txt)
            # Normalize whitespace
            txt = re.sub(r"\s+", " ", txt).strip()
            return txt
        
        def _find_index_by_artist(options: list[dict], artist: str) -> int | None:
            """Find index (1-based) of first track by given artist in options."""
            norm_artist = self._norm_artist(artist)
            for i, opt in enumerate(options, 1):
                if self._norm_artist(opt.get("artist", "")) == norm_artist:
                    return i
            return None

        _routed = _route_nl_selection_if_any()
        if _routed:
            self.receive_utterance(Utterance(_routed, participant=DialogueParticipant.USER))
            return

        if utterance.text.startswith("/info"):
            response = self._info()
        elif re.fullmatch(r"\s*(hello|hi|hey|hellow)[!.?]*\s*", text_lc):
            response = "Hello! 👋 I'm MusicCRS — ready to build you a playlist. What are you in the mood for?"
            dialogue_acts = []
        elif utterance.text.startswith("/ask_llm "):
            prompt = utterance.text[9:]
            response = self._ask_llm(prompt)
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
                    annotations=[SlotValueAnnotation("option", option) for option in options],
                )
            ]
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
                    annotations=[SlotValueAnnotation("option", option) for option in options],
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
                lines = [f"{i+1}. {r['artist']} — {r['title']}<br/><i>{r['why']}</i>" for i, r in enumerate(recs)]
                response = "🎯 **Recommended for you**<br/>" + "<br/><br/>".join(lines) + "<br/><br/>Type `pick 1 3` (space/comma) to add selections."
                opts = [f"add {r['artist']}: {r['title']}" for r in recs]
                dialogue_acts = [DialogueAct(intent=_INTENT_OPTIONS, annotations=[SlotValueAnnotation("option", o) for o in opts])]
        elif utterance.text.strip().lower() == "/pending":
            p = self._get_pending()
            response = f"Pending: {p!r}"
            dialogue_acts = []
        elif utterance.text.strip().lower().startswith("pick"):
            pending = self._get_pending()
            allowed_kinds = {"recs", "search_results", "add_by_title"}
            if not pending or pending.get("kind") not in allowed_kinds:
                response = "Nothing to pick. Try `recommend`, `/search <q>`, or `add <title>` first."
                dialogue_acts = []
            else:
                raw = utterance.text.strip()[len("pick"):].strip()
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
            mname = re.search(r'\bas\s+"([^"]+)"', text, flags=re.IGNORECASE)
            explicit_name = mname.group(1).strip() if mname else None
            if explicit_name:
                text = re.sub(r'\bas\s+"[^"]+"', "", text, flags=re.IGNORECASE)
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



                # Pattern: "can you add Song Name" / "please add Song Name"
        elif re.match(r"^\s*(can you|could you|please|would you)\s+add\s+", utterance.text.strip(), re.IGNORECASE):
            text = re.sub(r"^\s*(can you|could you|please|would you)\s+add\s+", "add ", utterance.text.strip(), flags=re.IGNORECASE)
            self.receive_utterance(Utterance(text, participant=DialogueParticipant.USER))
            return

        # Pattern: "I want to add Song Name" / "I'd like to add"
        elif re.match(r"^\s*(i want to|i'd like to|i would like to)\s+add\s+", utterance.text.strip(), re.IGNORECASE):
            text = re.sub(r"^\s*(i want to|i'd like to|i would like to)\s+add\s+", "add ", utterance.text.strip(), flags=re.IGNORECASE)
            self.receive_utterance(Utterance(text, participant=DialogueParticipant.USER))
            return

        # Pattern: "put Song Name in my playlist" / "include Song Name"
        elif re.match(r"^\s*(put|include)\s+(.+?)\s+(in|to|into)\s+(my|the)?\s*playlist", utterance.text.strip(), re.IGNORECASE):
            m = re.match(r"^\s*(put|include)\s+(.+?)\s+(in|to|into)\s+(my|the)?\s*playlist", utterance.text.strip(), re.IGNORECASE)
            song_part = m.group(2).strip()
            routed = f"add {song_part}"
            self.receive_utterance(Utterance(routed, participant=DialogueParticipant.USER))
            return


        elif re.match(r"^add\s+[^:]+$", utterance.text.strip(), re.IGNORECASE):
            title = utterance.text.strip()[len("add "):].strip()
            title = self._normalize_text(title)
            pid = self._active_pid()
            candidates = self._search_title_ranked(title, pid=pid, limit=5)
            if not candidates:
                candidates = self._search_title_fuzzy(title, limit=5)
            elif len(candidates) == 1:
                t = candidates[0]
                self._add_track(pid, t["track_id"])
                response = f"✅ Added: {t['artist']} — {t['title']}"
                dialogue_acts = []
                self._clear_pending()
            else:
                self._set_pending("add_by_title", candidates)
                lines = [f"{i+1}. {t['artist']} — {t['title']}" + (f"  ({t['album']})" if t.get('album') else "")
                        for i, t in enumerate(candidates)]
                response = f"Found multiple matches for **{title}**. Please type `select 1-5`:<br/>" + "<br/>".join(lines)
                dialogue_acts = []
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
                    dialogue_acts = [
                        DialogueAct(
                            intent=_INTENT_OPTIONS,
                            annotations=[SlotValueAnnotation("option", opt) for opt in options],
                        )
                    ]

        # Pattern: "remove Song by Artist"
        elif re.match(r"^\s*remove\s+(.+?)\s+by\s+(.+)$", utterance.text.strip(), re.IGNORECASE):
            m = re.match(r"^\s*remove\s+(.+?)\s+by\s+(.+)$", utterance.text.strip(), re.IGNORECASE)
            title = self._normalize_text(m.group(1).strip())
            artist = self._normalize_text(m.group(2).strip())
            routed = f"remove {artist}: {title}"
            self.receive_utterance(Utterance(routed, participant=DialogueParticipant.USER))
            return

        # Pattern: "remove all except Title"
        elif re.match(r"^\s*remove\s+all\s+except\s+(.+)$", utterance.text.strip(), re.IGNORECASE):
            m = re.match(r"^\s*remove\s+all\s+except\s+(.+)$", utterance.text.strip(), re.IGNORECASE)
            text = self._normalize_text(m.group(1).strip())
            pid = self._active_pid()
            tracks = self._playlist_tracks(pid)
            kept = []
            removed = []
            
            # Try to detect whether it's an artist or title
            # (You can refine this later)
            for t in tracks:
                title_match = self._simplify_title(t["title"]) == self._simplify_title(text)
                artist_match = self._simplify_title(t["artist"]) == self._simplify_title(text)
                if title_match or artist_match:
                    kept.append(t)
                else:
                    self._remove_track(pid, t["artist"], t["title"])
                    removed.append(t)
            if kept:
                response = "🧹 Removed all songs except " + ", ".join(
                    [f"{t['artist']} — {t['title']}" for t in kept]
                )
            else:
                response = f"No songs matching '{text}' were found to keep."
            dialogue_acts = []

        # Pattern: "remove all except songs by Artist"
        elif re.match(r"^\s*remove\s+all\s+except\s+(songs\s+)?by\s+(.+)$", utterance.text.strip(), re.IGNORECASE):
            m = re.match(r"^\s*remove\s+all\s+except\s+(songs\s+)?by\s+(.+)$", utterance.text.strip(), re.IGNORECASE)
            artist = self._normalize_text(m.group(2).strip())
            pid = self._active_pid()
            tracks = self._playlist_tracks(pid)
            kept = []
            removed = []
            
            for t in tracks:
                if self._simplify_title(t["artist"]) == self._simplify_title(artist):
                    kept.append(t)
                else:
                    self._remove_track(pid, t["artist"], t["title"])
                    removed.append(t)
            
            if kept:
                response = f"🧹 Removed all songs except those by {artist}."
            else:
                response = f"No songs by '{artist}' found to keep."
            dialogue_acts = []

        # === ENHANCED NLP REMOVE PATTERNS ===
        # Pattern: "remove Song Name" (just title)
        elif re.match(r"^\s*remove\s+[^:]+$", utterance.text.strip(), re.IGNORECASE) and ":" not in utterance.text:
            title = utterance.text.strip()[len("remove "):].strip()
            title = self._normalize_text(title)
            pid = self._active_pid()
            # Search in current playlist
            tracks = self._playlist_tracks(pid)
            matches = [t for t in tracks if self._simplify_title(t["title"]) == self._simplify_title(title)]
            
            if not matches:
                # Fuzzy match
                matches = [t for t in tracks if self._simplify_title(title) in self._simplify_title(t["title"])]
            
            if len(matches) == 1:
                t = matches[0]
                n = self._remove_track(pid, t["artist"], t["title"])
                response = f"🗑️ Removed: {t['artist']} — {t['title']}" if n else f"Failed to remove {t['title']}"
                dialogue_acts = []
            elif len(matches) > 1:
                lines = [f"{i+1}. {t['artist']} — {t['title']}" for i, t in enumerate(matches)]
                response = f"Multiple matches for '{title}' in your playlist. Use `remove Artist: Title`:<br/>" + "<br/>".join(lines)
                dialogue_acts = []
            else:
                response = f"'{title}' not found in your playlist."
                dialogue_acts = []


        # Pattern: "delete/take out Song Name"
        elif re.match(r"^\s*(delete|take out|get rid of)\s+", utterance.text.strip(), re.IGNORECASE):
            text = re.sub(r"^\s*(delete|take out|get rid of)\s+", "remove ", utterance.text.strip(), flags=re.IGNORECASE)
            self.receive_utterance(Utterance(text, participant=DialogueParticipant.USER))
            return
        
        elif utterance.text.lower().startswith("add "):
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
            m = re.match(r'^new\s+playlist\s+"([^"]+)"\s*$', utterance.text.strip(), re.IGNORECASE) \
                or re.match(r"^new\s+playlist\s+(.+)$", utterance.text.strip(), re.IGNORECASE)
            if not m:
                response = 'Usage: new playlist "Name"'
            else:
                name = m.group(1).strip()
                self._set_active_playlist(name)
                response = f'🆕 Created & using playlist: **{self._active_name()}**'
        elif utterance.text.lower().startswith("use playlist"):
            m = re.match(r'^use\s+playlist\s+"([^"]+)"\s*$', utterance.text.strip(), re.IGNORECASE) \
                or re.match(r"^use\s+playlist\s+(.+)$", utterance.text.strip(), re.IGNORECASE)
            if not m:
                response = 'Usage: use playlist "Name"'
            else:
                name = m.group(1).strip()
                self._set_active_playlist(name)
                response = f'✅ Now using playlist: **{self._active_name()}**'
        elif utterance.text.lower().strip() == "playlists":
            pls = self._list_playlists()
            active = self._active_name()
            if not pls:
                response = 'You have no playlists yet. Create one with: new playlist "My Mix"'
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
                response = "No static covers found. Add a few images to `backend/static/covers/` (jpg/png) and try `/cover` again."
                dialogue_acts = []
            else:
                data_url = self._file_to_data_url(cover_path)
                response = f"🖼️ **Cover for '{pname}'**<br/><img src=\"{data_url}\" alt=\"cover\" style=\"max-width: 480px; border-radius: 12px;\"/>"
                dialogue_acts = []
        elif re.match(r"^\s*who\s+(sings|is\s+the\s+artist\s+of)\s+", utterance.text.strip(), re.IGNORECASE):
            title = self._extract_name(utterance.text.split("of")[-1] if "artist of" in utterance.text.lower() else utterance.text)
            title = title.replace("who sings", "").strip().strip("?").strip('"\' ')
            if not title:
                response = 'Try: who sings "Yellow"?'
            else:
                artists = self._artists_for_title(title)
                if not artists:
                    response = f"I couldn't find an artist for '{title}'."
                else:
                    response = f"Artist(s) for **{title}**:<br/>" + "<br/>".join(artists)
        elif re.match(r"^\s*(what|which)\s+album\s+is\s+", utterance.text.strip(), re.IGNORECASE):
            title = self._extract_name(utterance.text)
            if not title:
                response = 'Try: what album is "Yellow" on?'
            else:
                albums = self._albums_for_title(title)
                if not albums:
                    response = f"I couldn't find an album for '{title}'."
                else:
                    response = f"Album(s) for **{title}**:<br/>" + "<br/>".join(albums)
        elif re.match(r"^\s*(list\s+songs\s+by|songs\s+by)\s+", utterance.text.strip(), re.IGNORECASE):
            artist = utterance.text.lower().split("by", 1)[-1].strip().strip('"\' ?')
            if not artist:
                response = 'Try: list songs by "Coldplay"'
            else:
                titles = self._songs_by_artist(artist, limit=20)
                if not titles:
                    response = f"No songs found by '{artist}'."
                else:
                    response = f"Songs by **{artist}**:<br/>" + "<br/>".join(titles)

        # === ENHANCED Q&A PATTERNS (R5.4) - 10+ variations ===

        # WHO SINGS variations (5 patterns)
        elif re.match(r"^\s*(who\s+(sings|performs|does|sang|recorded)|who's\s+the\s+artist|who\s+is\s+the\s+artist)\s+", utterance.text.strip(), re.IGNORECASE):
            # Extract title from various patterns
            text_lower = utterance.text.lower()
            title = None
            
            # Pattern: "who sings Yellow"
            if "sings" in text_lower or "performs" in text_lower or "does" in text_lower:
                title = re.sub(r"^\s*(who\s+(sings|performs|does|sang|recorded))\s+", "", utterance.text.strip(), flags=re.IGNORECASE)
            # Pattern: "who's the artist of Yellow" / "who is the artist for Yellow"
            elif "artist" in text_lower:
                m = re.search(r"artist\s+(of|for|on)\s+(.+)", text_lower)
                if m:
                    title = m.group(2)
            
            title = title.strip().strip('?"\'') if title else ""
            
            if not title:
                response = 'Try: "who sings Yellow" or "who is the artist of Yellow"'
                dialogue_acts = []
            else:
                title = self._normalize_text(title)
                artists = self._artists_for_title(title)
                if not artists:
                    response = f"I couldn't find an artist for '{title}'."
                else:
                    response = f"Artist(s) for **{title}**:<br/>" + "<br/>".join(artists)
                dialogue_acts = []

        # ALBUM variations (3 patterns)
        elif re.match(r"^\s*(what|which)\s+album", utterance.text.strip(), re.IGNORECASE):
            text_lower = utterance.text.lower()
            title = None
            
            # Pattern: "what album is Yellow on"
            m = re.search(r"album\s+(is|has|contains)\s+(.+?)\s+(on|in|from)", text_lower)
            if m:
                title = m.group(2)
            # Pattern: "which album has Yellow"
            elif "has" in text_lower or "contains" in text_lower:
                m = re.search(r"(has|contains)\s+(.+)", text_lower)
                if m:
                    title = m.group(2)
            # Pattern: "what album Yellow"
            else:
                title = re.sub(r"^\s*(what|which)\s+album\s+(is|has|contains)?\s*", "", utterance.text.strip(), flags=re.IGNORECASE)
            
            title = title.strip().strip('?"\'') if title else ""
            
            if not title:
                response = 'Try: "what album is Yellow on"'
                dialogue_acts = []
            else:
                title = self._normalize_text(title)
                albums = self._albums_for_title(title)
                if not albums:
                    response = f"I couldn't find an album for '{title}'."
                else:
                    response = f"Album(s) for **{title}**:<br/>" + "<br/>".join(albums)
                dialogue_acts = []

        # DURATION variations (4 patterns)
        elif re.match(r"^\s*(how\s+long|what's\s+the\s+length|what\s+is\s+the\s+duration|duration\s+of)", utterance.text.strip(), re.IGNORECASE):
            text_lower = utterance.text.lower()
            title = None
            
            # Pattern: "how long is Yellow"
            m = re.search(r"(how\s+long|length|duration)\s+(is|of)\s+(.+)", text_lower)
            if m:
                title = m.group(3)
            # Pattern: "what's the length of Yellow"
            else:
                title = re.sub(r"^\s*(how\s+long|what's\s+the\s+length|what\s+is\s+the\s+duration|duration\s+of)\s+", "", utterance.text.strip(), flags=re.IGNORECASE)
            
            title = title.strip().strip('?"\'') if title else ""
            
            if not title:
                response = 'Try: "how long is Yellow"'
                dialogue_acts = []
            else:
                title = self._normalize_text(title)
                ms = self._duration_for_title(title)
                if not ms:
                    response = f"I couldn't find a duration for '{title}'."
                else:
                    response = f"**{title}** is {self._format_ms(ms)}."
                dialogue_acts = []

        # SONGS BY ARTIST variations (4 patterns)
        elif re.match(r"^\s*(list|show|what|which)\s+(songs?|tracks?|music)", utterance.text.strip(), re.IGNORECASE):
            text_lower = utterance.text.lower()
            artist = None
            
            # Pattern: "list songs by Coldplay"
            m = re.search(r"(songs?|tracks?|music)\s+by\s+(.+)", text_lower)
            if m:
                artist = m.group(2)
            # Pattern: "show me Coldplay songs"
            elif re.search(r"show\s+me\s+(.+?)\s+(songs?|tracks?|music)", text_lower):
                m = re.search(r"show\s+me\s+(.+?)\s+(songs?|tracks?|music)", text_lower)
                artist = m.group(1)
            # Pattern: "what songs does Coldplay have"
            elif "does" in text_lower or "has" in text_lower:
                m = re.search(r"(does|has)\s+(.+?)\s+(have|sing)", text_lower)
                if m:
                    artist = m.group(2)
            
            artist = artist.strip().strip('?"\'') if artist else ""
            
            if not artist:
                response = 'Try: "list songs by Coldplay" or "show me Coldplay songs"'
                dialogue_acts = []
            else:
                artist = self._normalize_text(artist)
                titles = self._songs_by_artist(artist, limit=20)
                if not titles:
                    response = f"No songs found by '{artist}'."
                else:
                    response = f"Songs by **{artist}**:<br/>" + "<br/>".join(titles)
                dialogue_acts = []

        # GENERAL SEARCH variations (2 patterns)
        elif re.match(r"^\s*(find|search\s+for|look\s+for|search)\s+", utterance.text.strip(), re.IGNORECASE):
            query = re.sub(r"^\s*(find|search\s+for|look\s+for|search)\s+", "", utterance.text.strip(), flags=re.IGNORECASE)
            query = query.strip().strip('?"\'')
            routed = f"/search {query}"
            self.receive_utterance(Utterance(routed, participant=DialogueParticipant.USER))
            return
        elif utterance.text.strip().lower() in {"/qa", "qa help", "/qa help"}:
            response = (
                "Q/A I can answer:\n"
                '- who sings "<title>"?\n'
                '- what/which album is "<title>" on?\n'
                '- how long is "<title>"?\n'
                '- list songs by "<artist>"'
            )
        elif utterance.text.strip().lower() in {"summary", "/summary"}:
            pid = self._active_pid()
            pname = self._active_name()
            stats = self._playlist_summary(pid)
            if stats["n_tracks"] == 0:
                response = f"Playlist **{pname}** is empty. Try `/search <q>` then `add Artist: Title`."
                dialogue_acts = []
            else:
                ta = "<br/>".join([f"{i+1}. {row['artist']} ({row['c']})" for i, row in enumerate(stats["top_artists"])]) or "—"
                talb = "<br/>".join([f"{i+1}. {row['album']} ({row['c']})" for i, row in enumerate(stats["top_albums"])]) or "—"
                response = (
                    f"📊 **Summary — {pname}**<br/>"
                    f"- Tracks: **{stats['n_tracks']}**<br/>"
                    f"- Unique artists: **{stats['n_artists']}**<br/>"
                    f"- Total duration: **{self._fmt_hms(stats['total_ms'])}**<br/><br/>"
                    f"**Top artists**<br/>{ta}<br/><br/>"
                    f"**Top albums**<br/>{talb}"
                )
                dialogue_acts = []
        elif re.match(r"^/comp\s+.+", utterance.text.strip(), re.IGNORECASE):
            keyword = utterance.text.strip()[len("/comp"):].strip().strip('"\' ')
            results = self._top_artists_in_compilation(keyword, limit=5)
            if not results:
                response = f"No matches for albums containing **{keyword}**."
            else:
                lines = [f"{i+1}. {r['artist']} ({r['c']})" for i, r in enumerate(results)]
                response = f"🏷️ **Top artists in albums containing “{keyword}”**<br/>" + "<br/>".join(lines)
            dialogue_acts = []
        elif re.match(r".*appears\s+most\s+often\s+in\s+['\"].+['\"]\s+albums\??", utterance.text.strip(), re.IGNORECASE):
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
                    response = f"🥇 **{top['artist']}** appears most often ({top['c']} tracks) in albums containing **{keyword}**.<br/>Others: {more}"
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
            response = f"Host: {OLLAMA_HOST}<br/>Model: {OLLAMA_MODEL}<br/>API key: {'✅ ' + masked if OLLAMA_API_KEY else '❌ missing'}"
            dialogue_acts = []
        else:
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
                    self.receive_utterance(Utterance(routed_text, participant=DialogueParticipant.USER))
                    return
                else:
                    response = "I tried to interpret that but need a bit more detail (e.g., “add Artist: Title”)."

        self._dialogue_connector.register_agent_utterance(
            AnnotatedUtterance(
                response,
                participant=DialogueParticipant.AGENT,
                dialogue_acts=dialogue_acts,
            )
        )

    def _info(self) -> str:
        return "I am MusicCRS, a conversational recommender system for music."

    def _ask_llm(self, prompt: str) -> str:
        if not self._llm:
            return "The agent is not configured to use an LLM"
        llm_response = self._llm.generate(
            model=OLLAMA_MODEL,
            prompt=prompt,
            options={"stream": False, "temperature": 0.7, "max_tokens": 100},
        )
        return f"LLM response: {llm_response['response']}"

    def _options(self, options: list[str]) -> str:
        return "Here are some options:\n<ol>\n" + "\n".join([f"<li>{option}</li>" for option in options]) + "</ol>\n"

    def _get_db(self):
        con = sqlite3.connect(DB_PATH)
        con.row_factory = sqlite3.Row
        return con

    def _search_tracks(self, query: str, limit: int = 5) -> list[dict]:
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
        pid = re.sub(r"[^a-z0-9\-]+", "-", name.lower()).strip("-") or "default"
        with self._get_db() as con:
            con.execute("INSERT OR IGNORE INTO playlists(pid, name) VALUES(?,?)", (pid, name))
        return pid

    def _active_pid(self) -> str:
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
        pid = self._slug(name)
        with self._get_db() as con:
            con.execute("INSERT OR IGNORE INTO playlists(pid, name) VALUES(?,?)", (pid, name))
        return pid

    def _set_active_playlist(self, name: str):
        pid = self._ensure_playlist(name)
        self._active = {"pid": pid, "name": name}

    def _active_pid(self) -> str:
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
        idx = abs(hash(pid)) % len(files)
        return files[idx]

    def _file_to_data_url(self, path: Path) -> str:
        mime, _ = mimetypes.guess_type(path.name)
        if not mime:
            mime = "image/png"
        b = path.read_bytes()
        b64 = base64.b64encode(b).decode("ascii")
        return f"data:{mime};base64,{b64}"

    def _playlist_artists(self, pid: str) -> set[str]:
        with self._get_db() as con:
            rows = con.execute("""
                SELECT DISTINCT t.artist
                FROM tracks t
                JOIN playlist_tracks pt ON pt.track_id = t.track_id
                WHERE pt.pid = ?
            """, (pid,)).fetchall()
        return {r["artist"] for r in rows}

    def _search_title_ranked(self, title: str, pid: str, limit: int = 5) -> list[dict]:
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
        self._pending = {"kind": kind, "options": options}

    def _get_pending(self):
        return getattr(self, "_pending", None)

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
        m = re.search(r'"([^"]+)"|\'([^\']+)\'|([^\?]+)', text)
        if not m:
            return ""
        for g in m.groups():
            if g:
                return g.strip()
        return ""

    def _playlist_summary(self, pid: str) -> dict:
        with self._get_db() as con:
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
            top_artists = con.execute("""
                SELECT t.artist, COUNT(*) AS c
                FROM playlist_tracks pt
                JOIN tracks t ON t.track_id = pt.track_id
                WHERE pt.pid = ?
                GROUP BY t.artist
                ORDER BY c DESC, t.artist ASC
                LIMIT 5
            """, (pid,)).fetchall()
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
        seeds = self._playlist_track_ids(pid)
        if not seeds:
            return []
        placeholders = ",".join("?" * len(seeds))
        with self._get_db() as con:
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
                    WHERE b.cand_id NOT IN ({placeholders})
                )
                SELECT 
                    d.track_id,
                    d.co_max,
                    t.title,
                    t.artist,
                    t.album,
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
            avg_sec = 200
            return max(6, min(40, round((minutes*60)/avg_sec)))
        return default

    def _score_tracks_for_desc(self, keywords: list[str], top_k: int = 200) -> list[dict]:
        if not keywords:
            return []
        like_terms = [f"%{k}%" for k in keywords]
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
        params = (
            tuple(like_terms) +
            tuple(like_terms) +
            tuple(sum(([t, t] for t in like_terms), [])) +
            (top_k,)
        )
        with self._get_db() as con:
            rows = con.execute(sql, params).fetchall()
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
        try:
            url = OLLAMA_HOST.rstrip("/") + "/api/chat"
            headers = {"Authorization": f"Bearer {OLLAMA_API_KEY}", "Content-Type": "application/json"}
            payload = {"model": OLLAMA_MODEL, "messages": messages, "stream": False}
            if num_predict or temperature is not None:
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
            print(f"LLM Error: {e}")
            return None

    LLM_INTENT_LIST = [
        "add_song","remove_song","view_playlist","clear_playlist","search",
        "recommend","pick","make_playlist","summary","play_song",
        "who_sings","album_of","duration_of","songs_by",
        "use_playlist","new_playlist","cover","compilation_query", "list_playlists"
    ]

    def _nlu_llm(self, user_text: str) -> dict | None:
        system = (
    "You are a music assistant router. Convert each user message into ONE JSON command.\n"
    "Respond with STRICT JSON only (no markdown, no code fences, no extra text).\n"
    "Schema: {\"intent\":\"<intent>\", \"args\":{...}}\n\n"
    "Intents (choose exactly one): "
    + ", ".join(self.LLM_INTENT_LIST) + "\n\n"
    "General rules:\n"
    "- Extract titles/artists without quotes. Strip trailing punctuation and filler words.\n"
    "- Prefer the clearest single intent if the user asks multiple things.\n"
    "- If the user selection refers to the most recent list of candidates (e.g., 'add the first two', 'remove #3', 'add them except Yellow'), use intent \"pick\".\n"
    "- Indices are 1-based; allow 'first', 'second', 'third', 'last', ranges like '2 to 5', and '#3'.\n"
    "- For exceptions, use exclude fields: exclude_artist / exclude_title. For keeping everything else, use indices:\"ALL\".\n\n"
    "Intent-specific mapping and examples:\n"
    "- ADD SONG → {\"intent\":\"add_song\",\"args\":{\"title\":\"<title>\",\"artist\":\"<artist>?\"}}\n"
    "  Examples:\n"
    "   add Yellow → {\"intent\":\"add_song\",\"args\":{\"title\":\"Yellow\"}}\n"
    "   add Yellow by Coldplay → {\"intent\":\"add_song\",\"args\":{\"title\":\"Yellow\",\"artist\":\"Coldplay\"}}\n"
    "   can you add Stairway to Heaven → {\"intent\":\"add_song\",\"args\":{\"title\":\"Stairway to Heaven\"}}\n\n"
    "- REMOVE SONG → {\"intent\":\"remove_song\",\"args\":{\"title\":\"<title>\",\"artist\":\"<artist>?\"}}\n"
    "  Examples:\n"
    "   remove Yellow → {\"intent\":\"remove_song\",\"args\":{\"title\":\"Yellow\"}}\n"
    "   delete Bohemian Rhapsody by Queen → {\"intent\":\"remove_song\",\"args\":{\"title\":\"Bohemian Rhapsody\",\"artist\":\"Queen\"}}\n\n"
    "- VIEW PLAYLIST → {\"intent\":\"view_playlist\",\"args\":{}}\n"
    "  Examples: show my playlist; what’s in my playlist; view playlist\n\n"
    "- CLEAR PLAYLIST → {\"intent\":\"clear_playlist\",\"args\":{}}\n"
    "  Examples: clear playlist; empty the playlist; wipe my playlist\n\n"
    "- SEARCH → {\"intent\":\"search\",\"args\":{\"query\":\"<free text>\"}}\n"
    "  Examples: search love; find songs named Yellow; look up The Weeknd creepin\n\n"
    "- RECOMMEND → {\"intent\":\"recommend\",\"args\":{}}\n"
    "  Examples: recommend something; give me similar songs\n\n"
    "- PICK (select from current candidates or the last result set) → {\"intent\":\"pick\",\"args\":{...}}\n"
    "  Supported args:\n"
    "    - indices: \"1 2 3\" | \"ALL\" | \"first\" | \"last\" | \"2 to 5\" | \"#3\"\n"
    "    - exclude_artist: \"<artist>\" (e.g., add all except Metallica)\n"
    "    - exclude_title: \"<title>\" (e.g., add them except Yellow)\n"
    "  Examples:\n"
    "    add the first two → {\"intent\":\"pick\",\"args\":{\"indices\":\"1 2\"}}\n"
    "    add number 3 → {\"intent\":\"pick\",\"args\":{\"indices\":\"3\"}}\n"
    "    add tracks 2 to 5 → {\"intent\":\"pick\",\"args\":{\"indices\":\"2 to 5\"}}\n"
    "    add all → {\"intent\":\"pick\",\"args\":{\"indices\":\"ALL\"}}\n"
    "    add none → {\"intent\":\"pick\",\"args\":{}}\n"
    "    add all except Metallica → {\"intent\":\"pick\",\"args\":{\"exclude_artist\":\"Metallica\"}}\n"
    "    remove all except Yellow → {\"intent\":\"pick\",\"args\":{\"exclude_title\":\"Yellow\"}}\n"
    "    remove number 2 → {\"intent\":\"pick\",\"args\":{\"indices\":\"2\"}}\n"
    "    add the rest except the one by Metallica → {\"intent\":\"pick\",\"args\":{\"exclude_artist\":\"Metallica\"}}\n\n"
    "- MAKE PLAYLIST → {\"intent\":\"make_playlist\",\"args\":{\"description\":\"<desc>\",\"name\":\"<name>?\"}}\n"
    "  Examples: make a chill study playlist; make playlist 'Gym Vibes'\n\n"
    "- PLAY SONG → {\"intent\":\"play_song\",\"args\":{\"title\":\"<title>\",\"artist\":\"<artist>?\"}}\n"
    "  Examples: play Yellow; play Creepin by Metro Boomin\n\n"
    "- Q&A (who_sings / album_of / duration_of / songs_by):\n"
    "  who_sings → {\"intent\":\"who_sings\",\"args\":{\"title\":\"<title>\"}}\n"
    "  album_of  → {\"intent\":\"album_of\",\"args\":{\"title\":\"<title>\"}}\n"
    "  duration_of → song or playlist:\n"
    "     how long is Yellow → {\"intent\":\"duration_of\",\"args\":{\"title\":\"Yellow\"}}\n"
    "     how long is my playlist → {\"intent\":\"duration_of\",\"args\":{\"scope\":\"playlist\"}}\n"
    "  songs_by → {\"intent\":\"songs_by\",\"args\":{\"artist\":\"<artist>\"}}\n\n"
    "- PLAYLISTS: use an existing or create a new one\n"
    "  use_playlist → {\"intent\":\"use_playlist\",\"args\":{\"name\":\"<name>\"}}\n"
    "  new_playlist → {\"intent\":\"new_playlist\",\"args\":{\"name\":\"<name>\"}}\n"
    "  list_playlists → {\"intent\":\"list_playlists\",\"args\":{}}\n\n"
    "- OTHER:\n"
    "  cover (album/single artwork) → {\"intent\":\"cover\",\"args\":{\"title\":\"<title>\",\"artist\":\"<artist>?\"}}\n"
    "  compilation_query (free-form info queries) → {\"intent\":\"compilation_query\",\"args\":{\"keyword\":\"<text>\"}}\n"
    "  summary (summarize current state) → {\"intent\":\"summary\",\"args\":{}}\n\n"
    "Handle natural paraphrases (e.g., delete/take out/get rid of = remove; find/look up = search; how long/length/duration = duration_of). "
    "If unclear, choose the closest intent and include the best-guess args."
)

        user = f"User: {user_text}\nReturn JSON now."
        resp = self._llm_chat(
            messages=[{"role":"system","content":system},{"role":"user","content":user}],
            num_predict=200, temperature=0.0
        )
        if not resp:
            return None
        resp = resp.strip()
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
            160: " ",
        }
        s = s.translate(table)
        s = re.sub(r"\s+", " ", s).strip()
        return s

    def _simplify_title(self, s: str) -> str:
        """Simplify title by removing parentheses, brackets, featuring info, special chars."""
        if not s:
            return ""
        txt = s
        
        # Remove content in parentheses and brackets
        txt = re.sub(r"\([^)]*\)", " ", txt)
        txt = re.sub(r"\[[^\]]*\]", " ", txt)
        txt = re.sub(r"\{[^\}]*\}", " ", txt)
        
        # Remove featuring/with variations
        txt = re.sub(r"\b(feat\.?|ft\.?|featuring|with|w/)\b.*$", " ", txt, flags=re.IGNORECASE)
        
        # Normalize text (handles smart quotes, etc.)
        txt = self._normalize_text(txt)
        
        # Remove ALL special characters except apostrophes and spaces
        txt = re.sub(r"[^\w\s']", " ", txt)
        
        # Normalize whitespace
        txt = re.sub(r"\s+", " ", txt).strip()
        
        return txt.lower()
    

    def _title_tokens(self, s: str) -> list[str]:
        simp = self._simplify_title(s)
        toks = [t for t in re.findall(r"[a-z0-9']+", simp) if len(t) > 1]
        seen, out = set(), []
        for t in toks:
            if t not in seen:
                seen.add(t); out.append(t)
        return out

    def _search_title_fuzzy(self, title: str, limit: int = 5) -> list[dict]:
        toks = self._title_tokens(title)
        if not toks:
            return []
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
