# app.py — Room 76
"""
Main Flask web application for Room 76 — AI-powered Zoom Poll Automator.
Provides OAuth2 flow, REST API, WebSocket live feed, and all HTML routes.
"""

import os
import base64
import json
import time
import secrets
import threading
import logging
import webbrowser
from datetime import timedelta, datetime
from typing import Optional
from io import BytesIO
from pathlib import Path

try:
    import requests
except ImportError:
    requests = None  # type: ignore

from flask import (
    Flask, redirect, url_for, session, request,
    render_template, flash, jsonify, send_file, abort,
)
from flask_sock import Sock
from dotenv import load_dotenv
from rich.console import Console

import config
from audio_capture import list_audio_devices
from ai_notes import AINotesGenerator
from meeting_recorder import MeetingRecorder
from run_loop import run_loop

# ── Logging ────────────────────────────────────────────────────────────────────
Path("logs").mkdir(exist_ok=True)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler("logs/room76.log"),
    ],
)
log = logging.getLogger("room76")
console = Console()

# ── App bootstrap ──────────────────────────────────────────────────────────────
app = Flask(__name__, template_folder="templates", static_folder="static")

load_dotenv()

# Auto-generate Flask secret key if not set
if not os.getenv("FLASK_SECRET_KEY"):
    secret = secrets.token_hex(32)
    with open(".env", "a") as f:
        f.write(f"\nFLASK_SECRET_KEY={secret}")
    log.info("Generated new Flask secret key")

app.secret_key = os.getenv("FLASK_SECRET_KEY", secrets.token_hex(32))
app.config["SESSION_TYPE"] = "filesystem"
app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(days=1)
app.config["SESSION_COOKIE_SECURE"] = False
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"

# WebSocket
sock = Sock(app)

# ── Global state ───────────────────────────────────────────────────────────────
automation_thread: Optional[threading.Thread] = None
should_stop = threading.Event()
meeting_recorder: Optional[MeetingRecorder] = None
_ws_clients: list = []           # active WebSocket connections
_ws_lock = threading.Lock()

# Zoom OAuth constants
AUTH_URL = "https://zoom.us/oauth/authorize"
TOKEN_URL = "https://zoom.us/oauth/token"
API_BASE = "https://api.zoom.us/v2"


# ── Helpers ────────────────────────────────────────────────────────────────────

def _broadcast(event: str, data: dict):
    """Send a JSON message to all connected WebSocket clients."""
    msg = json.dumps({"event": event, **data})
    dead = []
    with _ws_lock:
        for ws in _ws_clients:
            try:
                ws.send(msg)
            except Exception:
                dead.append(ws)
        for ws in dead:
            _ws_clients.remove(ws)


def is_token_valid() -> bool:
    """Check if a valid OAuth token exists in the session."""
    if "access_token" not in session:
        return False
    expires_at = session.get("token_expires_at", 0)
    if time.time() >= expires_at:
        console.log("[yellow]OAuth token expired[/]")
        return False
    return True


def refresh_access_token() -> bool:
    """Try to refresh the access token using the refresh token."""
    if "refresh_token" not in session:
        return False
    try:
        resp = requests.post(
            TOKEN_URL,
            auth=(config.CLIENT_ID, config.CLIENT_SECRET),
            data={"grant_type": "refresh_token", "refresh_token": session["refresh_token"]},
            timeout=15,
        )
        resp.raise_for_status()
        info = resp.json()
        session["access_token"] = info["access_token"]
        session["refresh_token"] = info.get("refresh_token", session["refresh_token"])
        session["token_expires_at"] = time.time() + info.get("expires_in", 3600)
        log.info("Access token refreshed")
        return True
    except Exception as e:
        log.error(f"Token refresh error: {e}")
        return False


def clear_oauth_session():
    for key in ("oauth_state", "access_token", "refresh_token", "token_expires_at", "zoom_user"):
        session.pop(key, None)


@app.before_request
def make_session_permanent():
    session.permanent = True


# ── WebSocket endpoint ─────────────────────────────────────────────────────────

@sock.route("/ws")
def websocket(ws):
    """Persistent WebSocket connection for live updates."""
    with _ws_lock:
        _ws_clients.append(ws)
    log.info(f"WebSocket client connected (total={len(_ws_clients)})")
    try:
        while True:
            msg = ws.receive(timeout=60)
            if msg is None:
                break
            # Echo/ping
            try:
                data = json.loads(msg)
                if data.get("type") == "ping":
                    ws.send(json.dumps({"event": "pong"}))
            except Exception:
                pass
    except Exception:
        pass
    finally:
        with _ws_lock:
            if ws in _ws_clients:
                _ws_clients.remove(ws)
        log.info("WebSocket client disconnected")


# ── Routes ─────────────────────────────────────────────────────────────────────

@app.route("/")
def index():
    """Landing page — always accessible. Shows setup guide if not configured."""
    if is_token_valid():
        return redirect(url_for("setup"))

    if "refresh_token" in session:
        if refresh_access_token():
            return redirect(url_for("setup"))
        clear_oauth_session()

    configured = bool(config.CLIENT_ID and config.CLIENT_SECRET)
    return render_template("index.html", authorized=False, configured=configured)


@app.route("/authorize")
def authorize():
    """Initiate the Zoom OAuth2 flow."""
    if not config.CLIENT_ID or not config.CLIENT_SECRET:
        return render_template("error.html", error="Missing Zoom API credentials in .env")

    state = secrets.token_urlsafe(16)
    session["oauth_state"] = state

    params = {
        "response_type": "code",
        "client_id": config.CLIENT_ID,
        "redirect_uri": config.REDIRECT_URI,
        "state": state,
    }
    import urllib.parse
    auth_url = f"{AUTH_URL}?{urllib.parse.urlencode(params)}"
    console.log(f"Redirecting to Zoom OAuth: {auth_url[:80]}…")
    return redirect(auth_url)


@app.route("/oauth/callback")
def oauth_callback():
    """Handle the OAuth2 callback from Zoom."""
    error = request.args.get("error")
    if error:
        desc = request.args.get("error_description", "Unknown error")
        log.error(f"OAuth error: {error} — {desc}")
        return render_template("error.html", error=f"OAuth error: {desc}")

    code = request.args.get("code")
    if not code:
        return render_template("error.html", error="No authorization code returned from Zoom")

    # Exchange code for token
    creds = base64.b64encode(f"{config.CLIENT_ID}:{config.CLIENT_SECRET}".encode()).decode()
    try:
        resp = requests.post(
            TOKEN_URL,
            headers={
                "Authorization": f"Basic {creds}",
                "Content-Type": "application/x-www-form-urlencoded",
            },
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": config.REDIRECT_URI,
            },
            timeout=15,
        )
        resp.raise_for_status()
        info = resp.json()

        session["access_token"] = info["access_token"]
        session["refresh_token"] = info.get("refresh_token", "")
        session["token_expires_at"] = time.time() + info.get("expires_in", 3600)

        # Fetch user profile
        me = requests.get(
            f"{API_BASE}/users/me",
            headers={"Authorization": f"Bearer {info['access_token']}"},
            timeout=10,
        ).json()
        session["zoom_user"] = {
            "display_name": me.get("display_name", "Zoom User"),
            "email": me.get("email", ""),
        }

        log.info(f"OAuth successful for {session['zoom_user']['email']}")
        flash("✅ Connected to Zoom successfully!", "success")
        return redirect(url_for("setup"))

    except Exception as e:
        log.error(f"Token exchange error: {e}", exc_info=True)
        return render_template("error.html", error=f"Failed to get access token: {e}")


@app.route("/logout")
def logout():
    """Revoke tokens and clear session."""
    token = session.get("access_token")
    if token:
        try:
            requests.post(
                "https://zoom.us/oauth/revoke",
                auth=(config.CLIENT_ID, config.CLIENT_SECRET),
                data={"token": token},
                timeout=10,
            )
        except Exception:
            pass
    clear_oauth_session()
    flash("Logged out successfully", "info")
    return redirect(url_for("index"))


@app.route("/setup")
def setup():
    """Setup wizard — choose audio device and enter meeting ID."""
    devices = list_audio_devices()
    user = session.get("zoom_user", {})
    return render_template("setup.html", devices=devices, user=user)


@app.route("/recorder")
def recorder():
    """Audio recorder page — device selection + live waveform."""
    devices = list_audio_devices()
    return render_template("recorder.html", devices=devices)


@app.route("/started")
def started():
    """Active session dashboard — live transcript, polls, AI notes."""
    return render_template("started.html")


@app.route("/config")
def config_page():
    """Configuration editor — view and update .env settings."""
    cfg_values = {
        "CLIENT_ID": config.CLIENT_ID or "",
        "CLIENT_SECRET": "***" if config.CLIENT_SECRET else "",
        "REDIRECT_URI": config.REDIRECT_URI,
        "LLAMA_HOST": config.LLAMA_HOST,
    }
    return render_template("config.html", config=cfg_values)


# ── REST API ───────────────────────────────────────────────────────────────────

@app.route("/api/devices")
def api_devices():
    """List available audio input devices."""
    return jsonify({"devices": list_audio_devices()})


@app.route("/api/status")
def api_status():
    """Return current recorder status."""
    global meeting_recorder
    if meeting_recorder:
        return jsonify(meeting_recorder.status_dict())
    return jsonify({
        "is_recording": False,
        "is_paused": False,
        "session_id": None,
        "elapsed_seconds": 0,
        "transcript_segments": 0,
        "polls_generated": 0,
        "notes_count": 0,
    })


@app.route("/api/start", methods=["POST"])
def api_start():
    """Start recording. Body: {device_index, meeting_id, auto_post_polls}"""
    global meeting_recorder

    if meeting_recorder and meeting_recorder.is_recording:
        return jsonify({"error": "Already recording"}), 409

    data = request.get_json(silent=True) or {}
    device_index = data.get("device_index")
    zoom_meeting_id = data.get("meeting_id", "")
    auto_post = data.get("auto_post_polls", True)
    token = session.get("access_token", "")

    try:
        seg_duration = int(data.get("segment_duration", 30))
        meeting_recorder = MeetingRecorder(
            device_index=device_index,
            zoom_token=token,
            meeting_id=zoom_meeting_id,
            auto_post_polls=auto_post,
            chunk_seconds=seg_duration,
        )

        # Wire callbacks to WebSocket broadcast
        meeting_recorder.on_transcript_update = lambda text, ts: _broadcast(
            "transcript", {"text": text, "timestamp": ts}
        )
        meeting_recorder.on_poll_created = lambda poll: _broadcast("poll", poll)
        meeting_recorder.on_note_generated = lambda note: _broadcast("note", {"text": note})
        meeting_recorder.on_status_change = lambda msg: _broadcast("status", {"message": msg})
        meeting_recorder.on_error = lambda err: _broadcast("error", {"message": err})

        if meeting_recorder.start():
            return jsonify({"ok": True, "session_id": meeting_recorder.session_id})
        else:
            return jsonify({"error": "Failed to start recording — check audio device"}), 500

    except Exception as e:
        log.error(f"Start error: {e}", exc_info=True)
        return jsonify({"error": str(e)}), 500


@app.route("/api/stop", methods=["POST"])
def api_stop():
    """Stop the current recording session."""
    global meeting_recorder
    if not meeting_recorder or not meeting_recorder.is_recording:
        return jsonify({"error": "Not recording"}), 409

    try:
        summary = meeting_recorder.stop()
        return jsonify({
            "ok": True,
            "session_id": meeting_recorder.session_id,
            "summary": summary.to_dict() if summary else None,
        })
    except Exception as e:
        log.error(f"Stop error: {e}", exc_info=True)
        return jsonify({"error": f"Error stopping recording: {str(e)}"}), 500


@app.route("/api/pause", methods=["POST"])
def api_pause():
    """Toggle pause/resume."""
    global meeting_recorder
    if not meeting_recorder:
        return jsonify({"error": "No active session"}), 409
    paused = meeting_recorder.pause()
    return jsonify({"paused": paused})


@app.route("/api/transcript")
def api_transcript():
    """Return full transcript text."""
    global meeting_recorder
    if not meeting_recorder:
        return jsonify({"transcript": "", "segments": []})
    return jsonify({
        "transcript": meeting_recorder.get_transcript_text(),
        "segments": meeting_recorder.full_transcript,
    })


@app.route("/api/polls")
def api_polls():
    """Return all generated polls."""
    global meeting_recorder
    if not meeting_recorder:
        return jsonify({"polls": []})
    return jsonify({"polls": meeting_recorder.get_polls()})


@app.route("/api/notes")
def api_notes():
    """Return live notes."""
    global meeting_recorder
    if not meeting_recorder:
        return jsonify({"notes": []})
    return jsonify({"notes": meeting_recorder.get_live_notes()})


@app.route("/api/start-automation", methods=["POST"])
def api_start_automation():
    """Start the CLI-style continuous automation loop."""
    global automation_thread, should_stop

    if automation_thread and automation_thread.is_alive():
        return jsonify({"error": "Automation already running"}), 409

    data = request.get_json(silent=True) or {}
    device = data.get("device")
    meeting_id = data.get("meeting_id", os.getenv("MEETING_ID", ""))
    token = session.get("access_token", os.getenv("ZOOM_TOKEN", ""))
    duration = int(data.get("segment_duration", 30))

    should_stop.clear()
    automation_thread = threading.Thread(
        target=run_loop,
        args=(device, should_stop),
        kwargs={
            "meeting_id": meeting_id,
            "zoom_token": token,
            "segment_duration": duration,
        },
        daemon=True,
        name="AutomationLoop",
    )
    automation_thread.start()
    return jsonify({"ok": True, "message": "Automation loop started"})


@app.route("/api/stop-automation", methods=["POST"])
def api_stop_automation():
    """Stop the CLI automation loop."""
    global automation_thread, should_stop
    should_stop.set()
    if automation_thread:
        automation_thread.join(timeout=5)
    return jsonify({"ok": True, "message": "Automation loop stopped"})


@app.route("/api/post-poll", methods=["POST"])
def api_post_poll():
    """Manually post a specific poll to Zoom."""
    from poller import post_poll_to_zoom
    data = request.get_json(silent=True) or {}
    token = session.get("access_token", "")
    meeting_id = data.get("meeting_id", "")
    
    global meeting_recorder
    if not meeting_id and meeting_recorder:
        meeting_id = meeting_recorder.meeting_id

    if not token or not meeting_id:
        return jsonify({"error": "Missing Zoom token or meeting ID"}), 400

    result = post_poll_to_zoom(
        meeting_id,
        data.get("title", "Poll"),
        data.get("question", ""),
        data.get("options", []),
        token,
    )
    if result:
        return jsonify({"ok": True, "response": result})
    return jsonify({"error": "Failed to post poll to Zoom"}), 500


@app.route("/api/generate-poll", methods=["POST"])
def api_generate_poll():
    """Generate a poll from posted transcript text (without posting to Zoom)."""
    from poller import generate_poll_from_transcript
    data = request.get_json(silent=True) or {}
    transcript = data.get("transcript", "")

    if not transcript.strip():
        return jsonify({"error": "No transcript provided"}), 400

    title, question, options = generate_poll_from_transcript(transcript)
    if not title:
        return jsonify({"error": "Could not generate poll — check Ollama is running"}), 500

    return jsonify({
        "title": title,
        "question": question,
        "options": options,
    })


@app.route("/api/export/notes")
def api_export_notes():
    """Export meeting notes as a Markdown file download."""
    global meeting_recorder
    if not meeting_recorder or not meeting_recorder.current_summary:
        return jsonify({"error": "No summary available"}), 404

    md = meeting_recorder.current_summary.to_markdown()
    buf = BytesIO(md.encode("utf-8"))
    buf.seek(0)
    filename = f"room76_notes_{datetime.now().strftime('%Y%m%d_%H%M%S')}.md"
    return send_file(buf, mimetype="text/markdown", as_attachment=True, download_name=filename)


@app.route("/api/export/transcript")
def api_export_transcript():
    """Export transcript as a plain text file."""
    global meeting_recorder
    if not meeting_recorder:
        return jsonify({"error": "No active session"}), 404

    text = meeting_recorder.get_transcript_text()
    buf = BytesIO(text.encode("utf-8"))
    buf.seek(0)
    filename = f"room76_transcript_{datetime.now().strftime('%Y%m%d_%H%M%S')}.txt"
    return send_file(buf, mimetype="text/plain", as_attachment=True, download_name=filename)


@app.route("/api/zoom/meetings")
def api_zoom_meetings():
    """List user's Zoom meetings."""
    token = session.get("access_token")
    if not token:
        return jsonify({"error": "Not authenticated"}), 401
    try:
        resp = requests.get(
            f"{API_BASE}/users/me/meetings",
            headers={"Authorization": f"Bearer {token}"},
            params={"type": "live", "page_size": 20},
            timeout=10,
        )
        return jsonify(resp.json())
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/config/update", methods=["POST"])
def api_config_update():
    """Update .env configuration values."""
    data = request.get_json(silent=True) or {}
    allowed = {"CLIENT_ID", "CLIENT_SECRET", "REDIRECT_URI", "LLAMA_HOST", "FLASK_SECRET_KEY"}

    lines = []
    env_path = Path(".env")
    if env_path.exists():
        lines = env_path.read_text().splitlines()

    for key, value in data.items():
        if key not in allowed:
            continue
        updated = False
        for i, line in enumerate(lines):
            if line.startswith(f"{key}="):
                lines[i] = f"{key}={value}"
                updated = True
                break
        if not updated:
            lines.append(f"{key}={value}")

    env_path.write_text("\n".join(lines))
    config.setup_config()
    return jsonify({"ok": True})


@app.route("/api/test_ollama")
def test_ollama():
    try:
        import requests
        host = getattr(config, "LLAMA_HOST", "http://localhost:11434/v1")
        url = host.replace("/v1", "") + "/api/tags"
        resp = requests.get(url, timeout=5)
        if resp.status_code == 200:
            return jsonify(resp.json())
        else:
            return jsonify({"error": f"HTTP {resp.status_code}"}), resp.status_code
    except Exception as e:
        return jsonify({"error": str(e)}), 500


# ── Entry point ────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    import sys
    console.log("[bold green]🎙️  Room 76 — Starting on http://localhost:8000[/]")

    # Open browser automatically (unless --no-browser flag)
    if "--no-browser" not in sys.argv:
        threading.Timer(1.5, lambda: webbrowser.open("http://localhost:8000")).start()

    app.run(
        host="0.0.0.0",
        port=8000,
        debug="--debug" in sys.argv,
        use_reloader=False,
    )
