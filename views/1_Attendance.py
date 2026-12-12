"""views/1_Attendance.py - Attendance records, search and student history."""

import pandas as pd
import streamlit as st
from services import report_service

import database
from services import attendance_service as svc
from services import session_service as ses

METHOD_LABELS = {"card_face": "Card + Face", "manual": "Manual"}

st.subheader("Attendance")

# Message left behind by the previous click
flash = st.session_state.pop("att_flash", None)
if flash:
    kind, text = flash
    {"success": st.success, "error": st.error}[kind](text)

# ---- Course filter ----
try:
    offerings = svc.get_offerings(st.session_state["lecturer_id"])
except database.DatabaseError as err:
    st.error(str(err))
    st.stop()

if not offerings:
    st.warning("No courses are assigned to your account.")
    st.stop()

course_labels = {
    o["offering_id"]: f"{o['course_id']} - {o['course_name']} "
                      f"(Section {o['section']}, {o['semester']})"
    for o in offerings
}
offering_id = st.selectbox(
    "Course", options=list(course_labels), format_func=course_labels.get,
    key="att_course",
)

tab_session, tab_student = st.tabs(["Session Attendance", "Student History"])

# ===============================================================
# TAB 1: attendance of one session
# ===============================================================
with tab_session:
    try:
        sessions = svc.get_sessions(offering_id)
    except database.DatabaseError as err:
        st.error(str(err))
        st.stop()

    if not sessions:
        st.info("No class sessions for this course yet.")
    else:
        by_id = {s["session_id"]: s for s in sessions}
        col_date, col_search = st.columns(2)
        session_id = col_date.selectbox(
            "Date / Session",
            options=list(by_id),
            format_func=lambda sid: svc.session_label(by_id[sid]),
            key="att_session",
        )
        search = col_search.text_input(
            "Search student (ID or name)", max_chars=50, key="att_search"
        ).strip()

        session = by_id[session_id]
        rows = svc.get_session_attendance(
            session_id, offering_id, session["status"]
        )
        df = pd.DataFrame(rows)

        # Summary numbers (for the whole session, before searching)
        m1, m2, m3, m4, m5 = st.columns(5)
        m1.metric("Total Students", len(df))
        m2.metric("Present", int((df["status"] == "Present").sum()))
        m3.metric("Absent", int((df["status"] == "Absent").sum()))
        m4.metric("With Permission", int((df["status"] == svc.EXCUSED).sum()))
        m5.metric("Not Scanned", int((df["status"] == "Not Scanned").sum()))

        # Search filter
        if search:
            keyword = search.lower()
            match = (
                df["student_id"].str.lower().str.contains(keyword, regex=False)
                | df["student_name"].str.lower().str.contains(keyword, regex=False)
            )
            df = df[match]

        table = pd.DataFrame({
            "Student ID": df["student_id"],
            "Student Name": df["student_name"],
            "Scan Time": pd.to_datetime(df["scan_time"]).dt.strftime("%H:%M:%S").fillna("-"),
            "Status": df["status"],
            "Method": df["method"].map(METHOD_LABELS).fillna("-"),
        })

        if table.empty:
            st.caption("No students match your search.")
        else:
            st.dataframe(table, hide_index=True, use_container_width=True)

        # ---- Manual attendance by the lecturer ----
        with st.expander("Mark a student Present manually (forgot card or reader problem)"):
            not_present = [r for r in rows if r["status"] != "Present"]
            if not not_present:
                st.caption("Every student in this session is already Present.")
            else:
                options = {
                    r["student_id"]: f"{r['student_id']} - {r['student_name']} ({r['status']})"
                    for r in not_present
                }
                chosen_student = st.selectbox(
                    "Student", options=list(options), format_func=options.get,
                    key=f"att_manual_student_{session_id}",
                )
                st.caption(
                    "The record is saved as Manual with your name, "
                    "so it can be told apart from a card and face scan."
                )
                if st.button("Mark Present", type="primary", key=f"att_manual_btn_{session_id}"):
                    try:
                        done = ses.mark_present_manual(
                            session_id, chosen_student, st.session_state["lecturer_id"]
                        )
                    except (ses.SessionError, database.DatabaseError) as err:
                        st.session_state["att_flash"] = ("error", str(err))
                    else:
                        st.session_state["att_flash"] = (
                            "success",
                            f"{done['student_name']} ({done['student_id']}) marked Present manually.",
                        )
                    st.rerun()

# ===============================================================
# TAB 2: one student's history
# ===============================================================
with tab_student:
    students = svc.get_enrolled_students(offering_id)
    if not students:
        st.info("No students are enrolled in this course.")
    else:
        names = {s["student_id"]: f"{s['student_id']} - {s['student_name']}" for s in students}

        find = st.text_input(
            "Search student (matric number or name)",
            max_chars=50, key="att_student_search",
        ).strip().lower()

        matches = {
            sid: label for sid, label in names.items()
            if find in label.lower()
        }
        if not matches:
            st.caption("No student matches your search.")
            st.stop()

        student_id = st.selectbox(
            f"Student ({len(matches)} found)",
            options=list(matches), format_func=matches.get,
            key="att_student",
        )

        history = svc.get_student_history(offering_id, student_id)
        if not history:
            st.info("No class sessions for this course yet.")
        else:
            hdf = pd.DataFrame(history)

            # Only finished results count. "Not Scanned" (class still running) is excluded.
            present = int((hdf["status"] == "Present").sum())
            absent = int((hdf["status"] == "Absent").sum())
            excused = int((hdf["status"] == svc.EXCUSED).sum())
            counted = present + absent          # excused sessions are not counted
            percent = round(present / counted * 100, 1) if counted else 0.0

            h1, h2, h3, h4 = st.columns(4)
            h1.metric("Total Attendance", present)
            h2.metric("Total Absence", absent)
            h3.metric("With Permission", excused)
            h4.metric("Attendance Percentage", f"{percent}%")

            htable = pd.DataFrame({
                "Class Date": pd.to_datetime(hdf["class_date"]).dt.strftime("%d %b %Y"),
                "Time": hdf.apply(
                    lambda r: f"{svc.to_time(r['start_time']).strftime('%I:%M %p')}",
                    axis=1,
                ),
                "Scan Time": pd.to_datetime(hdf["scan_time"]).dt.strftime("%H:%M:%S").fillna("-"),
                "Status": hdf["status"],
            })
            st.dataframe(htable, hide_index=True, use_container_width=True)


            # ===============================================================
# Export report
# ===============================================================
st.divider()
st.markdown("#### Export Report")

try:
    course = report_service.get_course_info(offering_id)
    summary_df = report_service.course_summary(offering_id)
    exp_sessions = svc.get_sessions(offering_id)
except database.DatabaseError as err:
    st.error(str(err))
    st.stop()

scope_options = {"Course summary only": None}
for s in exp_sessions:
    scope_options[f"Session: {svc.session_label(s)}"] = s
scope = st.selectbox("Report contents", list(scope_options), key="exp_scope")
chosen = scope_options[scope]

session_df = report_service.session_table(chosen, offering_id) if chosen else None

stamp = svc.now_local().strftime("%Y%m%d")
base_name = f"attendance_{course['course_id']}_S{course['section']}_{stamp}"

b1, b2, _ = st.columns([1, 1, 3])
b1.download_button(
    "Download Excel",
    report_service.build_excel(course, chosen, session_df, summary_df),
    file_name=f"{base_name}.xlsx",
    mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    key="exp_xlsx",
)
b2.download_button(
    "Download PDF",
    report_service.build_pdf(course, chosen, session_df, summary_df),
    file_name=f"{base_name}.pdf",
    mime="application/pdf",
    key="exp_pdf",
)