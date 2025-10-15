# backend/simulator_api.py
from __future__ import annotations

import os
import sys
import json
import time
import re
import unicodedata
from typing import Dict

from flask import Flask, request, jsonify

# --- Make project root importable when running from /backend ---
sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from musiccrs.musiccrs import MusicCRS
from dialoguekit.core.utterance import Utterance
from dialoguekit.participant.participant import DialogueParticipant


# ===================== Utils =====================

_TAG_RE = re.compile(r"<[^>]+>")

def _normalize_text(s: str) -> str:
    """Fold smart quotes/fullwidth forms and collapse whitespace."""
    if not s:
        return ""
    s = unicodedata.normalize("NFKC", s)
    return " ".join(s.split())

def strip_html(s: str) -> str:
    if not s:
        return ""
    return _TAG_RE.sub("", s).replace("&nbsp;", " ").strip()

def _parse_request_json() -> dict | None:
    """
    Robust JSON parser:
      1) try Flask's JSON (silent),
      2) fallback: decode raw body as utf-8, NFKC normalize, json.loads,
      3) fallback for form posts (?message=...&session_id=...).
    Always returns a dict or None.
    """
    try:
        data = request.get_json(silent=True, force=False)
        if isinstance(data, dict):
            return data
    except Exception:
        pass

    try:
        raw = request.get_data(cache=False) or b""
        if raw:
            txt = raw.decode("utf-8", errors="ignore")
            txt = unicodedata.normalize("NFKC", txt)
            data = json.loads(txt)
            if isinstance(data, dict):
                return data
    except Exception:
        pass

    if request.form and "message" in request.form:
        return {
            "message": request.form.get("message", ""),
            "session_id": request.form.get("session_id", "default"),
        }
    return None


# ===================== Minimal connector to capture replies =====================

class CaptureConnector:
    """Captures the latest agent reply text so the API can return it."""
    def __init__(self):
        self.last_text: str | None = None

    def register_agent_utterance(self, annotated_utterance):
        self.last_text = getattr(annotated_utterance, "text", None)

    def register_user_utterance(self, annotated_utterance):
        # Not needed for this API
        pass


# ===================== Flask app =====================

app = Flask(__name__)
app.config["JSON_AS_ASCII"] = False  # keep utf-8 in responses

# One agent per session id (so each simulated user keeps their own state)
_agents: Dict[str, MusicCRS] = {}
_turn_counters: Dict[str, int] = {}  # session_id -> turn index

def get_agent(session_id: str, use_llm: bool) -> MusicCRS:
    ag = _agents.get(session_id)
    if ag is None:
        ag = MusicCRS(use_llm=use_llm)
        ag._dialogue_connector = CaptureConnector()
        _agents[session_id] = ag
    if getattr(ag, "_dialogue_connector", None) is None:
        ag._dialogue_connector = CaptureConnector()
    return ag


# ===================== Routes =====================

@app.route("/health", methods=["GET"])
def health():
    return jsonify({"status": "ok"}), 200


@app.route("/simulate", methods=["POST"])
def simulate():
    """
    POST body (JSON preferred, but tolerant):
      {
        "session_id": "u1",          # optional (defaults to "default")
        "message": "add Beyonce: Crazy In Love"
      }

    Response (always JSON):
      {
        "status": "ok",
        "session_id": "u1",
        "turn_id": 3,
        "latency_ms": 42.1,
        "reply_html": "✅ Added: Beyoncé — Crazy In Love",
        "reply_text": "✅ Added: Beyoncé — Crazy In Love"
      }
    """
    t0 = time.perf_counter()
    data = None
    try:
        data = _parse_request_json()
        if not isinstance(data, dict):
            return jsonify({"status": "error", "error": "invalid_json"}), 400

        session_id = _normalize_text((data.get("session_id") or "default").strip()) or "default"
        user_msg   = _normalize_text((data.get("message")    or "").strip())
        if not user_msg:
            return jsonify({"status": "error", "error": "missing_message", "session_id": session_id}), 400

        # Turn counter
        _turn_counters[session_id] = _turn_counters.get(session_id, 0) + 1
        turn_id = _turn_counters[session_id]

        # Toggle LLM via env var (defaults True)
        use_llm = os.getenv("SIM_USE_LLM", "true").lower() in ("1", "true", "yes", "y")
        agent = get_agent(session_id, use_llm=use_llm)

        # Feed one user turn
        utt = Utterance(user_msg, participant=DialogueParticipant.USER)
        agent.receive_utterance(utt)

        reply_html = agent._dialogue_connector.last_text or "(no response)"
        reply_text = strip_html(reply_html)

        latency_ms = round((time.perf_counter() - t0) * 1000, 1)
        return jsonify({
            "status": "ok",
            "session_id": session_id,
            "turn_id": turn_id,
            "latency_ms": latency_ms,
            "reply_html": reply_html,
            "reply_text": reply_text,
        }), 200

    except Exception as e:
        # Log stack trace to server console; return JSON to client
        import traceback
        traceback.print_exc()
        latency_ms = round((time.perf_counter() - t0) * 1000, 1)
        sid = "unknown"
        try:
            if isinstance(data, dict):
                sid = data.get("session_id", "unknown")
        except Exception:
            pass
        return jsonify({
            "status": "error",
            "session_id": sid,
            "latency_ms": latency_ms,
            "error": type(e).__name__,
            "detail": str(e),
        }), 500


@app.route("/reset", methods=["POST"])
def reset():
    """
    Reset one session or all sessions.
    Body:
      {}                     -> clears ALL sessions
      {"session_id":"u1"}    -> clears ONLY u1
    """
    try:
        data = _parse_request_json() or {}
    except Exception:
        data = {}
    sid = (data.get("session_id") or "").strip()
    if not sid:
        _agents.clear()
        _turn_counters.clear()
        return jsonify({"status": "ok", "cleared": "all"}), 200
    else:
        _agents.pop(sid, None)
        _turn_counters.pop(sid, None)
        return jsonify({"status": "ok", "cleared": sid}), 200


if __name__ == "__main__":
    # IMPORTANT: disable reloader to avoid duplicate route registration
    port = int(os.getenv("SIM_PORT", "6000"))
    app.run(host="127.0.0.1", port=port, debug=True, use_reloader=False)
