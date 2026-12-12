"""services/session_service.py - Start/end classes and process card scans."""

import logging
import re
from datetime import datetime, time, timedelta

import config
import database
from services import attendance_service as att
from services import presence_service as presence
from services import telegram_service

logger = logging.getLogger("nfcguard.session")

LOCK_NAME = "nfcguard_class_session"
OFF_SCHEDULE_MINUTES = 120
DAY_NAMES = {
    1: "Monday", 2: "Tuesday", 3: "Wednesday", 4: "Thursday",
    5: "Friday", 6: "Saturday", 7: "Sunday",
}
_UID_PATTERN = re.compile(r"^[0-9A-F]{8,20}$")


class SessionError(Exception):
    """A problem the lecturer can understand. The message is shown on screen."""


# ---------------------------------------------------------------
# Reading information
# ---------------------------------------------------------------

def get_schedule(offering_id: int) -> list[dict]:
    """The full weekly timetable of a course."""
    return database.fetch_all(
        "SELECT schedule_id, day_of_week, start_time, end_time, room "
        "FROM class_schedule WHERE offering_id = %s "
        "ORDER BY day_of_week, start_time",
        (offering_id,),
    )


def find_slot(offering_id: int, now: datetime) -> dict | None:
    """Today's timetable slot that has not finished yet (or None)."""
    rows = database.fetch_all(
        "SELECT schedule_id, start_time, end_time, room "
        "FROM class_schedule WHERE offering_id = %s AND day_of_week = %s "
        "ORDER BY start_time",
        (offering_id, now.isoweekday()),
    )
    for row in rows:
        end_dt = datetime.combine(now.date(), att.to_time(row["end_time"]))
        if end_dt > now:
            row["end_dt"] = end_dt
            return row
    return None


def get_active_session() -> dict | None:
    """The Active session of the whole room (there can be only one)."""
    return database.fetch_one(
        "SELECT cs.session_id, cs.offering_id, cs.class_date, cs.start_time, "
        "       cs.end_time, cs.status, c.course_id, c.course_name, o.lecturer_id "
        "FROM class_sessions cs "
        "JOIN course_offerings o ON o.offering_id = cs.offering_id "
        "JOIN courses c ON c.course_id = o.course_id "
        "WHERE cs.status = 'Active' "
        "ORDER BY cs.session_id DESC LIMIT 1"
    )


def get_session_counts(session_id: int, offering_id: int) -> tuple[int, int, int]:
    """Return (total students, present, not scanned) for a session."""
    total = database.fetch_one(
        "SELECT COUNT(*) AS n FROM enrollments WHERE offering_id = %s",
        (offering_id,),
    )["n"]
    present = database.fetch_one(
        "SELECT COUNT(*) AS n FROM attendance "
        "WHERE session_id = %s AND status = 'Present'",
        (session_id,),
    )["n"]
    return total, present, max(total - present, 0)


# ---------------------------------------------------------------
# Start and end a class
# ---------------------------------------------------------------

def start_session(offering_id: int, lecturer_id: str) -> dict:
    """Create (or resume) an Active session. Raises SessionError if not allowed."""
    auto_end_expired()  # clear out any class that already ran out of time
    now = att.now_local().replace(microsecond=0)

    # Work out which timetable slot to use (static data, no lock needed)
    slot = find_slot(offering_id, now)
    if slot is not None:
        schedule_id = slot["schedule_id"]
        end_dt = slot["end_dt"]
    elif config.ALLOW_OFF_SCHEDULE:
        any_slot = database.fetch_one(
            "SELECT schedule_id FROM class_schedule WHERE offering_id = %s "
            "ORDER BY day_of_week, start_time LIMIT 1",
            (offering_id,),
        )
        if any_slot is None:
            raise SessionError("This course has no timetable at all.")
        schedule_id = any_slot["schedule_id"]
        end_dt = min(
            now + timedelta(minutes=OFF_SCHEDULE_MINUTES),
            datetime.combine(now.date(), time(23, 59, 0)),
        )
    else:
        raise SessionError(
            "This course has no class scheduled for today, "
            "or today's class has already finished."
        )
    if end_dt <= now:
        raise SessionError("It is too late to start a class today.")

    with database.get_db() as conn:
        cur = conn.cursor(dictionary=True, buffered=True)
        # The lock makes sure two clicks at the same moment cannot
        # create two Active sessions.
        cur.execute("SELECT GET_LOCK(%s, 5) AS got", (LOCK_NAME,))
        if cur.fetchone()["got"] != 1:
            cur.close()
            raise SessionError("The system is busy. Please try again.")
        try:
            cur.execute(
                "SELECT offering_id FROM course_offerings "
                "WHERE offering_id = %s AND lecturer_id = %s",
                (offering_id, lecturer_id),
            )
            if cur.fetchone() is None:
                raise SessionError("This course is not assigned to you.")

            cur.execute(
                "SELECT c.course_name FROM class_sessions cs "
                "JOIN course_offerings o ON o.offering_id = cs.offering_id "
                "JOIN courses c ON c.course_id = o.course_id "
                "WHERE cs.status = 'Active' LIMIT 1"
            )
            busy = cur.fetchone()
            if busy:
                raise SessionError(
                    f"A class is already active in this room "
                    f"({busy['course_name']}). End it first."
                )

            # Was this same class already held today and then ended?
            cur.execute(
                "SELECT session_id, start_time FROM class_sessions "
                "WHERE offering_id = %s AND schedule_id = %s AND class_date = %s "
                "AND status = 'Ended' ORDER BY session_id DESC LIMIT 1",
                (offering_id, schedule_id, now.date()),
            )
            previous = cur.fetchone()

            if previous:
                # Resume the same session: keep the Present records
                session_id = previous["session_id"]
                resume_end = end_dt  # in-schedule class: the timetable end time
                if slot is None:
                    # Test mode: keep the ORIGINAL 2-hour window if it is still open
                    planned = min(
                        datetime.combine(now.date(), att.to_time(previous["start_time"]))
                        + timedelta(minutes=OFF_SCHEDULE_MINUTES),
                        datetime.combine(now.date(), time(23, 59, 0)),
                    )
                    if planned > now:
                        resume_end = planned
                cur.execute(
                    "UPDATE class_sessions SET status = 'Active', end_time = %s "
                    "WHERE session_id = %s",
                    (resume_end.time(), session_id),
                )
                cur.execute(
                    "DELETE FROM attendance "
                    "WHERE session_id = %s AND status = 'Absent' AND scan_time IS NULL",
                    (session_id,),
                )
                reopened = True
                end_dt = resume_end
            else:
                cur.execute(
                    "INSERT INTO class_sessions "
                    "(offering_id, schedule_id, class_date, start_time, end_time, status) "
                    "VALUES (%s, %s, %s, %s, %s, 'Active')",
                    (offering_id, schedule_id, now.date(), now.time(), end_dt.time()),
                )
                session_id = cur.lastrowid
                reopened = False

            conn.commit()  # commit BEFORE releasing the lock
            logger.info(
                "Session %s %s for offering %s",
                session_id, "resumed" if reopened else "started", offering_id,
            )
            return {"session_id": session_id, "end_time": end_dt, "reopened": reopened}
        finally:
            try:
                cur.execute("SELECT RELEASE_LOCK(%s)", (LOCK_NAME,))
                cur.fetchall()
            except Exception:
                logger.warning("Could not release the session lock")
            cur.close()


def end_session(
    session_id: int, lecturer_id: str | None = None, manual: bool = False
) -> dict | None:
    """
    End a session and mark every student who did not scan as Absent.
    Returns {"session_id", "offering_id", "absent": [...]} or None if the
    session was not Active (for example, already ended).
    """
    now = att.now_local().replace(microsecond=0)
    with database.get_db() as conn:
        cur = conn.cursor(dictionary=True, buffered=True)
        try:
            cur.execute(
                "SELECT cs.offering_id, cs.class_date, cs.end_time, cs.status, "
                "       o.lecturer_id "
                "FROM class_sessions cs "
                "JOIN course_offerings o ON o.offering_id = cs.offering_id "
                "WHERE cs.session_id = %s FOR UPDATE OF cs",
                (session_id,),
            )
            row = cur.fetchone()
            if row is None or row["status"] != "Active":
                return None
            if lecturer_id is not None and row["lecturer_id"] != lecturer_id:
                raise SessionError("You cannot end another lecturer's class.")

            # Manual end earlier than planned: record the real end time
            new_end = (
                att.to_time(row["end_time"]) if row["end_time"] is not None else now.time()
            )
            if manual and row["class_date"] == now.date() and now.time() < new_end:
                new_end = now.time()

            cur.execute(
                "UPDATE class_sessions SET status = 'Ended', end_time = %s "
                "WHERE session_id = %s AND status = 'Active'",
                (new_end, session_id),
            )
            # Students without a record become Absent
            cur.execute(
                "INSERT INTO attendance (session_id, student_id, scan_time, status) "
                "SELECT %s, e.student_id, NULL, 'Absent' FROM enrollments e "
                "WHERE e.offering_id = %s "
                "AND NOT EXISTS (SELECT 1 FROM attendance a "
                "                WHERE a.session_id = %s AND a.student_id = e.student_id)",
                (session_id, row["offering_id"], session_id),
            )
            cur.execute(
                "SELECT s.student_id, s.student_name FROM attendance a "
                "JOIN students s ON s.student_id = a.student_id "
                "WHERE a.session_id = %s AND a.status = 'Absent' "
                "ORDER BY s.student_id",
                (session_id,),
            )
            absent = cur.fetchall()
            logger.info("Session %s ended, %s absent", session_id, len(absent))
            result = {
                "session_id": session_id,
                "offering_id": row["offering_id"],
                "absent": absent,
            }
        finally:
            cur.close()

    # The transaction is saved now. Send the Telegram messages (in the background).
    telegram_service.notify_absent(result)
    return result


def mark_present_manual(session_id: int, student_id: str, lecturer_id: str) -> dict:
    """
    The lecturer marks one student as Present (forgot the card, broken reader, ...).
    Works for Active AND Ended sessions of the lecturer's own courses.
    The record is saved with method = 'manual' and the lecturer's id.
    """
    now = att.now_local().replace(microsecond=0)
    with database.get_db() as conn:
        cur = conn.cursor(dictionary=True, buffered=True)
        try:
            # Lock the session row, so this cannot clash with "End Class".
            cur.execute(
                "SELECT cs.offering_id, o.lecturer_id "
                "FROM class_sessions cs "
                "JOIN course_offerings o ON o.offering_id = cs.offering_id "
                "WHERE cs.session_id = %s FOR UPDATE OF cs",
                (session_id,),
            )
            session = cur.fetchone()
            if session is None or session["lecturer_id"] != lecturer_id:
                raise SessionError("This class session is not one of your courses.")

            cur.execute(
                "SELECT s.student_name FROM enrollments e "
                "JOIN students s ON s.student_id = e.student_id "
                "WHERE e.offering_id = %s AND e.student_id = %s",
                (session["offering_id"], student_id),
            )
            student = cur.fetchone()
            if student is None:
                raise SessionError("This student is not enrolled in the course.")

            cur.execute(
                "SELECT status FROM attendance "
                "WHERE session_id = %s AND student_id = %s FOR UPDATE",
                (session_id, student_id),
            )
            existing = cur.fetchone()
            if existing is not None and existing["status"] == "Present":
                raise SessionError("This student is already marked Present.")

            if existing is not None:
                cur.execute(
                    "UPDATE attendance "
                    "SET status = 'Present', scan_time = %s, method = 'manual', marked_by = %s "
                    "WHERE session_id = %s AND student_id = %s",
                    (now, lecturer_id, session_id, student_id),
                )
            else:
                cur.execute(
                    "INSERT INTO attendance "
                    "(session_id, student_id, scan_time, status, method, marked_by) "
                    "VALUES (%s, %s, %s, 'Present', 'manual', %s)",
                    (session_id, student_id, now, lecturer_id),
                )
            logger.info(
                "Manual Present: %s in session %s by %s", student_id, session_id, lecturer_id
            )
            return {"student_id": student_id, "student_name": student["student_name"]}
        finally:
            cur.close()


def auto_end_expired() -> int:
    """End every Active session whose end time has passed. Returns how many."""
    now = att.now_local()
    rows = database.fetch_all(
        "SELECT session_id FROM class_sessions "
        "WHERE status = 'Active' AND end_time IS NOT NULL "
        "AND TIMESTAMP(class_date, end_time) <= %s",
        (now,),
    )
    ended = 0
    for row in rows:
        if end_session(row["session_id"]) is not None:
            ended += 1
    return ended


# ---------------------------------------------------------------
# Card scan (used by backend.py, called by the ESP32)
# ---------------------------------------------------------------

def _reject(code: str, message: str) -> dict:
    return {"ok": False, "code": code, "message": message}


def process_scan(raw_uid: str) -> dict:
    """Check a card UID and record attendance if everything is valid."""
    uid = re.sub(r"[\s:\-]", "", raw_uid or "").upper()
    if not _UID_PATTERN.match(uid):
        return _reject("invalid_uid", "Invalid card data")

    auto_end_expired()

    session = database.fetch_one(
        "SELECT session_id, offering_id FROM class_sessions "
        "WHERE status = 'Active' ORDER BY session_id DESC LIMIT 1"
    )
    if session is None:
        return _reject("no_active_class", "No active class")

    student = database.fetch_one(
        "SELECT student_id, student_name FROM students WHERE nfc_uid = %s", (uid,)
    )
    if student is None:
        return _reject("unknown_card", "Card not registered")

    enrolled = database.fetch_one(
        "SELECT 1 AS ok FROM enrollments WHERE offering_id = %s AND student_id = %s",
        (session["offering_id"], student["student_id"]),
    )
    if enrolled is None:
        return _reject("not_enrolled", "Not enrolled in this class")

    # Already Present (scanned, or marked by the lecturer)? Say so first,
    # so a second tap never needs a new face check.
    already = database.fetch_one(
        "SELECT 1 AS ok FROM attendance "
        "WHERE session_id = %s AND student_id = %s AND status = 'Present'",
        (session["session_id"], student["student_id"]),
    )
    if already is not None:
        return _reject("duplicate", "Already scanned")

    # PIR: somebody must have been seen walking up to the reader.
    if config.REQUIRE_PIR and not presence.has_recent_motion():
        return _reject("no_motion", "No motion detected")

    # Face: the face in front of the camera must belong to the card owner.
    if config.REQUIRE_FACE:
        state = presence.face_state(student["student_id"])
        if state == "none":
            return _reject("no_face", "Face not detected")
        if state == "mismatch":
            return _reject("face_mismatch", "Face does not match card")

    scan_time = att.now_local().replace(microsecond=0)
    # INSERT IGNORE + the Active check make this safe even if two scans
    # (or a scan and "End Class") happen at the same moment.
    rows, _ = database.execute(
        "INSERT IGNORE INTO attendance (session_id, student_id, scan_time, status, method) "
        "SELECT %s, %s, %s, 'Present', 'card_face' FROM class_sessions "
        "WHERE session_id = %s AND status = 'Active'",
        (session["session_id"], student["student_id"], scan_time, session["session_id"]),
    )
    if rows == 1:
        presence.consume_face(student["student_id"])
        logger.info("Present: %s (session %s)", student["student_id"], session["session_id"])
        telegram_service.notify_present(session["session_id"], student["student_id"])
        return {
            "ok": True,
            "code": "ok",
            "message": "Attendance recorded",
            "student_name": student["student_name"],
        }

    existing = database.fetch_one(
        "SELECT status FROM attendance WHERE session_id = %s AND student_id = %s",
        (session["session_id"], student["student_id"]),
    )
    if existing:
        return _reject("duplicate", "Already scanned")
    return _reject("no_active_class", "No active class")