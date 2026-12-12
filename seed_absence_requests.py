"""seed_absence_requests.py - Sample absence requests. Run: python seed_absence_requests.py"""

import random
from io import BytesIO

from reportlab.pdfgen import canvas

import database
from services import absence_service as svc

rng = random.Random(7)

REASONS = [
    "I had a high fever and the doctor gave me medical leave.",
    "Family emergency. I had to travel back to my hometown.",
    "My bus broke down on the way to campus.",
    "I was admitted to the clinic for food poisoning.",
    "I represented the faculty in a university sports event.",
    "My grandmother passed away and I attended the funeral.",
    "I had a dental surgery appointment that morning.",
]


def make_pdf(title: str) -> bytes:
    buf = BytesIO()
    pdf = canvas.Canvas(buf)
    pdf.setFont("Helvetica-Bold", 16)
    pdf.drawString(72, 760, title)
    pdf.setFont("Helvetica", 11)
    pdf.drawString(72, 735, "Sample supporting document for NFCGuard testing.")
    pdf.save()
    return buf.getvalue()


def main() -> None:
    rows = database.fetch_all(
        "SELECT a.session_id, a.student_id, o.lecturer_id "
        "FROM attendance a "
        "JOIN class_sessions cs ON cs.session_id = a.session_id "
        "JOIN course_offerings o ON o.offering_id = cs.offering_id "
        "WHERE a.status = 'Absent' AND cs.status = 'Ended' "
        "ORDER BY a.session_id, a.student_id"
    )
    rng.shuffle(rows)

    created = []
    for row in rows:
        if len(created) >= 14:
            break
        document = None
        if len(created) % 2 == 0:
            document = svc.save_pdf(make_pdf(f"Medical Certificate - {row['student_id']}"))
        try:
            request_id = svc.create_request(
                row["student_id"], row["session_id"], rng.choice(REASONS), document
            )
        except svc.AbsenceError:
            continue  # already exists, skip
        created.append((request_id, row["lecturer_id"]))

    # Review 3 of them so every status can be seen on the page
    decisions = ["Accepted", "Accepted", "Rejected"]
    for (request_id, lecturer_id), decision in zip(created, decisions):
        svc.review_request(request_id, lecturer_id, decision)

    print(f"Created {len(created)} requests ({len(created) - 3} Pending).")


if __name__ == "__main__":
    main()