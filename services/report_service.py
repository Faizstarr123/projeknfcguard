"""services/report_service.py - Excel and PDF attendance reports."""

from io import BytesIO

import pandas as pd
from openpyxl.styles import Alignment, Font, PatternFill
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import cm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

import config
import database
from services import attendance_service as att

NAVY_HEX = "1B2A4A"
METHOD_LABELS = {"card_face": "Card + Face", "manual": "Manual"}
INTERIM_TEXT = (
    "INTERIM REPORT (class still active - Not Scanned students may still arrive)"
)


# ---------------------------------------------------------------
# Data
# ---------------------------------------------------------------

def get_course_info(offering_id: int) -> dict:
    return database.fetch_one(
        "SELECT c.course_id, c.course_name, o.section, o.semester, "
        "       l.lecturer_name "
        "FROM course_offerings o "
        "JOIN courses c ON c.course_id = o.course_id "
        "JOIN lecturers l ON l.lecturer_id = o.lecturer_id "
        "WHERE o.offering_id = %s",
        (offering_id,),
    )


def session_table(session: dict, offering_id: int) -> pd.DataFrame:
    """Student rows for one session."""
    rows = att.get_session_attendance(
        session["session_id"], offering_id, session["status"]
    )
    return pd.DataFrame({
        "Student ID": [r["student_id"] for r in rows],
        "Student Name": [r["student_name"] for r in rows],
        "Scan Time": [
            r["scan_time"].strftime("%H:%M:%S") if r["scan_time"] else "-"
            for r in rows
        ],
        "Status": [r["status"] for r in rows],
        "Method": [METHOD_LABELS.get(r.get("method"), "-") for r in rows],
    })


def course_summary(offering_id: int) -> pd.DataFrame:
    """One row per student: present, absent, with permission and percentage."""
    rows = database.fetch_all(
        "SELECT s.student_id, s.student_name, "
        "  COALESCE(SUM(a.status = 'Present' AND cs.status = 'Ended'), 0) AS present, "
        "  COALESCE(SUM(a.status = 'Absent' AND cs.status = 'Ended' "
        "               AND r.request_id IS NULL), 0) AS absent, "
        "  COALESCE(SUM(a.status = 'Absent' AND cs.status = 'Ended' "
        "               AND r.request_id IS NOT NULL), 0) AS excused "
        "FROM enrollments e "
        "JOIN students s ON s.student_id = e.student_id "
        "LEFT JOIN class_sessions cs ON cs.offering_id = e.offering_id "
        "LEFT JOIN attendance a "
        "       ON a.session_id = cs.session_id AND a.student_id = e.student_id "
        "LEFT JOIN absence_requests r "
        "       ON r.session_id = cs.session_id AND r.student_id = e.student_id "
        "      AND r.status = 'Accepted' "
        "WHERE e.offering_id = %s "
        "GROUP BY s.student_id, s.student_name "
        "ORDER BY s.student_id",
        (offering_id,),
    )
    data = []
    for r in rows:
        present, absent, excused = int(r["present"]), int(r["absent"]), int(r["excused"])
        counted = present + absent
        data.append({
            "Student ID": r["student_id"],
            "Student Name": r["student_name"],
            "Total Attendance": present,
            "Total Absence": absent,
            "With Permission": excused,
            "Attendance %": round(present / counted * 100, 1) if counted else 0.0,
        })
    return pd.DataFrame(data)


def _counts(df: pd.DataFrame) -> dict:
    return {
        "Total": len(df),
        "Present": int((df["Status"] == "Present").sum()),
        "Absent": int((df["Status"] == "Absent").sum()),
        "With Permission": int((df["Status"] == att.EXCUSED).sum()),
        "Not Scanned": int((df["Status"] == "Not Scanned").sum()),
    }


def _is_interim(session: dict | None) -> bool:
    return session is not None and session["status"] == "Active"


# ---------------------------------------------------------------
# Excel
# ---------------------------------------------------------------

def _style_sheet(ws, header_row: int) -> None:
    fill = PatternFill("solid", fgColor=NAVY_HEX)
    for cell in ws[header_row]:
        cell.fill = fill
        cell.font = Font(bold=True, color="FFFFFF")
        cell.alignment = Alignment(horizontal="center")
    for column in ws.columns:
        longest = max(
            (len(str(c.value)) for c in column if c.value is not None), default=8
        )
        ws.column_dimensions[column[0].column_letter].width = min(longest + 3, 45)


def build_excel(course: dict, session: dict | None, session_df: pd.DataFrame | None,
                summary_df: pd.DataFrame) -> bytes:
    buf = BytesIO()
    title = f"{course['course_id']} {course['course_name']} (Section {course['section']})"
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        if session is not None and session_df is not None:
            session_df.to_excel(writer, sheet_name="Session", index=False, startrow=4)
            ws = writer.sheets["Session"]
            ws["A1"] = title
            ws["A1"].font = Font(bold=True, size=13)
            ws["A2"] = f"Date: {session['class_date'].strftime('%d %b %Y')}"
            c = _counts(session_df)
            ws["A3"] = (
                f"Total {c['Total']} | Present {c['Present']} | "
                f"Absent {c['Absent']} | With Permission {c['With Permission']} | "
                f"Not Scanned {c['Not Scanned']}"
            )
            if _is_interim(session):
                ws["A4"] = INTERIM_TEXT
                ws["A4"].font = Font(bold=True, color="C0392B")
            _style_sheet(ws, 5)

        summary_df.to_excel(writer, sheet_name="Course Summary", index=False, startrow=2)
        ws = writer.sheets["Course Summary"]
        ws["A1"] = f"{title} - Attendance Summary"
        ws["A1"].font = Font(bold=True, size=13)
        _style_sheet(ws, 3)
    return buf.getvalue()


# ---------------------------------------------------------------
# PDF
# ---------------------------------------------------------------

def _pdf_table(df: pd.DataFrame, col_widths: list[float]) -> Table:
    data = [list(df.columns)] + df.astype(str).values.tolist()
    table = Table(data, colWidths=col_widths, repeatRows=1)
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#" + NAVY_HEX)),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#C9CED8")),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F3F5F9")]),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
    ]))
    return table


def build_pdf(course: dict, session: dict | None, session_df: pd.DataFrame | None,
              summary_df: pd.DataFrame) -> bytes:
    buf = BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=1.5 * cm, rightMargin=1.5 * cm,
                            topMargin=1.5 * cm, bottomMargin=1.5 * cm,
                            title="NFCGuard Attendance Report")
    styles = getSampleStyleSheet()
    story = [
        Paragraph(f"<b>{config.APP_NAME}</b> - Attendance Report", styles["Title"]),
        Paragraph(
            f"{course['course_id']} {course['course_name']} "
            f"(Section {course['section']}, {course['semester']})", styles["Heading3"]),
        Paragraph(f"Lecturer: {course['lecturer_name']}", styles["Normal"]),
        Paragraph(f"Generated: {att.now_local().strftime('%d %b %Y, %I:%M %p')}",
                  styles["Normal"]),
        Spacer(1, 0.5 * cm),
    ]

    if session is not None and session_df is not None:
        c = _counts(session_df)
        story += [
            Paragraph(f"Session: {session['class_date'].strftime('%A, %d %b %Y')}",
                      styles["Heading2"]),
            Paragraph(
                f"Total {c['Total']} | Present {c['Present']} | "
                f"Absent {c['Absent']} | With Permission {c['With Permission']} | "
                f"Not Scanned {c['Not Scanned']}",
                styles["Normal"],
            ),
        ]
        if _is_interim(session):
            story.append(Paragraph(
                f'<font color="#C0392B"><b>{INTERIM_TEXT}</b></font>',
                styles["Normal"],
            ))
        story += [
            Spacer(1, 0.3 * cm),
            _pdf_table(session_df, [2.8 * cm, 5 * cm, 2.4 * cm, 4.2 * cm, 3 * cm]),
            Spacer(1, 0.7 * cm),
        ]

    story += [
        Paragraph("Course Summary", styles["Heading2"]),
        Spacer(1, 0.2 * cm),
        _pdf_table(summary_df, [2.8 * cm, 5 * cm, 2.6 * cm, 2.6 * cm, 2.6 * cm, 2.4 * cm]),
    ]
    doc.build(story)
    return buf.getvalue()