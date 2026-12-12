"""views/0_Dashboard.py - Dashboard (refreshes by itself every 3 seconds)."""

import pandas as pd
import streamlit as st

import database
from services import attendance_service as svc

st.subheader("Dashboard")
st.caption(f"Today: {svc.now_local().strftime('%A, %d %B %Y')}")

# ---- Course selection (outside the auto-refresh part) ----
try:
    offerings = svc.get_offerings(st.session_state["lecturer_id"])
except database.DatabaseError as err:
    st.error(str(err))
    st.stop()

if not offerings:
    st.warning("No courses are assigned to your account.")
    st.stop()

labels = {
    o["offering_id"]: f"{o['course_id']} - {o['course_name']} "
                      f"(Section {o['section']}, {o['semester']})"
    for o in offerings
}
names = {o["offering_id"]: o["course_name"] for o in offerings}

offering_id = st.selectbox("Course", options=list(labels), format_func=labels.get)


# ---- Auto-refreshing part ----
@st.fragment(run_every=3)
def live_dashboard(offering_id: int, course_name: str) -> None:
    try:
        d = svc.get_dashboard_data(offering_id)
    except database.DatabaseError as err:
        st.error(str(err))
        return

    # Summary numbers
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Total Students", d["total"])
    c2.metric("Present", d["present"])
    c3.metric("Absent", d["absent"])
    c4.metric("Attendance Rate", f"{d['rate']}%")

    # Active class status
    st.markdown("#### Active Class Status")
    session = d["session"]
    with st.container(border=True):
        if session is None:
            st.info("No class session has been started for this course yet.")
        else:
            is_active = session["status"] == "Active"
            if is_active:
                st.success("● ACTIVE - students can scan their cards now")
            else:
                st.warning("No active class. Showing the most recent session (Ended).")

            start_dt, end_dt = svc.session_start_end(session)

            st.markdown(
                f"<div style='font-size:1.8rem; font-weight:700; color:#1B2A4A; "
                f"line-height:1.3; margin-bottom:0.5rem;'>{course_name}</div>",
                unsafe_allow_html=True,
            )

            r1b, r1c, r1d = st.columns(3)
            r1b.metric("Class Date", session["class_date"].strftime("%d %b %Y"))
            r1c.metric("Start Time", start_dt.strftime("%I:%M %p"))
            r1d.metric("End Time", end_dt.strftime("%I:%M %p") if end_dt else "-")

            r2a, r2b, r2c = st.columns(3)
            r2a.metric(
                "Remaining Time",
                svc.format_remaining(end_dt, d["now"]) if is_active else "-",
            )
            r2b.metric("Students Present", d["present"])
            r2c.metric("Students Not Scanned", d["not_scanned"])

    # Recent attendance
    st.markdown("#### Recent Attendance")
    if d["recent"]:
        df = pd.DataFrame(d["recent"])
        df["scan_time"] = pd.to_datetime(df["scan_time"]).dt.strftime("%H:%M:%S")
        df = df.rename(columns={
            "student_id": "Student ID",
            "student_name": "Student Name",
            "scan_time": "Scan Time",
        })
        st.dataframe(df, hide_index=True)
    else:
        st.caption("No scans yet.")

    st.caption(f"Updates automatically every 3 seconds. Last update: "
               f"{d['now'].strftime('%H:%M:%S')}")


live_dashboard(offering_id, names[offering_id])