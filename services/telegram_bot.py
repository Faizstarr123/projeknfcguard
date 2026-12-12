"""services/telegram_bot.py - The conversation with students and lecturers (English)."""

import logging
import time

import config
import database
from services import absence_service
from services import attendance_service as att
from services import telegram_service as tg

logger = logging.getLogger("nfcguard.bot")

MAX_FAILS = 5
FAIL_WINDOW = 900  # 15 minutes

_state: dict = {}   # chat_id -> where the student is in /absent
_fails: dict = {}   # chat_id -> times of wrong /link or /lecturer attempts

BUTTON_COMMANDS = {
    tg.BTN_STATUS: "/status",
    tg.BTN_ABSENT: "/absent",
    tg.BTN_HELP: "/help",
    tg.BTN_PENDING: "/pending",
}

HELP = (
    "📖 NFCGuard COMMANDS\n\n"
    "🔗 /link STUDENT_ID EMAIL - link your account\n"
    "     example: /link B032610001 ali@example.com\n"
    "📊 /status - current attendance status\n"
    "📝 /absent - submit an absence request\n"
    "↩️ /cancel - cancel what you are doing\n"
    "🔓 /unlink - remove the link\n"
    "ℹ️ /help - show this list\n\n"
    "👨🏫 Lecturers: /lecturer CODE (get the code from the dashboard)\n\n"
    "You can also use the buttons below. 👇"
)

NOT_LINKED = (
    "🔗 Please link your account first:\n"
    "/link STUDENT_ID EMAIL\n\n"
    "Example: /link B032610001 ali@example.com"
)


# ---------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------

def _linked_student(chat_id) -> dict | None:
    return database.fetch_one(
        "SELECT s.student_id, s.student_name FROM telegram_accounts t "
        "JOIN students s ON s.student_id = t.student_id "
        "WHERE t.telegram_chat_id = %s AND t.is_verified = 1",
        (str(chat_id),),
    )


def _too_many_fails(chat_id) -> bool:
    now = time.time()
    recent = [t for t in _fails.get(chat_id, []) if now - t < FAIL_WINDOW]
    _fails[chat_id] = recent
    return len(recent) >= MAX_FAILS


def _say(chat_id, text, markup=None) -> None:
    tg.send_message(chat_id, text, markup)


# ---------------------------------------------------------------
# Commands
# ---------------------------------------------------------------

def _cmd_start(chat_id) -> None:
    student = _linked_student(chat_id)
    if student:
        text = f"👋 Welcome back, {student['student_name']}!\n\nChoose a button below. 👇"
    elif tg.lecturer_chat_is_linked(chat_id):
        _say(
            chat_id,
            "👋 Welcome back, lecturer! You will receive new absence requests here. 📩",
            tg.LECTURER_KEYBOARD,
        )
        return
    else:
        text = "👋 Welcome to NFCGuard!\n\n" + NOT_LINKED + "\n\n👨🏫 Lecturers: /lecturer CODE"
    _say(chat_id, text, tg.MENU_KEYBOARD)


def _cmd_link(chat_id, args: list[str]) -> None:
    if len(args) != 2:
        _say(chat_id, "ℹ️ Usage: /link STUDENT_ID EMAIL")
        return
    if _too_many_fails(chat_id):
        _say(chat_id, "⛔ Too many wrong attempts. Please try again in 15 minutes.")
        return
    if tg.lecturer_chat_is_linked(chat_id):
        _say(chat_id, "⚠️ This Telegram account is linked to a lecturer. Send /unlink first.")
        return

    student_id, email = args[0].upper(), args[1].strip().lower()
    student = database.fetch_one(
        "SELECT student_id, student_name, email FROM students WHERE student_id = %s",
        (student_id,),
    )
    if student is None or (student["email"] or "").lower() != email:
        _fails.setdefault(chat_id, []).append(time.time())
        _say(chat_id, "❌ The student ID and email do not match our records.")
        return

    mine = _linked_student(chat_id)
    if mine and mine["student_id"] != student_id:
        _say(chat_id, "⚠️ This Telegram account is linked to another student. Send /unlink first.")
        return
    other = database.fetch_one(
        "SELECT telegram_chat_id FROM telegram_accounts "
        "WHERE student_id = %s AND is_verified = 1 AND telegram_chat_id <> %s",
        (student_id, str(chat_id)),
    )
    if other:
        _say(chat_id, "⚠️ This student ID is already linked to another Telegram account. Please contact your lecturer.")
        return

    now = att.now_local().replace(microsecond=0)
    database.execute(
        "INSERT INTO telegram_accounts (student_id, telegram_chat_id, is_verified, linked_at) "
        "VALUES (%s, %s, 1, %s) "
        "ON DUPLICATE KEY UPDATE telegram_chat_id = %s, is_verified = 1, linked_at = %s",
        (student_id, str(chat_id), now, str(chat_id), now),
    )
    _say(
        chat_id,
        f"✅ Account linked!\n\nHi {student['student_name']} 👋\n"
        "You will receive class reminders and attendance notifications here.",
        tg.MENU_KEYBOARD,
    )


def _cmd_lecturer(chat_id, args: list[str]) -> None:
    if len(args) != 1:
        _say(chat_id, "ℹ️ Usage: /lecturer CODE\nGenerate the code on the dashboard (Absence Requests page).")
        return
    if _too_many_fails(chat_id):
        _say(chat_id, "⛔ Too many wrong attempts. Please try again in 15 minutes.")
        return
    if _linked_student(chat_id):
        _say(chat_id, "⚠️ This Telegram account is linked to a student. Send /unlink first.")
        return

    name = tg.redeem_link_code(chat_id, args[0].strip())
    if name is None:
        _fails.setdefault(chat_id, []).append(time.time())
        _say(chat_id, "❌ The code is wrong or has expired. Generate a new one on the dashboard.")
        return
    _say(
        chat_id,
        f"✅ Lecturer account linked!\n\nHello {name} 👋\n"
        "You will be notified here when a student submits an absence request. 📩",
        tg.LECTURER_KEYBOARD,
    )


def _cmd_unlink(chat_id) -> None:
    database.execute(
        "UPDATE telegram_accounts SET telegram_chat_id = NULL, is_verified = 0 "
        "WHERE telegram_chat_id = %s",
        (str(chat_id),),
    )
    tg.unlink_lecturer_chat(chat_id)
    _state.pop(chat_id, None)
    _say(chat_id, "🔓 Your account has been unlinked.")


def _cmd_status(chat_id) -> None:
    student = _linked_student(chat_id)
    if student is None:
        _say(chat_id, NOT_LINKED)
        return
    sid = student["student_id"]

    parts = []
    active = database.fetch_all(
        "SELECT cs.start_time, cs.end_time, c.course_id, c.course_name, "
        "       a.status, a.scan_time "
        "FROM class_sessions cs "
        "JOIN enrollments e ON e.offering_id = cs.offering_id AND e.student_id = %s "
        "JOIN course_offerings o ON o.offering_id = cs.offering_id "
        "JOIN courses c ON c.course_id = o.course_id "
        "LEFT JOIN attendance a ON a.session_id = cs.session_id AND a.student_id = %s "
        "WHERE cs.status = 'Active'",
        (sid, sid),
    )
    if active:
        for a in active:
            block = (
                "🟢 ACTIVE CLASS\n\n"
                f"📚 Course: {a['course_id']} {a['course_name']}\n"
                f"⏰ Time: {tg.fmt_time(a['start_time'])} - {tg.fmt_time(a['end_time'])}\n\n"
            )
            if a["status"] == "Present":
                scan = a["scan_time"].strftime("%I:%M %p") if a["scan_time"] else "-"
                block += f"Your attendance: PRESENT ✅\nScan time: {scan}"
            else:
                block += "Your attendance: NOT SCANNED YET ⏳\nPlease scan your NFC card now. 💳"
            parts.append(block)
    else:
        parts.append("⚪ No class is in progress right now.")

    courses = database.fetch_all(
        "SELECT o.offering_id, o.section, c.course_id, c.course_name "
        "FROM enrollments e "
        "JOIN course_offerings o ON o.offering_id = e.offering_id "
        "JOIN courses c ON c.course_id = o.course_id "
        "WHERE e.student_id = %s ORDER BY c.course_id",
        (sid,),
    )
    lines = ["📊 ATTENDANCE RATE"]
    for c in courses:
        present, absent, percent = tg.attendance_stats(sid, c["offering_id"])
        if percent is None:
            lines.append(f"• {c['course_name']} ({c['section']}): no classes yet")
        else:
            icon = "⚠️" if percent < tg.WARNING_THRESHOLD else "✅"
            lines.append(
                f"{icon} {c['course_name']} ({c['section']}): {percent}% "
                f"({present} present, {absent} absent)"
            )
    parts.append("\n".join(lines))
    _say(chat_id, "\n\n".join(parts), tg.MENU_KEYBOARD)


def _cmd_absent(chat_id) -> None:
    student = _linked_student(chat_id)
    if student is None:
        _say(chat_id, NOT_LINKED)
        return

    rows = database.fetch_all(
        "SELECT cs.session_id, cs.class_date, c.course_id, c.course_name "
        "FROM attendance a "
        "JOIN class_sessions cs ON cs.session_id = a.session_id "
        "JOIN course_offerings o ON o.offering_id = cs.offering_id "
        "JOIN courses c ON c.course_id = o.course_id "
        "WHERE a.student_id = %s AND a.status = 'Absent' AND cs.status = 'Ended' "
        "AND NOT EXISTS (SELECT 1 FROM absence_requests r "
        "                WHERE r.session_id = cs.session_id AND r.student_id = a.student_id) "
        "ORDER BY cs.class_date DESC LIMIT 10",
        (student["student_id"],),
    )
    if not rows:
        _say(chat_id, "🎉 You have no absent classes that need a request.")
        return

    _state[chat_id] = {"step": "choose", "options": rows}
    buttons = [
        [{
            "text": f"{r['course_id']} - {tg.fmt_date(r['class_date'])}",
            "callback_data": f"pick:{r['session_id']}",
        }]
        for r in rows
    ]
    _say(
        chat_id,
        "📝 ABSENCE REQUEST\n\nTap the class you are requesting for, "
        "or reply with its number.\n\n"
        + "\n".join(
            f"{i}) {r['course_id']} {r['course_name']} - {tg.fmt_date(r['class_date'])}"
            for i, r in enumerate(rows, start=1)
        )
        + "\n\n/cancel to stop.",
        {"inline_keyboard": buttons},
    )


def _cmd_pending(chat_id) -> None:
    lecturer_id = tg.lecturer_id_of_chat(chat_id)
    if lecturer_id is None:
        _say(chat_id, "ℹ️ This command is for linked lecturers. Use /lecturer CODE.")
        return
    rows = database.fetch_all(
        "SELECT c.course_id, c.course_name, COUNT(*) AS n "
        "FROM absence_requests r "
        "JOIN class_sessions cs ON cs.session_id = r.session_id "
        "JOIN course_offerings o ON o.offering_id = cs.offering_id "
        "JOIN courses c ON c.course_id = o.course_id "
        "WHERE o.lecturer_id = %s AND r.status = 'Pending' "
        "GROUP BY c.course_id, c.course_name",
        (lecturer_id,),
    )
    if not rows:
        _say(chat_id, "🎉 No pending absence requests.", tg.LECTURER_KEYBOARD)
        return
    lines = [f"• {r['course_id']} {r['course_name']}: {r['n']}" for r in rows]
    _say(
        chat_id,
        "📩 PENDING REQUESTS\n\n" + "\n".join(lines)
        + "\n\nReview them on the dashboard > Absence Requests.",
        tg.LECTURER_KEYBOARD,
    )


# ---------------------------------------------------------------
# Absence request conversation
# ---------------------------------------------------------------

def _submit(chat_id, student_id: str, state: dict, document_name: str | None) -> None:
    try:
        request_id = absence_service.create_request(
            student_id, state["session_id"], state["reason"], document_name
        )
    except absence_service.AbsenceError as err:
        if document_name:
            (config.UPLOAD_DIR / document_name).unlink(missing_ok=True)
        _state.pop(chat_id, None)
        _say(chat_id, f"❌ Request not saved: {err}")
        return
    _state.pop(chat_id, None)
    _say(
        chat_id,
        f"✅ Request #{request_id} submitted!\n\n"
        "Your lecturer will review it and you will be notified here. 🔔",
    )


def _choose(chat_id, state: dict, index: int) -> None:
    state["session_id"] = state["options"][index]["session_id"]
    state["step"] = "reason"
    _say(chat_id, "✍️ Please type your reason for being absent.")


def _handle_step(chat_id, student: dict, message: dict) -> None:
    state = _state[chat_id]
    text = (message.get("text") or "").strip()
    document = message.get("document")

    if state["step"] == "choose":
        if text.isdigit() and 1 <= int(text) <= len(state["options"]):
            _choose(chat_id, state, int(text) - 1)
        else:
            _say(chat_id, "ℹ️ Tap a button or reply with a number from the list, or /cancel.")

    elif state["step"] == "reason":
        if not text:
            _say(chat_id, "ℹ️ Please type your reason as text.")
        elif not (absence_service.MIN_REASON <= len(text) <= absence_service.MAX_REASON):
            _say(
                chat_id,
                f"ℹ️ The reason must be {absence_service.MIN_REASON} to "
                f"{absence_service.MAX_REASON} characters. Please try again.",
            )
        else:
            state["reason"] = text
            state["step"] = "pdf"
            _say(chat_id, "📎 Send a supporting document as a PDF file, or send /skip to continue without one.")

    elif state["step"] == "pdf":
        if text.lower().split("@")[0] == "/skip":
            _submit(chat_id, student["student_id"], state, None)
            return
        if not document:
            _say(chat_id, "ℹ️ Please send a PDF file, or /skip.")
            return
        max_bytes = config.MAX_PDF_MB * 1024 * 1024
        name = (document.get("file_name") or "").lower()
        if document.get("file_size", 0) > max_bytes:
            _say(chat_id, f"⚠️ The file is too large (maximum {config.MAX_PDF_MB} MB).")
            return
        if not name.endswith(".pdf"):
            _say(chat_id, "⚠️ Only PDF files are accepted.")
            return
        data = tg.download_file(document["file_id"], max_bytes)
        try:
            saved = absence_service.save_pdf(data or b"")
        except absence_service.AbsenceError as err:
            _say(chat_id, f"⚠️ {err} Send another PDF or /skip.")
            return
        _submit(chat_id, student["student_id"], state, saved)


# ---------------------------------------------------------------
# Entry points
# ---------------------------------------------------------------

def process_callback(callback: dict) -> None:
    message = callback.get("message") or {}
    if message.get("chat", {}).get("type") != "private":
        return
    chat_id = message["chat"]["id"]
    tg.answer_callback(callback["id"])
    data = callback.get("data") or ""

    if data == "absent":
        _cmd_absent(chat_id)
    elif data.startswith("pick:"):
        state = _state.get(chat_id)
        wanted = data[5:]
        if not state or state["step"] != "choose" or not wanted.isdigit():
            _say(chat_id, "ℹ️ That choice has expired. Send /absent again.")
            return
        for index, option in enumerate(state["options"]):
            if option["session_id"] == int(wanted):
                _choose(chat_id, state, index)
                return
        _say(chat_id, "ℹ️ Invalid choice. Send /absent again.")


def process_update(update: dict) -> None:
    if "callback_query" in update:
        process_callback(update["callback_query"])
        return

    message = update.get("message")
    if not message or message.get("chat", {}).get("type") != "private":
        return  # ignore groups and other update types
    chat_id = message["chat"]["id"]
    text = (message.get("text") or "").strip()

    if text in BUTTON_COMMANDS:          # a menu button was pressed
        _state.pop(chat_id, None)
        text = BUTTON_COMMANDS[text]

    if text.startswith("/"):
        parts = text.split()
        command = parts[0].split("@")[0].lower()
        args = parts[1:]
        if command == "/start":
            _cmd_start(chat_id)
        elif command == "/help":
            _say(chat_id, HELP, tg.MENU_KEYBOARD)
        elif command == "/link":
            _cmd_link(chat_id, args)
        elif command == "/lecturer":
            _cmd_lecturer(chat_id, args)
        elif command == "/unlink":
            _cmd_unlink(chat_id)
        elif command == "/status":
            _cmd_status(chat_id)
        elif command == "/absent":
            _cmd_absent(chat_id)
        elif command == "/pending":
            _cmd_pending(chat_id)
        elif command == "/cancel":
            _state.pop(chat_id, None)
            _say(chat_id, "↩️ Cancelled.")
        elif command == "/skip" and chat_id in _state:
            student = _linked_student(chat_id)
            if student:
                _handle_step(chat_id, student, message)
        else:
            _say(chat_id, "❓ Unknown command. Send /help.")
        return

    if chat_id in _state:
        student = _linked_student(chat_id)
        if student is None:
            _state.pop(chat_id, None)
            return
        _handle_step(chat_id, student, message)
    else:
        _say(chat_id, "ℹ️ Send /help to see what I can do.", tg.MENU_KEYBOARD)


def run() -> None:
    """Poll Telegram forever (called in a thread by backend.py)."""
    me = tg.get_me()
    if me is None:
        logger.error("Telegram bot could not start. Check TELEGRAM_BOT_TOKEN and the internet connection.")
        return
    tg.set_commands()
    logger.info("Telegram bot running as @%s", me.get("username"))

    offset = None
    while True:
        updates = tg.get_updates(offset)
        if updates is None:
            time.sleep(5)
            continue
        for update in updates:
            offset = update["update_id"] + 1
            try:
                process_update(update)
            except Exception:
                logger.exception("Bot error while handling an update")