# backend/simulator_api.py
from __future__ import annotations
import os, sys, json, unicodedata
import traceback

from flask import Flask, request, jsonify

# Make project root importable when running from /backend
sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from musiccrs.musiccrs import MusicCRS
from dialoguekit.core.utterance import Utterance
from dialoguekit.participant.participant import DialogueParticipant


# -------------------- Helpers --------------------

def _normalize_text(s: str) -> str:
    """Fold smart quotes/fullwidth forms and collapse whitespace."""
    if not s:
        return ""
    s = unicodedata.normalize("NFKC", s)
    return " ".join(s.split())


def _parse_request_json() -> dict | None:
    """
    Robust JSON parser:
    1) try Flask's JSON (tolerates correct Content-Type),
    2) fallback: decode raw body as utf-8 (ignore errors), NFKC normalize, json.loads,
    3) as last resort: if it's form-encoded, try 'message' directly.
    """
    # 1) Normal path
    try:
        data = request.get_json(silent=True, force=False)
        if isinstance(data, dict):
            return data
    except Exception:
        pass

    # 2) Raw body -> utf-8 -> normalize -> json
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

    # 3) Form fallback
    if request.form and "message" in request.form:
        return {"message": request.form.get("message", ""), "session_id": request.form.get("session_id", "default")}

    return None


# -------------------- Capture connector --------------------

class CaptureConnector:
    """Minimal connector that captures the agent's latest reply text."""
    def __init__(self):
        self.last_text: str | None = None

    def register_agent_utterance(self, annotated_utterance):
        self.last_text = getattr(annotated_utterance, "text", None)

    def register_user_utterance(self, annotated_utterance):
        # Not needed for this API
        pass


# -------------------- Flask app --------------------

app = Flask(__name__)
app.config["JSON_AS_ASCII"] = False  # keep utf-8 in responses

# One agent per session id
_agents: dict[str, MusicCRS] = {}

def get_agent(session_id: str, use_llm: bool) -> MusicCRS:
    ag = _agents.get(session_id)
    if ag is None:
        ag = MusicCRS(use_llm=use_llm)
        ag._dialogue_connector = CaptureConnector()
        _agents[session_id] = ag
    # Safety: ensure connector still present
    if getattr(ag, "_dialogue_connector", None) is None:
        ag._dialogue_connector = CaptureConnector()
    return ag


@app.route("/health", methods=["GET"])
def health():
    return jsonify({"ok": True}), 200


@app.route("/simulate", methods=["POST"])
def simulate():
    """
    Accepts:
      JSON (preferred):
        {"message":"add Beyonce: Crazy In Love", "session_id":"u1"}
      or form:
        message=...&session_id=u1

    Returns:
        {"reply":"...", "session_id":"u1"}
    """
    data = _parse_request_json()
    if not isinstance(data, dict):
        return jsonify({"error": "Invalid JSON"}), 400

    session_id = _normalize_text((data.get("session_id") or "default").strip()) or "default"
    user_msg   = _normalize_text((data.get("message")    or "").strip())
    if not user_msg:
        return jsonify({"error": "Missing 'message'"}), 400

    # Toggle LLM via env (defaults to True)
    use_llm = (os.getenv("SIM_USE_LLM", "true").lower() in ("1", "true", "yes", "y"))

    try:
        agent = get_agent(session_id, use_llm=use_llm)

        # Feed the agent a single user turn
        utt = Utterance(user_msg, participant=DialogueParticipant.USER)
        agent.receive_utterance(utt)

        reply = agent._dialogue_connector.last_text or "(no response)"
        return jsonify({"reply": reply, "session_id": session_id})
    
    except Exception as e:
        # Log the full traceback for debugging
        print(f"ERROR processing message: {user_msg}", file=sys.stderr)
        print(traceback.format_exc(), file=sys.stderr)
        
        # Return a friendly error message to the client
        error_msg = f"Sorry, I encountered an error processing your request: {str(e)}"
        return jsonify({
            "reply": error_msg, 
            "session_id": session_id,
            "error": True,
            "error_type": type(e).__name__
        }), 200  # Still return 200 so client can parse JSON


if __name__ == "__main__":
    # IMPORTANT: disable reloader to avoid duplicate route registration
    port = int(os.getenv("SIM_PORT", "6000"))
    app.run(host="127.0.0.1", port=port, debug=True, use_reloader=False)