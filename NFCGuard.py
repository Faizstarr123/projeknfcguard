"""NFCGuard.py - Entry point: login check, sidebar, page routing."""

import streamlit as st

import config
import ui

st.set_page_config(
    page_title=config.APP_NAME,
    page_icon="🛡️",
    layout="wide",
)

# Exactly four pages
pages = [
    st.Page("views/0_Dashboard.py", title="Dashboard", icon="📊", default=True),
    st.Page("views/1_Attendance.py", title="Attendance", icon="📋"),
    st.Page("views/2_Absence_Requests.py", title="Absence Requests", icon="📝"),
    st.Page("views/3_Class_Management.py", title="Class Management", icon="🏫"),
]

ui.require_login()       # shows the login form and stops if not logged in
ui.show_sidebar(pages)
ui.show_header()

# The built-in menu is hidden because ui.show_sidebar draws the menu itself
st.navigation(pages, position="hidden").run()