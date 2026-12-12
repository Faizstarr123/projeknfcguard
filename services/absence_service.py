"""services/absence_service.py - Absence requests and supporting PDFs."""

import logging
import re
import uuid
from services import telegram_service
import config
import database
from services import attendance_service as att

logger = logging.getLogger("nfcguard.absence")

MIN_REASON = 5
MAX_REASON = 500
_FILENAME = re.compile(r"^[A-Za-z0-9_-]{1,80}\.pdf$")


class AbsenceError(Exception):
    """A problem the user can understand. The message is shown on screen."""


# ---------------------------------------------------------------
# PDF files
# ---------------------------------------------------------------

def save_pdf(data: bytes) -> str:
    """Check a PDF and save it with a random name. Returns the file name."""
    max_bytes = config.MAX_PDF_MB * 1024 * 1024
    if not data or len(data) > max_bytes:
        raise AbsenceError(f"The PDF must be smaller than {config.MAX_PDF_MB} MB.")
    if not data.startswith(b"%PDF-"):
        raise AbsenceError("The file is not a valid PDF.")
    name = f"{uuid.uuid4().hex}.pdf"
    (config.UPLOAD_DIR / name).write_bytes(data)
    return name


def read_pdf(filename: str | None) -> bytes | None:
    """Read a saved PDF. Returns None if the name or file is not safe."""
    if not filename or not _FILENAME.match(filename):
        return None
    path = (config.UPLOAD_DIR / filename).resolve()
    if path.parent != config.UPLOAD_DIR.resolve() or not path.is_file():
        return None
    data = path.read_bytes()
    return data if data.startswith(b"%PDF-") else None


# ---------------------------------------------------------------
# Requests
# ---------------------------------------------------------------

def create_request(
    student_id: str, session_id: int, reason: str, document_name: str | None = None
) -> int:
    """Save a new Pending request. Used by the Telegram bot (Stage 8)."""
    reason = (reason or "").strip()
    if not MIN_REASON <= len(reason) <= MAX_REASON:
        raise AbsenceError(
            f"The reason must be {MIN_REASON} to {MAX_REASON} characters."
        )

    absent = database.fetch_one(
        "SELECT 1 AS ok FROM attendance a "
        "JOIN class_sessions cs ON cs.session_id = a.session_id "
        "WHERE a.session_id = %s AND a.student_id = %s "
        "AND a.status = 'Absent' AND cs.status = 'Ended'",
        (session_id, student_id),
    )
    if absent is None:
        raise AbsenceError("You were not marked absent in that class.")

    if database.fetch_one(
        "SELECT request_id FROM absence_requests "
        "WHERE session_id = %s AND student_id = %s",
        (session_id, student_id),
    ):
        raise AbsenceError("A request for this class was already submitted.")

    now = att.now_local().replace(microsecond=0)
    try:
        _, new_id = database.execute(
            "INSERT INTO absence_requests "
            "(session_id, student_id, reason, document_path, submitted_at, status) "
            "VALUES (%s, %s, %s, %s, %s, 'Pending')",
            (session_id, student_id, reason, document_name, now),
        )
    except database.DatabaseError as err:
        raise AbsenceError("The request could not be saved.") from err
    telegram_service.notify_new_request(new_id)
    return new_id


def get_requests(
    lecturer_id: str, offering_id: int | None = None, status: str | None = None
) -> list[dict]:
    """Requests for this lecturer's own courses, newest class date first."""
    query = (
        "SELECT r.request_id, r.session_id, r.student_id, s.student_name, "
        "       c.course_id, c.course_name, o.section, cs.class_date, "
        "       r.reason, r.document_path, r.submitted_at, r.status, "
        "       rl.lecturer_name AS reviewer_name, r.reviewed_at "
        "FROM absence_requests r "
        "JOIN students s ON s.student_id = r.student_id "
        "JOIN class_sessions cs ON cs.session_id = r.session_id "
        "JOIN course_offerings o ON o.offering_id = cs.offering_id "
        "JOIN courses c ON c.course_id = o.course_id "
        "LEFT JOIN lecturers rl ON rl.lecturer_id = r.reviewed_by "
        "WHERE o.lecturer_id = %s"
    )
    params: list = [lecturer_id]
    if offering_id is not None:
        query += " AND o.offering_id = %s"
        params.append(offering_id)
    if status in ("Pending", "Accepted", "Rejected"):
        query += " AND r.status = %s"
        params.append(status)
    query += " ORDER BY cs.class_date DESC, c.course_id, r.submitted_at DESC"
    return database.fetch_all(query, tuple(params))


def count_pending(lecturer_id: str) -> int:
    row = database.fetch_one(
        "SELECT COUNT(*) AS n FROM absence_requests r "
        "JOIN class_sessions cs ON cs.session_id = r.session_id "
        "JOIN course_offerings o ON o.offering_id = cs.offering_id "
        "WHERE o.lecturer_id = %s AND r.status = 'Pending'",
        (lecturer_id,),
    )
    return int(row["n"])


def count_by_status(lecturer_id: str) -> dict:
    """Pending / Accepted / Rejected totals for this lecturer's courses."""
    rows = database.fetch_all(
        "SELECT r.status, COUNT(*) AS n FROM absence_requests r "
        "JOIN class_sessions cs ON cs.session_id = r.session_id "
        "JOIN course_offerings o ON o.offering_id = cs.offering_id "
        "WHERE o.lecturer_id = %s GROUP BY r.status",
        (lecturer_id,),
    )
    counts = {"Pending": 0, "Accepted": 0, "Rejected": 0}
    for row in rows:
        if row["status"] in counts:
            counts[row["status"]] = int(row["n"])
    return counts


def review_request(request_id: int, lecturer_id: str, decision: str) -> dict:
    """
    Accept or reject a Pending request of this lecturer's own course.
    Sends a Telegram notification to the student after saving.
    """
    if decision not in ("Accepted", "Rejected"):
        raise AbsenceError("Invalid decision.")

    now = att.now_local().replace(microsecond=0)
    with database.get_db() as conn:
        cur = conn.cursor(dictionary=True, buffered=True)
        try:
            cur.execute(
                "SELECT r.request_id, r.student_id, r.status, cs.class_date, "
                "       c.course_name "
                "FROM absence_requests r "
                "JOIN class_sessions cs ON cs.session_id = r.session_id "
                "JOIN course_offerings o ON o.offering_id = cs.offering_id "
                "JOIN courses c ON c.course_id = o.course_id "
                "WHERE r.request_id = %s AND o.lecturer_id = %s "
                "FOR UPDATE OF r",
                (request_id, lecturer_id),
            )
            row = cur.fetchone()
            if row is None:
                raise AbsenceError("Request not found for your courses.")
            if row["status"] != "Pending":
                raise AbsenceError(f"This request was already {row['status']}.")

            cur.execute(
                "UPDATE absence_requests "
                "SET status = %s, reviewed_by = %s, reviewed_at = %s "
                "WHERE request_id = %s AND status = 'Pending'",
                (decision, lecturer_id, now, request_id),
            )
            logger.info("Request %s %s by %s", request_id, decision, lecturer_id)
            result = {
                "request_id": request_id,
                "student_id": row["student_id"],
                "course_name": row["course_name"],
                "class_date": row["class_date"],
                "decision": decision,
            }
        finally:
            cur.close()

    telegram_service.notify_review(result)
    return result