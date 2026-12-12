"""views/2_Absence_Requests.py - Review student absence requests."""

import base64

import streamlit as st
from services import telegram_service as tg
import database
from services import absence_service as svc
from services import attendance_service as att

st.subheader("Absence Requests")

lecturer_id = st.session_state["lecturer_id"]

with st.expander("🔔 Telegram notifications for new requests"):
    try:
        linked = tg.lecturer_chat_id(lecturer_id) is not None
    except database.DatabaseError as err:
        st.error(str(err))
        linked = False

    if linked:
        st.success("Your Telegram is linked. You are notified when a student submits a request.")
        if st.button("Unlink Telegram", key="ar_tg_unlink"):
            tg.unlink_lecturer(lecturer_id)
            st.rerun()
    else:
        st.write("1. Click the button to get a 6-digit code (valid for 10 minutes).")
        st.write("2. Open the NFCGuard bot in Telegram and send: `/lecturer CODE`")
        if st.button("Generate link code", key="ar_tg_code"):
            st.session_state["ar_code"] = tg.create_link_code(lecturer_id)
        if st.session_state.get("ar_code"):
            st.code(st.session_state["ar_code"])

# Message left behind by the previous click
flash = st.session_state.pop("ar_flash", None)
if flash:
    kind, text = flash
    {"success": st.success, "error": st.error}[kind](text)

# ---- Filters ----
try:
    offerings = att.get_offerings(lecturer_id)
except database.DatabaseError as err:
    st.error(str(err))
    st.stop()

if not offerings:
    st.warning("No courses are assigned to your account.")
    st.stop()

labels = {None: "All my courses"}
labels.update({
    o["offering_id"]: f"{o['course_id']} - {o['course_name']} "
                      f"(Section {o['section']}, {o['semester']})"
    for o in offerings
})

f1, f2 = st.columns([2, 1])
offering_id = f1.selectbox(
    "Course", options=list(labels), format_func=labels.get, key="ar_course"
)
status_choice = f2.selectbox(
    "Status", ["Pending", "Accepted", "Rejected", "All"], key="ar_status"
)

try:
    totals = svc.count_by_status(lecturer_id)
    requests_list = svc.get_requests(
        lecturer_id,
        offering_id,
        None if status_choice == "All" else status_choice,
    )
except database.DatabaseError as err:
    st.error(str(err))
    st.stop()

m1, m2, m3 = st.columns(3)
m1.metric("Pending", totals["Pending"])
m2.metric("Accepted", totals["Accepted"])
m3.metric("Rejected", totals["Rejected"])


# ---- Helpers ----
def _review(request_id: int, decision: str) -> None:
    try:
        svc.review_request(request_id, lecturer_id, decision)
    except (svc.AbsenceError, database.DatabaseError) as err:
        st.session_state["ar_flash"] = ("error", str(err))
    else:
        st.session_state["ar_flash"] = (
            "success",
            f"Request {decision.lower()}. A Telegram notification is sent "
            f"if the student has linked their account.",
        )
    st.rerun()


def _show_pdf(request_id: int, filename: str) -> None:
    data = svc.read_pdf(filename)
    if data is None:
        st.error("The supporting document is missing or not a valid PDF.")
        return
    st.download_button(
        "Download PDF", data, file_name=f"request_{request_id}.pdf",
        mime="application/pdf", key=f"ar_dl_{request_id}",
    )
    if hasattr(st, "pdf"):
        try:
            st.pdf(data, height=600)
            return
        except Exception:
            pass  # viewer package not installed, use the fallback below
    encoded = base64.b64encode(data).decode()
    st.markdown(
        f'<iframe src="data:application/pdf;base64,{encoded}" '
        f'width="100%" height="600" type="application/pdf"></iframe>',
        unsafe_allow_html=True,
    )


def _show_request(r: dict) -> None:
    rid = r["request_id"]
    with st.container(border=True):
        top_left, top_right = st.columns([3, 1])
        top_left.markdown(f"**Request #{rid}**")
        top_right.markdown(f"**{r['status']}**")

        c1, c2, c3 = st.columns(3)
        c1.caption("Student ID")
        c1.write(r["student_id"])
        c2.caption("Student Name")
        c2.write(r["student_name"])
        c3.caption("Course")
        c3.write(f"{r['course_id']} {r['course_name']} ({r['section']})")

        st.caption("Reason")
        st.text(r["reason"])  # plain text: nothing a student typed is rendered as HTML

        st.caption("Supporting document")
        if r["document_path"]:
            pdf_key = f"ar_show_{rid}"
            if st.session_state.get(pdf_key):
                if st.button("Hide PDF", key=f"ar_hide_{rid}"):
                    st.session_state[pdf_key] = False
                    st.rerun()
                _show_pdf(rid, r["document_path"])
            elif st.button("View PDF", key=f"ar_view_{rid}"):
                st.session_state[pdf_key] = True
                st.rerun()
        else:
            st.write("No document attached.")

        if r["status"] == "Pending":
            b1, b2, _ = st.columns([1, 1, 4])
            if b1.button("Accept", type="primary", key=f"ar_acc_{rid}"):
                _review(rid, "Accepted")
            if b2.button("Reject", key=f"ar_rej_{rid}"):
                _review(rid, "Rejected")
        else:
            when = (
                r["reviewed_at"].strftime("%d %b %Y, %I:%M %p")
                if r["reviewed_at"] else "-"
            )
            st.caption(f"{r['status']} by {r['reviewer_name'] or '-'} on {when}")


# ---- Requests, grouped by class date (already sorted newest first) ----
if not requests_list:
    st.info("No requests found.")

groups: dict = {}
for r in requests_list:
    groups.setdefault(r["class_date"], []).append(r)

for class_date, items in groups.items():
    pending_here = sum(1 for x in items if x["status"] == "Pending")
    title = f"{class_date.strftime('%A, %d %b %Y')}  ({len(items)} request(s)"
    title += f", {pending_here} pending)" if pending_here else ")"

    with st.expander(title, expanded=pending_here > 0):
        for r in items:
            _show_request(r)