"""backend.py - Card scans, auto-end classes, class reminders, Telegram bot.

Run with:  python backend.py
"""

import hmac
import logging
import re
import threading
import time

from flask import Flask, jsonify, request

import config
import database
from services import presence_service as presence
from services import session_service as ses
from services import telegram_bot, telegram_service

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger("nfcguard.backend")

_STUDENT_ID = re.compile(r"^[A-Za-z0-9]{3,20}$")

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 1024  # scan requests are tiny


def _api_key_is_valid() -> bool:
    supplied = request.headers.get("X-API-Key", "")
    return hmac.compare_digest(
        supplied.encode("utf-8"), config.ESP32_API_KEY.encode("utf-8")
    )


@app.get("/api/health")
def health():
    return jsonify({"status": "ok"})


@app.post("/api/scan")
def scan():
    if not _api_key_is_valid():
        return jsonify({"ok": False, "code": "unauthorized", "message": "Invalid API key"}), 401

    data = request.get_json(silent=True) or {}
    uid = data.get("uid")
    if not isinstance(uid, str) or len(uid) > 40:
        return jsonify({"ok": False, "code": "bad_request", "message": "uid is required"}), 400

    try:
        result = ses.process_scan(uid)
    except database.DatabaseError:
        logger.exception("Database problem while processing a scan")
        return jsonify({"ok": False, "code": "server_error", "message": "Server error"}), 500

    # HTTP 200 means "the request was processed". Look at "ok" for the result.
    return jsonify(result)


def _unauthorized():
    return jsonify({"ok": False, "code": "unauthorized", "message": "Invalid API key"}), 401


@app.post("/api/motion")
def motion():
    """The ESP32 reports that the PIR sensor confirmed movement."""
    if not _api_key_is_valid():
        return _unauthorized()
    presence.record_motion()
    return jsonify({"ok": True})


@app.get("/api/camera-state")
def camera_state():
    """Laptop 1 asks this every 2 seconds: should the camera be on?"""
    if not _api_key_is_valid():
        return _unauthorized()
    try:
        active = ses.get_active_session()
    except database.DatabaseError:
        logger.exception("Database problem while checking the camera state")
        return jsonify({"ok": False, "code": "server_error", "message": "Server error"}), 500

    if active is None:
        return jsonify({"ok": True, "camera_on": False, "reason": "no_active_class"})
    if config.REQUIRE_PIR and not presence.has_recent_motion():
        return jsonify({"ok": True, "camera_on": False, "reason": "no_motion"})
    return jsonify({"ok": True, "camera_on": True, "reason": "ok"})


@app.post("/api/face")
def face():
    """Laptop 1 reports a recognised face: {"student_id": "...", "score": 0.7}."""
    if not _api_key_is_valid():
        return _unauthorized()

    data = request.get_json(silent=True) or {}
    student_id = data.get("student_id")
    score = data.get("score", 0.0)
    if not isinstance(student_id, str) or not _STUDENT_ID.match(student_id):
        return jsonify({"ok": False, "code": "bad_request", "message": "student_id is required"}), 400
    if isinstance(score, bool) or not isinstance(score, (int, float)):
        return jsonify({"ok": False, "code": "bad_request", "message": "score must be a number"}), 400

    student_id = student_id.upper()
    try:
        known = database.fetch_one(
            "SELECT 1 AS ok FROM students WHERE student_id = %s", (student_id,)
        )
    except database.DatabaseError:
        logger.exception("Database problem while saving a face")
        return jsonify({"ok": False, "code": "server_error", "message": "Server error"}), 500
    if known is None:
        return jsonify({"ok": False, "code": "unknown_student", "message": "Unknown student"}), 404

    presence.record_face(student_id, float(score))
    return jsonify({"ok": True})


@app.get("/api/presence")
def presence_state():
    """For testing: what the backend remembers about motion and faces."""
    if not _api_key_is_valid():
        return _unauthorized()
    return jsonify({"ok": True, **presence.snapshot()})


def _auto_end_loop() -> None:
    """Every 15 seconds, end classes whose scheduled end time has passed."""
    while True:
        try:
            ended = ses.auto_end_expired()
            if ended:
                logger.info("Auto-ended %s class session(s)", ended)
        except Exception:
            logger.exception("Auto-end check failed")
        time.sleep(15)


def _reminder_loop() -> None:
    """Every minute, remind students whose class starts within 15 minutes."""
    while True:
        try:
            telegram_service.send_class_reminders()
        except Exception:
            logger.exception("Class reminder check failed")
        time.sleep(60)


if __name__ == "__main__":
    if not config.ESP32_API_KEY:
        raise SystemExit("ESP32_API_KEY is empty. Fill it in your .env file first.")

    threading.Thread(target=_auto_end_loop, daemon=True).start()

    if telegram_service.is_configured():
        threading.Thread(target=telegram_bot.run, daemon=True).start()
        threading.Thread(target=_reminder_loop, daemon=True).start()
    else:
        logger.warning("TELEGRAM_BOT_TOKEN is empty, so the Telegram bot is off.")

    logger.info("NFCGuard backend running on port %s", config.BACKEND_PORT)
    app.run(
        host=config.BACKEND_HOST,
        port=config.BACKEND_PORT,
        debug=False,
        threaded=True,
    )