"""
utils/auth.py  (Batch 2B, corrected)

Login helpers for StudySense.

This file sits between the Streamlit pages and database/connection.py.
It uses ONLY functions that already exist in connection.py:

    sign_in(), sign_up(), sign_out(), is_logged_in(), _current_user(),
    get_current_user_id(), get_current_user_email(),
    SIGNUP_LOGGED_IN, SIGNUP_CONFIRM_EMAIL

connection.py is the single source of truth for "who is logged in".
This file stores only three small flags of its own in st.session_state
and never clears anything else.

How page protection works
-------------------------
Every protected page starts with require_login() (ui.page_setup() calls it).
If connection.py says nobody is logged in (for example the user typed the
page URL directly, opened a new tab, or the session expired), the page shows
a message with a link to the login page and stops.

No Supabase keys are used or stored in this file.
"""

import time

import streamlit as st

from database import connection as conn

# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------

NOTICE_KEY = "auth_notice"          # one-time message for the login page
FLAG_KEY = "auth_was_logged_in"     # set at login, lets us detect expiry
CHECKED_KEY = "auth_last_checked"   # when the session was last verified

RECHECK_SECONDS = 300               # verify the session every 5 minutes
MIN_PASSWORD_LENGTH = 6
LOGIN_PAGE = "app.py"


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def _safe_current_user():
    """Ask connection.py for the current user. Returns None on any problem."""
    try:
        return conn._current_user()
    except Exception:
        return None


def _friendly_error(exc):
    """Turn a technical error into a short message for the student."""
    text = str(exc).lower()
    if "invalid login" in text or "invalid credentials" in text:
        return "Incorrect email or password."
    if "already registered" in text or "already exists" in text:
        return "This email is already registered. Please log in instead."
    if "rate limit" in text or "too many" in text:
        return "Too many attempts. Please wait a minute and try again."
    if "network" in text or "connect" in text or "timeout" in text:
        return "Could not reach the server. Check your internet and try again."
    return "Something went wrong. Please try again. (" + str(exc) + ")"


def _check_email(email):
    """Return an error message, or None if the email looks fine."""
    if not email:
        return "Please enter your email."
    if "@" not in email or "." not in email.split("@")[-1]:
        return "Please enter a valid email address."
    return None


def _mark_logged_in():
    """Remember that this tab logged in, so expiry can be detected later."""
    st.session_state[FLAG_KEY] = True
    st.session_state[CHECKED_KEY] = time.time()
    st.session_state.pop(NOTICE_KEY, None)


def _forget_our_flags():
    """Remove only the keys that this file created."""
    for key in (FLAG_KEY, CHECKED_KEY, NOTICE_KEY):
        st.session_state.pop(key, None)


# ---------------------------------------------------------------------------
# Reading the logged-in state
# ---------------------------------------------------------------------------

def is_logged_in():
    """True if connection.py says a user is logged in."""
    try:
        return bool(conn.is_logged_in())
    except Exception:
        return False


def get_user_id():
    """The logged-in user's id (used for database queries), or None."""
    try:
        return conn.get_current_user_id()
    except Exception:
        return None


def get_user_email():
    """The logged-in user's email, or an empty string."""
    try:
        return conn.get_current_user_email() or ""
    except Exception:
        return ""


def get_notice():
    """
    Return the one-time message left by an expired session (or None),
    and remove it. The login page can show this above the login form.
    """
    return st.session_state.pop(NOTICE_KEY, None)


# ---------------------------------------------------------------------------
# Login, register, logout
# ---------------------------------------------------------------------------

def login(email, password):
    """
    Try to log in. Returns (ok, message).

    Success is only reported when connection.py confirms that a user is
    logged in AND a real user object can be read back.
    """
    email = (email or "").strip().lower()
    problem = _check_email(email)
    if problem:
        return False, problem
    if not password:
        return False, "Please enter your password."

    try:
        result = conn.sign_in(email, password)
    except Exception as exc:
        return False, _friendly_error(exc)

    # If sign_in() reports failure in its return value, respect that.
    if result is False:
        return False, "Incorrect email or password."
    if isinstance(result, tuple) and result and result[0] is False:
        detail = str(result[1]) if len(result) > 1 else "Login failed."
        return False, detail

    # Do not trust the return value alone: confirm with connection.py.
    if not is_logged_in() or _safe_current_user() is None:
        return False, "Login failed. Please check your email and password."

    _mark_logged_in()
    return True, "Logged in."


def register(email, password, confirm_password):
    """
    Create an account. Returns (ok, message).

    - SIGNUP_LOGGED_IN: the user is logged in straight away.
    - SIGNUP_CONFIRM_EMAIL: the user must confirm by email, then log in.

    After a successful call, pages should check is_logged_in() to see
    whether to go to the dashboard or ask the user to log in.
    """
    email = (email or "").strip().lower()
    problem = _check_email(email)
    if problem:
        return False, problem
    if not password or len(password) < MIN_PASSWORD_LENGTH:
        return False, (
            "Password must be at least "
            + str(MIN_PASSWORD_LENGTH)
            + " characters."
        )
    if password != confirm_password:
        return False, "The two passwords do not match."

    try:
        status = conn.sign_up(email, password)
    except Exception as exc:
        return False, _friendly_error(exc)

    if status == conn.SIGNUP_CONFIRM_EMAIL:
        return True, (
            "Account created. Please open the confirmation email, "
            "then log in."
        )

    if status == conn.SIGNUP_LOGGED_IN:
        if is_logged_in() and _safe_current_user() is not None:
            _mark_logged_in()
            return True, "Account created. You are logged in."
        return True, "Account created. Please log in."

    return False, "Registration gave an unexpected result. Please try logging in."


def logout():
    """
    Sign out through connection.py and remove only this file's flags.
    Other Streamlit session data is left alone.
    """
    try:
        conn.sign_out()
    except Exception:
        pass  # even if Supabase fails, the local logout below still happens
    _forget_our_flags()


# ---------------------------------------------------------------------------
# Protecting pages
# ---------------------------------------------------------------------------

def _stop_with_login_message(message):
    """Show a message and a link to the login page, then stop the page."""
    st.warning(message)
    st.page_link(LOGIN_PAGE, label="Go to login", icon="🔑")
    st.stop()


def _expire_session():
    """End a session that is no longer valid and stop the page."""
    try:
        conn.sign_out()  # clears connection.py's own stored session
    except Exception:
        pass
    _forget_our_flags()
    message = "Your session has expired. Please log in again."
    st.session_state[NOTICE_KEY] = message
    _stop_with_login_message(message)


def require_login():
    """
    Put this near the top of every protected page
    (ui.page_setup() does it for you).

    - Not logged in (including direct URL access): show a message, stop.
    - Was logged in but the session is gone or invalid: show an expiry
      message, stop.
    - Otherwise: return the user's id and let the page continue.
    """
    if not is_logged_in():
        if st.session_state.get(FLAG_KEY):
            _expire_session()
        _stop_with_login_message("Please log in to use this page.")

    # Verify with Supabase now and then, not on every click.
    last = st.session_state.get(CHECKED_KEY, 0)
    if time.time() - last > RECHECK_SECONDS:
        if _safe_current_user() is None:
            _expire_session()
        st.session_state[CHECKED_KEY] = time.time()
        st.session_state[FLAG_KEY] = True

    return get_user_id()
