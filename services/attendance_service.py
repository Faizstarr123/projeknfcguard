"""services/attendance_service.py - Queries used by the dashboard."""

from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

import config
import database


def now_local() -> datetime:
    """Current Malaysian time (no timezone attached, to match MySQL values)."""
    return datetime.now(ZoneInfo(config.APP_TIMEZONE)).replace(tzinfo=None)


def to_time(value) -> time:
    """MySQL TIME can come back as timedelta, time or datetime. Make it a time."""
    if isinstance(value, timedelta):
        total = int(value.total_seconds())
        return time(total // 3600 % 24, total % 3600 // 60, total % 60)
    if isinstance(value, datetime):
        return value.time()
    return value


def session_start_end(session: dict) -> tuple[datetime, datetime | None]:
    """Return the session's start and end as full datetimes."""
    start = datetime.combine(session["class_date"], to_time(session["start_time"]))
    end = None
    if session.get("end_time") is not None:
        end = datetime.combine(session["class_date"], to_time(session["end_time"]))
    return start, end


def format_remaining(end: datetime | None, now: datetime) -> str:
    """Return remaining time as HH:MM:SS."""
    if end is None:
        return "-"
    seconds = int((end - now).total_seconds())
    if seconds <= 0:
        return "Time is up"
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


def get_offerings(lecturer_id: str) -> list[dict]:
    """Courses (offerings) taught by this lecturer."""
    return database.fetch_all(
        "SELECT o.offering_id, c.course_id, c.course_name, o.semester, o.section "
        "FROM course_offerings o "
        "JOIN courses c ON c.course_id = o.course_id "
        "WHERE o.lecturer_id = %s "
        "ORDER BY c.course_name, o.section",
        (lecturer_id,),
    )


def get_current_session(offering_id: int) -> dict | None:
    """The Active session if there is one, otherwise the most recent session."""
    active = database.fetch_one(
        "SELECT session_id, offering_id, class_date, start_time, end_time, status "
        "FROM class_sessions WHERE offering_id = %s AND status = 'Active' "
        "ORDER BY session_id DESC LIMIT 1",
        (offering_id,),
    )
    if active:
        return active
    return database.fetch_one(
        "SELECT session_id, offering_id, class_date, start_time, end_time, status "
        "FROM class_sessions WHERE offering_id = %s "
        "ORDER BY class_date DESC, session_id DESC LIMIT 1",
        (offering_id,),
    )


def get_dashboard_data(offering_id: int) -> dict:
    """Collect everything the dashboard needs in one dictionary."""
    now = now_local()
    session = get_current_session(offering_id)

    total = database.fetch_one(
        "SELECT COUNT(*) AS n FROM enrollments WHERE offering_id = %s",
        (offering_id,),
    )["n"]

    data = {
        "now": now,
        "session": session,
        "total": total,
        "present": 0,
        "absent": 0,
        "not_scanned": total,
        "rate": 0.0,
        "recent": [],
    }
    if session is None:
        return data

    counts = database.fetch_one(
        "SELECT COALESCE(SUM(status = 'Present'), 0) AS present, "
        "       COALESCE(SUM(status = 'Absent'), 0) AS absent "
        "FROM attendance WHERE session_id = %s",
        (session["session_id"],),
    )
    present = int(counts["present"])
    absent = int(counts["absent"])

    # "Not Scanned" is calculated, never stored in MySQL.
    data["present"] = present
    data["absent"] = absent
    data["not_scanned"] = max(total - present - absent, 0)
    data["rate"] = round(present / total * 100, 1) if total else 0.0

    data["recent"] = database.fetch_all(
        "SELECT a.student_id, s.student_name, a.scan_time "
        "FROM attendance a JOIN students s ON s.student_id = a.student_id "
        "WHERE a.session_id = %s AND a.status = 'Present' "
        "ORDER BY a.scan_time DESC LIMIT 10",
        (session["session_id"],),
    )
    return data


# ---------------------------------------------------------------
# Stage 4: Attendance page
# ---------------------------------------------------------------

EXCUSED = "Absent (With Permission)"


def resolve_status(recorded_status, session_status: str, excused: bool = False) -> str:
    """Present/Absent as saved; Not Scanned while Active; Excused if request Accepted."""
    if recorded_status == "Absent" and excused:
        return EXCUSED
    if recorded_status:
        return recorded_status
    return "Not Scanned" if session_status == "Active" else "Absent"


def get_session_attendance(session_id: int, offering_id: int, session_status: str) -> list[dict]:
    """Every enrolled student with their status for one session."""
    rows = database.fetch_all(
        "SELECT s.student_id, s.student_name, a.scan_time, a.status AS recorded, "
        "       a.method, (r.request_id IS NOT NULL) AS excused "
        "FROM enrollments e "
        "JOIN students s ON s.student_id = e.student_id "
        "LEFT JOIN attendance a "
        "       ON a.session_id = %s AND a.student_id = e.student_id "
        "LEFT JOIN absence_requests r "
        "       ON r.session_id = %s AND r.student_id = e.student_id "
        "      AND r.status = 'Accepted' "
        "WHERE e.offering_id = %s "
        "ORDER BY s.student_id",
        (session_id, session_id, offering_id),
    )
    for row in rows:
        row["status"] = resolve_status(row["recorded"], session_status, bool(row["excused"]))
    return rows


def session_label(session: dict) -> str:
    """Text shown in the date dropdown."""
    start = to_time(session["start_time"]).strftime("%I:%M %p")
    end = (
        to_time(session["end_time"]).strftime("%I:%M %p")
        if session["end_time"] is not None
        else "-"
    )
    return (
        f"{session['class_date'].strftime('%d %b %Y')}, "
        f"{start} - {end} ({session['status']})"
    )


def get_enrolled_students(offering_id: int) -> list[dict]:
    """Students enrolled in a course."""
    return database.fetch_all(
        "SELECT s.student_id, s.student_name "
        "FROM enrollments e JOIN students s ON s.student_id = e.student_id "
        "WHERE e.offering_id = %s ORDER BY s.student_id",
        (offering_id,),
    )


def get_student_history(offering_id: int, student_id: str) -> list[dict]:
    """One student's status for every session of a course."""
    rows = database.fetch_all(
        "SELECT cs.session_id, cs.class_date, cs.start_time, cs.end_time, "
        "       cs.status AS session_status, a.scan_time, a.status AS recorded, "
        "       (r.request_id IS NOT NULL) AS excused "
        "FROM class_sessions cs "
        "LEFT JOIN attendance a "
        "       ON a.session_id = cs.session_id AND a.student_id = %s "
        "LEFT JOIN absence_requests r "
        "       ON r.session_id = cs.session_id AND r.student_id = %s "
        "      AND r.status = 'Accepted' "
        "WHERE cs.offering_id = %s "
        "ORDER BY cs.class_date DESC, cs.session_id DESC",
        (student_id, student_id, offering_id),
    )
    for row in rows:
        row["status"] = resolve_status(
            row["recorded"], row["session_status"], bool(row["excused"])
        )
    return rows


def get_sessions(offering_id: int) -> list[dict]:
    """All class sessions for a course offering, newest first."""
    return database.fetch_all(
        "SELECT session_id, offering_id, schedule_id, class_date, "
        "       start_time, end_time, status "
        "FROM class_sessions WHERE offering_id = %s "
        "ORDER BY class_date DESC, session_id DESC",
        (offering_id,),
    )