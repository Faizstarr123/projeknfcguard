"""services/telegram_service.py - Telegram Bot API, buttons and notifications."""

import logging
import math
import secrets
import threading
from datetime import datetime, timedelta

import requests

import config
import database
from services import attendance_service as att

logger = logging.getLogger("nfcguard.telegram")

_BASE = "https://api.telegram.org"

WARNING_THRESHOLD = 80    # percent
REMINDER_MINUTES = 15
CODE_MINUTES = 10

BTN_STATUS = "📊 My Attendance"
BTN_ABSENT = "📝 Absence Request"
BTN_HELP = "ℹ️ Help"
BTN_PENDING = "📩 Pending Requests"

MENU_KEYBOARD = {
    "keyboard": [[{"text": BTN_STATUS}, {"text": BTN_ABSENT}], [{"text": BTN_HELP}]],
    "resize_keyboard": True,
}

LECTURER_KEYBOARD = {
    "keyboard": [[{"text": BTN_PENDING}], [{"text": BTN_HELP}]],
    "resize_keyboard": True,
}

ABSENT_MARKUP = {
    "inline_keyboard": [[{"text": "📝 Submit Absence Request", "callback_data": "absent"}]]
}

COMMANDS = [
    {"command": "status", "description": "Current attendance status"},
    {"command": "absent", "description": "Submit an absence request"},
    {"command": "pending", "description": "Check pending absence requests (lecturers)"},
    {"command": "link", "description": "Link your student account"},
    {"command": "lecturer", "description": "Link a lecturer account (code)"},
    {"command": "unlink", "description": "Remove the link"},
    {"command": "cancel", "description": "Cancel what you are doing"},
    {"command": "help", "description": "List of commands"},
]


def is_configured() -> bool:
    return bool(config.TELEGRAM_BOT_TOKEN)


def fmt_time(value) -> str:
    return att.to_time(value).strftime("%I:%M %p")


def fmt_date(value) -> str:
    return value.strftime("%d %b %Y")


# ---------------------------------------------------------------
# Bot API
# ---------------------------------------------------------------

def _call(method: str, payload: dict | None = None, timeout: int = 15):
    """Call one Bot API method. Returns the result, or None on any failure.

    Errors are logged WITHOUT the URL, because the URL contains the bot token.
    """
    url = f"{_BASE}/bot{config.TELEGRAM_BOT_TOKEN}/{method}"
    try:
        response = requests.post(url, json=payload or {}, timeout=timeout)
        data = response.json()
    except (requests.RequestException, ValueError) as err:
        logger.warning("Telegram %s failed: %s", method, type(err).__name__)
        return None
    if not data.get("ok"):
        logger.warning("Telegram %s refused: %s", method, data.get("description"))
        return None
    return data.get("result")


def get_me() -> dict | None:
    return _call("getMe")


def set_commands() -> None:
    _call("setMyCommands", {"commands": COMMANDS})


def send_message(chat_id, text: str, reply_markup: dict | None = None) -> bool:
    """Plain text only, so nothing a student types is interpreted as formatting."""
    payload = {"chat_id": chat_id, "text": text[:4000]}
    if reply_markup:
        payload["reply_markup"] = reply_markup
    return _call("sendMessage", payload) is not None


def answer_callback(callback_id: str) -> None:
    _call("answerCallbackQuery", {"callback_query_id": callback_id})


def get_updates(offset: int | None) -> list | None:
    payload = {"timeout": 25, "allowed_updates": ["message", "callback_query"]}
    if offset is not None:
        payload["offset"] = offset
    return _call("getUpdates", payload, timeout=35)


def download_file(file_id: str, max_bytes: int) -> bytes | None:
    info = _call("getFile", {"file_id": file_id})
    if not info or not info.get("file_path"):
        return None
    url = f"{_BASE}/file/bot{config.TELEGRAM_BOT_TOKEN}/{info['file_path']}"
    try:
        response = requests.get(url, timeout=30)
    except requests.RequestException as err:
        logger.warning("Telegram file download failed: %s", type(err).__name__)
        return None
    if response.status_code != 200 or len(response.content) > max_bytes:
        return None
    return response.content


# ---------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------

def _chat_ids(student_ids: list[str]) -> dict:
    """student_id -> chat id, only for verified accounts."""
    if not student_ids:
        return {}
    marks = ",".join(["%s"] * len(student_ids))  # only placeholders, never user text
    rows = database.fetch_all(
        "SELECT student_id, telegram_chat_id FROM telegram_accounts "
        "WHERE is_verified = 1 AND telegram_chat_id IS NOT NULL "
        f"AND student_id IN ({marks})",
        tuple(student_ids),
    )
    return {r["student_id"]: r["telegram_chat_id"] for r in rows}


def attendance_stats(student_id: str, offering_id: int) -> tuple[int, int, int | None]:
    """(present, absent, percent) over ENDED sessions. Excused absences are left out."""
    row = database.fetch_one(
        "SELECT COALESCE(SUM(a.status = 'Present'), 0) AS present, "
        "       COALESCE(SUM(a.status = 'Absent' AND r.request_id IS NULL), 0) AS absent "
        "FROM class_sessions cs "
        "JOIN attendance a ON a.session_id = cs.session_id "
        "LEFT JOIN absence_requests r "
        "       ON r.session_id = cs.session_id AND r.student_id = a.student_id "
        "      AND r.status = 'Accepted' "
        "WHERE cs.offering_id = %s AND cs.status = 'Ended' AND a.student_id = %s",
        (offering_id, student_id),
    )
    present, absent = int(row["present"]), int(row["absent"])
    counted = present + absent
    percent = round(present / counted * 100) if counted else None
    return present, absent, percent


def _send_once(kind: str, ref: str, student_id: str, chat_id, text: str,
               markup: dict | None = None) -> None:
    """Send a message only if this (kind, ref, student) was never sent before."""
    now = att.now_local().replace(microsecond=0)
    rows, _ = database.execute(
        "INSERT IGNORE INTO telegram_notifications "
        "(notif_type, ref_id, student_id, sent_at) VALUES (%s, %s, %s, %s)",
        (kind, ref, student_id, now),
    )
    if rows != 1:
        return  # already sent
    if not send_message(chat_id, text, markup):
        database.execute(
            "DELETE FROM telegram_notifications "
            "WHERE notif_type = %s AND ref_id = %s AND student_id = %s",
            (kind, ref, student_id),
        )


def _in_background(func, *args) -> None:
    threading.Thread(target=func, args=args, daemon=True).start()


# ---------------------------------------------------------------
# Lecturer linking (6-digit code made on the dashboard)
# ---------------------------------------------------------------

def lecturer_chat_id(lecturer_id: str) -> str | None:
    row = database.fetch_one(
        "SELECT telegram_chat_id FROM lecturer_telegram WHERE lecturer_id = %s",
        (lecturer_id,),
    )
    return row["telegram_chat_id"] if row else None


def lecturer_chat_is_linked(chat_id) -> bool:
    return database.fetch_one(
        "SELECT 1 AS ok FROM lecturer_telegram WHERE telegram_chat_id = %s",
        (str(chat_id),),
    ) is not None


def lecturer_id_of_chat(chat_id) -> str | None:
    row = database.fetch_one(
        "SELECT lecturer_id FROM lecturer_telegram WHERE telegram_chat_id = %s",
        (str(chat_id),),
    )
    return row["lecturer_id"] if row else None


def create_link_code(lecturer_id: str) -> str:
    """Make a new 6-digit code that works for 10 minutes."""
    code = f"{secrets.randbelow(10**6):06d}"
    expires = att.now_local().replace(microsecond=0) + timedelta(minutes=CODE_MINUTES)
    database.execute(
        "INSERT INTO lecturer_link_codes (lecturer_id, code, expires_at) "
        "VALUES (%s, %s, %s) "
        "ON DUPLICATE KEY UPDATE code = %s, expires_at = %s",
        (lecturer_id, code, expires, code, expires),
    )
    return code


def redeem_link_code(chat_id, code: str) -> str | None:
    """Link this chat to the lecturer who owns the code. Returns the lecturer's name."""
    now = att.now_local().replace(microsecond=0)
    row = database.fetch_one(
        "SELECT k.lecturer_id, l.lecturer_name FROM lecturer_link_codes k "
        "JOIN lecturers l ON l.lecturer_id = k.lecturer_id "
        "WHERE k.code = %s AND k.expires_at > %s",
        (code, now),
    )
    if row is None:
        return None
    database.execute(
        "INSERT INTO lecturer_telegram (lecturer_id, telegram_chat_id, linked_at) "
        "VALUES (%s, %s, %s) "
        "ON DUPLICATE KEY UPDATE telegram_chat_id = %s, linked_at = %s",
        (row["lecturer_id"], str(chat_id), now, str(chat_id), now),
    )
    database.execute(
        "DELETE FROM lecturer_link_codes WHERE lecturer_id = %s", (row["lecturer_id"],)
    )
    return row["lecturer_name"]


def unlink_lecturer_chat(chat_id) -> None:
    database.execute(
        "DELETE FROM lecturer_telegram WHERE telegram_chat_id = %s", (str(chat_id),)
    )


def unlink_lecturer(lecturer_id: str) -> None:
    database.execute(
        "DELETE FROM lecturer_telegram WHERE lecturer_id = %s", (lecturer_id,)
    )


# ---------------------------------------------------------------
# Notifications
# ---------------------------------------------------------------

def _send_absent(result: dict) -> None:
    try:
        info = database.fetch_one(
            "SELECT cs.class_date, cs.start_time, cs.end_time, "
            "       c.course_id, c.course_name "
            "FROM class_sessions cs "
            "JOIN course_offerings o ON o.offering_id = cs.offering_id "
            "JOIN courses c ON c.course_id = o.course_id "
            "WHERE cs.session_id = %s",
            (result["session_id"],),
        )
        if info is None:
            return
        chats = _chat_ids([a["student_id"] for a in result["absent"]])
        ref = str(result["session_id"])

        for student_id, chat_id in chats.items():
            text = (
                "❌ YOU WERE MARKED ABSENT\n\n"
                f"📚 Course: {info['course_id']} {info['course_name']}\n"
                f"📅 Date: {fmt_date(info['class_date'])}\n"
                f"⏰ Time: {fmt_time(info['start_time'])} - {fmt_time(info['end_time'])}\n\n"
                "Have a valid reason? Tap the button below to submit an absence request."
            )
            _send_once("absent", ref, student_id, chat_id, text, ABSENT_MARKUP)

            present, absent, percent = attendance_stats(student_id, result["offering_id"])
            if percent is not None and percent < WARNING_THRESHOLD:
                warn = (
                    "⚠️ ATTENDANCE ALERT\n\n"
                    f"Your attendance for {info['course_name']} is currently {percent}% "
                    f"({present} present, {absent} absent).\n\n"
                    "Please keep an eye on your attendance. 📌"
                )
                _send_once("warn", ref, student_id, chat_id, warn)
    except Exception:
        logger.exception("Absent notification failed")


def _send_review(result: dict) -> None:
    try:
        chat_id = _chat_ids([result["student_id"]]).get(result["student_id"])
        if chat_id is None:
            return
        reviewer = database.fetch_one(
            "SELECT l.lecturer_name FROM absence_requests r "
            "JOIN lecturers l ON l.lecturer_id = r.reviewed_by "
            "WHERE r.request_id = %s",
            (result["request_id"],),
        )
        name = reviewer["lecturer_name"] if reviewer else "your lecturer"
        if result["decision"] == "Accepted":
            title, end = "✅ REQUEST ACCEPTED", "Your absence has been excused by your lecturer. 👍"
        else:
            title, end = "❌ REQUEST REJECTED", "Please contact your lecturer if you have questions. 💬"
        send_message(
            chat_id,
            f"{title}\n\n"
            f"📚 Course: {result['course_name']}\n"
            f"📅 Class date: {fmt_date(result['class_date'])}\n"
            f"👨🏫 Reviewed by: {name}\n\n{end}",
        )
    except Exception:
        logger.exception("Review notification failed")


def _send_new_request(request_id: int) -> None:
    """Tell the lecturer that a student submitted a request."""
    try:
        row = database.fetch_one(
            "SELECT r.reason, r.document_path, s.student_id, s.student_name, "
            "       cs.class_date, c.course_id, c.course_name, o.lecturer_id "
            "FROM absence_requests r "
            "JOIN students s ON s.student_id = r.student_id "
            "JOIN class_sessions cs ON cs.session_id = r.session_id "
            "JOIN course_offerings o ON o.offering_id = cs.offering_id "
            "JOIN courses c ON c.course_id = o.course_id "
            "WHERE r.request_id = %s",
            (request_id,),
        )
        if row is None:
            return
        chat_id = lecturer_chat_id(row["lecturer_id"])
        if chat_id is None:
            return
        reason = row["reason"] if len(row["reason"]) <= 200 else row["reason"][:200] + "..."
        send_message(
            chat_id,
            "📩 NEW ABSENCE REQUEST\n\n"
            f"👤 Student: {row['student_name']} ({row['student_id']})\n"
            f"📚 Course: {row['course_id']} {row['course_name']}\n"
            f"📅 Class date: {fmt_date(row['class_date'])}\n"
            f"📎 Document: {'Yes' if row['document_path'] else 'No'}\n\n"
            f"💬 Reason: {reason}\n\n"
            "Open the NFCGuard dashboard > Absence Requests to review it.",
        )
    except Exception:
        logger.exception("Lecturer notification failed")


def _send_present_fix(session_id: int, student_id: str) -> None:
    """If a student was told 'absent' and then scanned, tell them they are Present now."""
    try:
        was_told = database.fetch_one(
            "SELECT 1 AS ok FROM telegram_notifications "
            "WHERE notif_type = 'absent' AND ref_id = %s AND student_id = %s",
            (str(session_id), student_id),
        )
        if was_told is None:
            return
        chat_id = _chat_ids([student_id]).get(student_id)
        if chat_id is None:
            return
        _send_once(
            "fix", str(session_id), student_id, chat_id,
            "✅ ATTENDANCE CORRECTION\n\n"
            "You scanned your card after the class was resumed.\n"
            "Your status is now: PRESENT ✅\n\n"
            "Please ignore the earlier \"absent\" message.",
        )
    except Exception:
        logger.exception("Correction notification failed")


def notify_absent(result: dict) -> None:
    if is_configured() and result["absent"]:
        _in_background(_send_absent, result)


def notify_review(result: dict) -> None:
    if is_configured():
        _in_background(_send_review, result)


def notify_new_request(request_id: int) -> None:
    if is_configured():
        _in_background(_send_new_request, request_id)


def notify_present(session_id: int, student_id: str) -> None:
    if is_configured():
        _in_background(_send_present_fix, session_id, student_id)


# ---------------------------------------------------------------
# Class reminders (called by backend.py every minute)
# ---------------------------------------------------------------

def send_class_reminders() -> None:
    if not is_configured():
        return
    now = att.now_local()
    slots = database.fetch_all(
        "SELECT cs.schedule_id, cs.offering_id, cs.start_time, cs.room, "
        "       c.course_id, c.course_name "
        "FROM class_schedule cs "
        "JOIN course_offerings o ON o.offering_id = cs.offering_id "
        "JOIN courses c ON c.course_id = o.course_id "
        "WHERE cs.day_of_week = %s",
        (now.isoweekday(),),
    )
    for slot in slots:
        start = datetime.combine(now.date(), att.to_time(slot["start_time"]))
        minutes = math.ceil((start - now).total_seconds() / 60)
        if not 0 < minutes <= REMINDER_MINUTES:
            continue

        students = database.fetch_all(
            "SELECT t.student_id, t.telegram_chat_id "
            "FROM enrollments e "
            "JOIN telegram_accounts t ON t.student_id = e.student_id "
            "WHERE e.offering_id = %s AND t.is_verified = 1 "
            "AND t.telegram_chat_id IS NOT NULL",
            (slot["offering_id"],),
        )
        ref = f"{slot['schedule_id']}:{now.date()}"
        text = (
            "🔔 CLASS REMINDER\n\n"
            f"Your {slot['course_name']} class starts in {minutes} minutes.\n\n"
            f"⏰ Time: {fmt_time(slot['start_time'])}\n"
            f"🏫 Room: {slot['room']}\n\n"
            "Don't forget your NFC card! 💳"
        )
        for s in students:
            _send_once("remind", ref, s["student_id"], s["telegram_chat_id"], text)