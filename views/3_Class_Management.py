"""views/3_Class_Management.py - Start and end classes."""

import html

import streamlit as st

import config
import database
from services import attendance_service as att
from services import session_service as ses

st.subheader("Class Management")

lecturer_id = st.session_state["lecturer_id"]

# Message left behind by the previous click (stays until the next click)
flash = st.session_state.pop("cm_flash", None)
if flash:
    kind, text = flash
    {"success": st.success, "error": st.error, "warning": st.warning}[kind](text)

# ---- Course selection ----
try:
    offerings = att.get_offerings(lecturer_id)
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
offering_id = st.selectbox(
    "Course", options=list(labels), format_func=labels.get, key="cm_course"
)

# ---- Timetable of the selected course ----
try:
    schedule = ses.get_schedule(offering_id)
except database.DatabaseError as err:
    st.error(str(err))
    st.stop()

with st.container(border=True):
    st.markdown("**Timetable**")
    if schedule:
        for s in schedule:
            day = ses.DAY_NAMES.get(int(s["day_of_week"]), str(s["day_of_week"]))
            start = att.to_time(s["start_time"]).strftime("%I:%M %p")
            end = att.to_time(s["end_time"]).strftime("%I:%M %p")
            st.write(f"{day}, {start} - {end}, Room {s['room']}")
    else:
        st.caption("No timetable found for this course.")


def _flash_and_rerun(kind: str, text: str) -> None:
    st.session_state["cm_flash"] = (kind, text)
    st.rerun()


def _show_start_panel(offering_id: int) -> None:
    st.info("No class is active in this room.")
    now = att.now_local()
    slot = ses.find_slot(offering_id, now)

    if slot is not None:
        start = att.to_time(slot["start_time"]).strftime("%I:%M %p")
        end = slot["end_dt"].strftime("%I:%M %p")
        st.write(f"Today's class: **{start} - {end}**, Room {slot['room']}")
    elif config.ALLOW_OFF_SCHEDULE:
        st.warning(
            "Test mode: this course has no class today. "
            "You may still start it (it will last 2 hours)."
        )
    else:
        st.warning(
            "This course has no class scheduled for today, "
            "or today's class has already finished."
        )

    can_start = slot is not None or config.ALLOW_OFF_SCHEDULE
    if st.button("Start Class", type="primary", disabled=not can_start, key="cm_start"):
        try:
            result = ses.start_session(offering_id, lecturer_id)
        except ses.SessionError as err:
            _flash_and_rerun("error", str(err))
        except database.DatabaseError as err:
            _flash_and_rerun("error", str(err))
        if result["reopened"]:
            _flash_and_rerun(
                "success",
                "Class resumed. Students who already scanned are kept as Present.",
            )
        _flash_and_rerun("success", "Class started. Students can scan their cards now.")


def _show_active_panel(active: dict) -> None:
    start_dt, end_dt = att.session_start_end(active)
    now = att.now_local()
    total, present, not_scanned = ses.get_session_counts(
        active["session_id"], active["offering_id"]
    )

    st.success("● ACTIVE - students can scan their cards now")
    st.markdown(
        f"<div style='font-size:1.8rem; font-weight:700; color:#1B2A4A; "
        f"line-height:1.3; margin-bottom:0.5rem;'>"
        f"{html.escape(active['course_name'])}</div>",
        unsafe_allow_html=True,
    )

    a1, a2, a3 = st.columns(3)
    a1.metric("Class Date", active["class_date"].strftime("%d %b %Y"))
    a2.metric("Start Time", start_dt.strftime("%I:%M %p"))
    a3.metric("End Time", end_dt.strftime("%I:%M %p") if end_dt else "-")

    b1, b2, b3 = st.columns(3)
    b1.metric("Remaining Time", att.format_remaining(end_dt, now))
    b2.metric("Students Present", f"{present} / {total}")
    b3.metric("Students Not Scanned", not_scanned)

    st.divider()
    confirm = st.checkbox(
        "Yes, end this class now. Students who have not scanned will be marked Absent.",
        key=f"cm_confirm_{active['session_id']}",
    )
    if st.button("End Class", type="primary", disabled=not confirm, key="cm_end"):
        try:
            result = ses.end_session(
                active["session_id"], lecturer_id=lecturer_id, manual=True
            )
        except ses.SessionError as err:
            _flash_and_rerun("error", str(err))
        except database.DatabaseError as err:
            _flash_and_rerun("error", str(err))
        if result is None:
            _flash_and_rerun("warning", "This class had already ended.")
        _flash_and_rerun(
            "success",
            f"Class ended. {len(result['absent'])} student(s) marked Absent.",
        )


@st.fragment(run_every=1)
def live_panel(offering_id: int) -> None:
    try:
        ses.auto_end_expired()
        active = ses.get_active_session()
    except database.DatabaseError as err:
        st.error(str(err))
        return

    if active is None:
        _show_start_panel(offering_id)
    elif active["lecturer_id"] != lecturer_id:
        st.warning(
            f"Another lecturer's class is active in this room "
            f"({active['course_name']}). You can start a class after it ends."
        )
    else:
        _show_active_panel(active)


live_panel(offering_id)