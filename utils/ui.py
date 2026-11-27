"""
utils/ui.py  (Batch 2B, corrected)

Reusable Streamlit pieces so every StudySense page looks the same:
styling, page header, sidebar navigation and small display components.

Typical page (used from Batch 2C onwards):

    from utils import ui

    user_id = ui.page_setup("Subjects", icon="📚")   # login check included
    ui.page_header("Subjects", "Manage your subjects")
    ...

This file only draws things. It has no database code.
"""

import html
from pathlib import Path

import streamlit as st

from utils import auth

APP_NAME = "StudySense"
ROOT = Path(__file__).resolve().parent.parent  # the StudySense/ folder

# (label, file path, icon). A link is shown only if its file exists, so this
# list can name pages that are built in later batches without errors.
NAV_ITEMS = [
    ("Dashboard", "app.py", "🏠"),
    ("Subjects", "pages/1_Subjects.py", "📚"),
    ("Timetable", "pages/2_Timetable.py", "🗓️"),
    ("Study Timer", "pages/3_Study_Timer.py", "⏱️"),
    ("Study Plans", "pages/4_Study_Plans.py", "🎯"),
    ("Attendance", "pages/5_Attendance.py", "✅"),
    ("Assignments", "pages/6_Assignments.py", "📝"),
    ("Analytics", "pages/7_Analytics.py", "📊"),
]

# Colours use transparency so they work in light and dark themes.
_CSS = """
/* hide Streamlit's automatic page list; we draw our own navigation */
[data-testid="stSidebarNav"] { display: none; }

/* comfortable spacing */
.block-container { padding-top: 1.5rem; padding-bottom: 4rem; max-width: 960px; }

/* bigger tap targets for fingers */
.stButton > button, .stFormSubmitButton > button {
    min-height: 44px;
    border-radius: 10px;
}

/* sidebar buttons fill the sidebar width */
section[data-testid="stSidebar"] .stButton > button { width: 100%; }

.ss-title { font-size: 1.9rem; font-weight: 700; margin: 0; line-height: 1.2; }
.ss-subtitle { opacity: 0.7; margin: 0.25rem 0 1rem 0; }
.ss-section { font-size: 1.2rem; font-weight: 600; margin: 1.2rem 0 0.5rem 0; }

.ss-card {
    border: 1px solid rgba(128, 128, 128, 0.3);
    border-radius: 12px;
    padding: 0.8rem 1rem;
    background: rgba(128, 128, 128, 0.08);
    margin-bottom: 0.6rem;
}
.ss-card-label { font-size: 0.85rem; opacity: 0.7; }
.ss-card-value { font-size: 1.6rem; font-weight: 700; line-height: 1.3; }
.ss-card-caption { font-size: 0.8rem; opacity: 0.6; }

.ss-empty {
    text-align: center;
    padding: 1.5rem 1rem;
    opacity: 0.75;
    border: 1px dashed rgba(128, 128, 128, 0.4);
    border-radius: 12px;
}

/* smaller side margins and text on phones */
@media (max-width: 640px) {
    .block-container { padding-left: 0.8rem; padding-right: 0.8rem; }
    .ss-title { font-size: 1.5rem; }
    .ss-card-value { font-size: 1.3rem; }
}
"""


# ---------------------------------------------------------------------------
# Page setup
# ---------------------------------------------------------------------------

def apply_styles():
    """Add the shared CSS to the page."""
    st.markdown("<style>" + _CSS + "</style>", unsafe_allow_html=True)


def page_setup(title, icon="📘", protected=True, show_nav=True):
    """
    Call this first on every page.

    - Sets the browser tab title and icon.
    - Applies the shared styling.
    - If protected=True, requires login (stops the page if not logged in).
    - Draws the sidebar navigation when a user is logged in.

    Returns the logged-in user's id, or None if nobody is logged in
    (possible only on a public page such as the login page).
    """
    try:
        st.set_page_config(
            page_title=title + " - " + APP_NAME,
            page_icon=icon,
            layout="centered",
            initial_sidebar_state="auto",
        )
    except Exception:
        pass  # Streamlit allows this only once per run; ignore a repeat

    apply_styles()

    if protected:
        user_id = auth.require_login()
    else:
        user_id = auth.get_user_id() if auth.is_logged_in() else None

    if show_nav and user_id:
       render_navigation()
    return user_id


def render_navigation():
    """Sidebar: app name, page links, who is logged in, and a logout button."""
    with st.sidebar:
        st.markdown("### 🎓 " + APP_NAME)
        for label, path, icon in NAV_ITEMS:
            if (ROOT / path).exists():
                st.page_link(path, label=label, icon=icon)
        st.divider()
        email = auth.get_user_email()
        if email:
            st.caption("Signed in as " + email)
        if st.button("Log out", key="ss_logout"):
            auth.logout()
            st.rerun()


# ---------------------------------------------------------------------------
# Display components
# ---------------------------------------------------------------------------

def page_header(title, subtitle=""):
    """Big page title with an optional grey line under it."""
    st.markdown(
        '<p class="ss-title">' + html.escape(title) + "</p>",
        unsafe_allow_html=True,
    )
    if subtitle:
        st.markdown(
            '<p class="ss-subtitle">' + html.escape(subtitle) + "</p>",
            unsafe_allow_html=True,
        )


def section_title(text):
    """Smaller heading for a part of a page."""
    st.markdown(
        '<p class="ss-section">' + html.escape(text) + "</p>",
        unsafe_allow_html=True,
    )


def metric_card(label, value, caption=""):
    """One boxed number, e.g. metric_card("Study today", "1h 20m")."""
    parts = [
        '<div class="ss-card">',
        '<div class="ss-card-label">' + html.escape(str(label)) + "</div>",
        '<div class="ss-card-value">' + html.escape(str(value)) + "</div>",
    ]
    if caption:
        parts.append(
            '<div class="ss-card-caption">' + html.escape(str(caption)) + "</div>"
        )
    parts.append("</div>")
    st.markdown("".join(parts), unsafe_allow_html=True)


def metric_row(items):
    """
    Several metric cards side by side (they stack on narrow phones).
    items is a list of (label, value) or (label, value, caption).
    """
    if not items:
        return
    columns = st.columns(len(items))
    for column, item in zip(columns, items):
        with column:
            metric_card(*item)


def empty_state(message, icon="📭"):
    """Friendly box shown when a list has nothing in it yet."""
    st.markdown(
        '<div class="ss-empty"><div style="font-size:2rem">'
        + html.escape(icon)
        + "</div>"
        + html.escape(message)
        + "</div>",
        unsafe_allow_html=True,
    )
