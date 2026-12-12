"""ui.py - Shared styling, sidebar, login form and 'require login' check."""

import base64
import html

import streamlit as st

import config
from services import auth_service, login_guard

NAVY = "#1B2A4A"
LIGHT_GREY = "#F3F5F9"
LOGO_PATH = config.BASE_DIR / "assets" / "logo.png"

_CSS = f"""
<style>
    /* Beri ruang di atas supaya tajuk tidak terpotong */
    .block-container,
    [data-testid="stMainBlockContainer"] {{
        padding-top: 5rem !important;
    }}

    [data-testid="stSidebar"] {{ background-color: {NAVY}; }}
    [data-testid="stSidebar"] p,
    [data-testid="stSidebar"] label,
    [data-testid="stSidebar"] [data-testid="stCaptionContainer"] {{
        color: #FFFFFF;
    }}

    /* Butang Logout: latar putih, tulisan navy */
    [data-testid="stSidebar"] button {{
        background-color: #FFFFFF !important;
        border: 1px solid #FFFFFF !important;
    }}
    [data-testid="stSidebar"] button,
    [data-testid="stSidebar"] button * {{
        color: {NAVY} !important;
        -webkit-text-fill-color: {NAVY} !important;
        font-weight: 600;
    }}

    .nfc-title {{
        color: {NAVY}; font-size: 2.2rem; font-weight: 700;
        margin: 0; line-height: 1.4;
    }}
    .nfc-tagline {{ color: #6B7280; margin-top: 0; margin-bottom: 1.5rem; }}
    .nfc-card {{
        background: {LIGHT_GREY}; border-radius: 10px; padding: 1.2rem 1.4rem;
        border-left: 5px solid {NAVY};
    }}

    /* Butang utama (Login dan lain-lain): latar navy, tulisan putih */
    [data-testid="stMain"] button[kind="primary"],
    [data-testid="stMain"] button[data-testid="stBaseButton-primaryFormSubmit"],
    [data-testid="stMain"] button[data-testid="stBaseButton-primary"] {{
        background-color: {NAVY} !important;
        border-color: {NAVY} !important;
    }}
    [data-testid="stMain"] button[kind="primary"] *,
    [data-testid="stMain"] button[data-testid="stBaseButton-primaryFormSubmit"] *,
    [data-testid="stMain"] button[data-testid="stBaseButton-primary"] * {{
        color: #FFFFFF !important;
        -webkit-text-fill-color: #FFFFFF !important;
    }}

    /* Logo dalam kotak putih */
    .nfc-logo {{
        background: #FFFFFF;
        border-radius: 8px;
        padding: 6px 10px;
        width: 150px;
        margin-top: -2.5rem;
        margin-bottom: 0.9rem;
    }}
    .nfc-logo img {{
        width: 100%;
        display: block;
    }}

    /* Nama aplikasi dan "Logged in as" dirapatkan */
    .nfc-side-name {{
        color: #FFFFFF;
        font-weight: 700;
        font-size: 1rem;
        margin: 0;
        line-height: 1.3;
    }}
    .nfc-side-user {{
        color: #AEB6C6;
        font-size: 0.85rem;
        margin: 0.1rem 0 0 0;
        line-height: 1.3;
    }}

    /* Anak panah turun sedikit */
    [data-testid="stSidebarCollapseButton"] {{
        margin-top: 0.8rem;
    }}

    /* Menu yang dilukis sendiri */
    [data-testid="stSidebar"] [data-testid="stPageLink-NavLink"] {{
        border-radius: 8px;
    }}
    [data-testid="stSidebar"] [data-testid="stPageLink-NavLink"] * {{
        color: #FFFFFF !important;
    }}
    [data-testid="stSidebar"] [data-testid="stPageLink-NavLink"][aria-current="page"] {{
        background-color: rgba(255, 255, 255, 0.15);
    }}

    /* Logout di paling bawah sidebar */
    [data-testid="stSidebarContent"] {{
        display: flex;
        flex-direction: column;
        min-height: 100vh;
    }}
    [data-testid="stSidebarUserContent"] {{
        display: flex;
        flex-direction: column;
        flex: 1 1 auto;
        min-height: calc(100vh - 1rem);
    }}
    [data-testid="stSidebarUserContent"] > div {{
        flex: 1 1 auto;
        display: flex;
        flex-direction: column;
    }}
    [data-testid="stSidebar"] .st-key-logout_btn {{
        margin-top: auto;
        padding-bottom: 0.1rem;
    }}

    #MainMenu, footer {{ visibility: hidden; }}
</style>
"""


def apply_style() -> None:
    st.markdown(_CSS, unsafe_allow_html=True)


def show_header() -> None:
    st.markdown(f'<p class="nfc-title">{config.APP_NAME}</p>', unsafe_allow_html=True)
    st.markdown(
        f'<p class="nfc-tagline">{config.APP_TAGLINE}</p>', unsafe_allow_html=True
    )


def is_logged_in() -> bool:
    return st.session_state.get("lecturer_id") is not None


def logout() -> None:
    for key in ("lecturer_id", "lecturer_name"):
        st.session_state.pop(key, None)


@st.fragment(run_every=1)
def _lock_countdown() -> None:
    """Counts down by itself every second, then reloads the login form."""
    left = login_guard.longest_lock()
    if left <= 0:
        st.rerun()  # lock finished, so show the form again
    else:
        st.error(
            f"Too many failed attempts. The login form is locked. "
            f"Try again in {left} second(s)."
        )


def _show_login_form() -> None:
    """Draw the login page."""
    _, middle, _ = st.columns([1, 1.2, 1])
    with middle:
        show_header()

        # If locked, show the countdown instead of the form (also after refresh)
        if login_guard.longest_lock() > 0:
            _lock_countdown()
            return

        with st.form("login_form"):
            username = st.text_input("Username")
            password = st.text_input("Password", type="password")
            submitted = st.form_submit_button(
                "Login", type="primary", use_container_width=True
            )

        if not submitted:
            return

        if not username.strip() or not password:
            st.warning("Please enter both username and password.")
            return

        try:
            lecturer = auth_service.authenticate(username, password)
        except Exception:
            st.error("The system could not check your login. Please try again later.")
            return

        if lecturer is None:
            login_guard.record_failure(username)
            if login_guard.longest_lock() > 0:
                st.rerun()  # 5th wrong attempt: switch to the countdown now
            st.error("Incorrect username or password.")
            return

        login_guard.clear(username)
        st.session_state["lecturer_id"] = lecturer["lecturer_id"]
        st.session_state["lecturer_name"] = lecturer["lecturer_name"]
        st.rerun()


def require_login() -> None:
    """
    Call this at the top of EVERY page.
    If the lecturer is not logged in, show the login form and stop the page.
    """
    apply_style()
    if not is_logged_in():
        _show_login_form()
        st.stop()


def _logo_html() -> str:
    """The logo as a plain image (no fullscreen button, cannot be enlarged)."""
    if not LOGO_PATH.exists():
        return ""
    encoded = base64.b64encode(LOGO_PATH.read_bytes()).decode()
    return (
        '<div class="nfc-logo">'
        f'<img src="data:image/png;base64,{encoded}" alt="UTeM">'
        "</div>"
    )


def show_sidebar(pages: list) -> None:
    """Logo, app name, user, page menu. Logout sits alone at the bottom."""
    with st.sidebar:
        st.markdown(_logo_html(), unsafe_allow_html=True)
        st.markdown(
            f'<p class="nfc-side-name">{config.APP_NAME}</p>'
            f'<p class="nfc-side-user">Logged in as '
            f'{html.escape(st.session_state["lecturer_name"])}</p>',
            unsafe_allow_html=True,
        )
        st.divider()
        for page in pages:
            st.page_link(page)

        if st.button("Logout", use_container_width=True, key="logout_btn"):
            logout()
            st.rerun()