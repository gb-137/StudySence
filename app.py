"""
app.py  (Batch 2C)

Main entry point of StudySense.

- Logged out: shows a Log in tab and a Create account tab.
- Logged in: shows the dashboard.

All login logic lives in utils/auth.py and all styling and navigation lives
in utils/ui.py. This file only decides which screen to show.

Run locally with:  streamlit run app.py
"""

import streamlit as st

from utils import auth, ui

# Key used to carry a one-time success message across st.rerun().
FLASH_KEY = "app_flash"


# ---------------------------------------------------------------------------
# Logged-out screen
# ---------------------------------------------------------------------------

def show_login_screen(session_expired):
    """Login and registration forms for visitors who are not logged in."""
    ui.page_header(
        "🎓 StudySense",
        "Your study planner and analytics, on any device.",
    )

    # Tell the user if they were logged out because the session ended.
    notice = auth.get_notice()
    if session_expired:
        st.warning("Your session has expired. Please log in again.")
    elif notice:
        st.warning(notice)

    login_tab, register_tab = st.tabs(["Log in", "Create account"])

    with login_tab:
        with st.form("login_form"):
            login_email = st.text_input(
                "Email", placeholder="you@example.com", key="login_email"
            )
            login_password = st.text_input(
                "Password", type="password", key="login_password"
            )
            login_clicked = st.form_submit_button("Log in", type="primary")

        if login_clicked:
            ok, message = auth.login(login_email, login_password)
            if ok:
                st.session_state[FLASH_KEY] = message
                st.rerun()
            else:
                st.error(message)

    with register_tab:
        with st.form("register_form"):
            reg_email = st.text_input(
                "Email", placeholder="you@example.com", key="reg_email"
            )
            reg_password = st.text_input(
                "Password (at least "
                + str(auth.MIN_PASSWORD_LENGTH)
                + " characters)",
                type="password",
                key="reg_password",
            )
            reg_confirm = st.text_input(
                "Confirm password", type="password", key="reg_confirm"
            )
            reg_clicked = st.form_submit_button("Create account", type="primary")

        if reg_clicked:
            ok, message = auth.register(reg_email, reg_password, reg_confirm)
            if not ok:
                st.error(message)
            elif auth.is_logged_in():
                # Email confirmation is off: the user is already logged in.
                st.session_state[FLASH_KEY] = message
                st.rerun()
            else:
                # Email confirmation is on: ask the user to confirm, then log in.
                st.success(message)


# ---------------------------------------------------------------------------
# Logged-in screen
# ---------------------------------------------------------------------------

def show_dashboard():
    """Welcome heading and placeholder cards for features not built yet."""
    # Re-verifies the session now and then. If it has expired, this shows a
    # message with a login link and stops the page here.
    auth.require_login()

    ui.page_header("Welcome back 👋", "Signed in as " + auth.get_user_email())

    flash = st.session_state.pop(FLASH_KEY, None)
    if flash:
        st.success(flash)

    st.info(
        "The cards below are placeholders. Real figures will appear "
        "as each feature is added to StudySense."
    )

    ui.section_title("Today at a glance")
    ui.metric_row(
        [
            ("Study time today", "Coming soon", "Placeholder: needs Study Timer"),
            ("Classes today", "Coming soon", "Placeholder: needs Timetable"),
        ]
    )
    ui.metric_row(
        [
            ("Attendance", "Coming soon", "Placeholder: needs Attendance"),
            ("Assignments due", "Coming soon", "Placeholder: needs Assignments"),
        ]
    )

    ui.section_title("Getting started")
    ui.empty_state(
        "Your subjects, timetable, study sessions and assignments "
        "will appear here once those pages are added. "
        "Use the menu at the top left to move between pages."
    )


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    # Public page: it must be usable without login, so protected=False.
    ui.page_setup("StudySense", icon="🎓", protected=False)

    # If this tab logged in earlier but Supabase no longer has a session,
    # clean up and remember to show an "expired" message.
    session_expired = False
    if st.session_state.get(auth.FLAG_KEY) and not auth.is_logged_in():
        auth.logout()
        session_expired = True

    if auth.is_logged_in():
        show_dashboard()
    else:
        show_login_screen(session_expired)


main()
