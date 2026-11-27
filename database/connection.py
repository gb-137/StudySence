"""
Supabase connection and login handling for StudySense.

Important safety rules used in this file:
1. Only SUPABASE_URL and SUPABASE_ANON_KEY are used. The powerful
   "service_role" key is never used, and is rejected if supplied.
2. The logged-in client is stored in st.session_state, which belongs to
   ONE browser tab. It is never stored in a global cache, because a
   global cache is shared by every visitor of the app.
3. Passwords are never stored anywhere. They are used once to log in.
"""

import base64
import json

import streamlit as st
from supabase import Client, create_client

# The name under which each browser tab keeps its own logged-in client.
SESSION_KEY = "supabase_client"

# The two possible results of sign_up().
SIGNUP_LOGGED_IN = "logged_in"
SIGNUP_CONFIRM_EMAIL = "confirm_email"


class ConfigError(Exception):
    """Raised when the Supabase secrets are missing or unsafe."""


class AuthError(Exception):
    """Raised when logging in fails."""


class NotLoggedInError(Exception):
    """Raised when something needs a logged-in user but there is none."""


# ---------------------------------------------------------------------
# Reading the secrets
# ---------------------------------------------------------------------
def _read_secret(name):
    """Return one secret as text, or None if it is missing."""
    try:
        value = st.secrets[name]
    except Exception:
        # Streamlit raises different errors when the secrets file or the
        # name is missing. Either way the answer is "not available".
        return None
    value = str(value).strip()
    return value or None


def _looks_like_service_key(key):
    """Return True if the key appears to be a service_role/secret key."""
    if key.startswith("sb_secret_"):
        return True
    parts = key.split(".")
    if len(parts) != 3:
        return False
    try:
        payload = parts[1]
        payload += "=" * (-len(payload) % 4)  # fix base64 padding
        data = json.loads(base64.urlsafe_b64decode(payload))
        return data.get("role") == "service_role"
    except Exception:
        return False  # not a readable key, so we cannot say it is one


def get_credentials():
    """Return (url, anon_key) from Streamlit secrets, or raise ConfigError."""
    url = _read_secret("SUPABASE_URL")
    key = _read_secret("SUPABASE_ANON_KEY")

    missing = []
    if url is None:
        missing.append("SUPABASE_URL")
    if key is None:
        missing.append("SUPABASE_ANON_KEY")
    if missing:
        raise ConfigError(
            "Missing secret(s): " + ", ".join(missing) + ". "
            "On Streamlit Community Cloud, open your app's Settings, "
            "then Secrets, and add them. Use the names shown in "
            ".streamlit/secrets.toml.example."
        )

    if not url.startswith("https://"):
        raise ConfigError("SUPABASE_URL must start with https://")

    if _looks_like_service_key(key):
        raise ConfigError(
            "SUPABASE_ANON_KEY contains a service_role key. "
            "That key bypasses all security. Use the anon/publishable "
            "key instead, and rotate the key you pasted."
        )
    return url, key


def _create_new_client():
    """Create a fresh, not-yet-logged-in Supabase client."""
    url, key = get_credentials()
    try:
        return create_client(url, key)
    except Exception as error:
        raise ConfigError(
            "Could not create the Supabase client. "
            "Check that the URL and key are copied correctly."
        ) from error


# ---------------------------------------------------------------------
# Login / logout
# ---------------------------------------------------------------------
def sign_in(email, password):
    """
    Log in with email and password. Returns the user's email.

    On success, the logged-in client is saved in st.session_state.
    The password is NOT saved anywhere.
    """
    email = (email or "").strip()
    if not email or not password:
        raise AuthError("Please enter both your email and password.")

    client = _create_new_client()
    try:
        response = client.auth.sign_in_with_password(
            {"email": email, "password": password}
        )
    except Exception:
        # The real error is hidden on purpose, so the screen never
        # reveals whether the email exists.
        raise AuthError(
            "Login failed. Check your email, password and internet "
            "connection."
        ) from None

    if response is None or response.session is None or response.user is None:
        raise AuthError("Login failed. Please try again.")

    st.session_state[SESSION_KEY] = client
    return response.user.email


def sign_up(email, password):
    """
    Create a new account with email and password.

    Returns SIGNUP_LOGGED_IN if Supabase logged the new user in at once
    (email confirmation is switched off in Supabase), or
    SIGNUP_CONFIRM_EMAIL if the user must confirm by email first.

    The password is NOT saved anywhere.
    """
    email = (email or "").strip()
    if not email or not password:
        raise AuthError("Please enter both your email and password.")

    client = _create_new_client()
    try:
        response = client.auth.sign_up(
            {"email": email, "password": password}
        )
    except Exception:
        # The real error is hidden on purpose. The usual causes are an
        # email that is already registered, a password that is too
        # short, or too many sign-up attempts in a short time.
        raise AuthError(
            "Could not create the account. If you already have one, "
            "use the Login tab. Otherwise check your email address and "
            "use a longer password, or try again in a few minutes."
        ) from None

    if response is None or response.user is None:
        raise AuthError("Could not create the account. Please try again.")

    if response.session is not None:
        # Confirmation is off: the new user is already logged in.
        st.session_state[SESSION_KEY] = client
        return SIGNUP_LOGGED_IN

    # Confirmation is on: no login yet, so we save nothing.
    return SIGNUP_CONFIRM_EMAIL


def sign_out():
    """Log out and wipe everything this browser tab was remembering."""
    client = st.session_state.pop(SESSION_KEY, None)
    if client is not None:
        try:
            client.auth.sign_out()
        except Exception:
            # Best effort only: the local login is already dropped below,
            # so this tab is logged out even if the server is unreachable.
            pass
    # Clear all other saved data too, so nothing from this user lingers.
    st.session_state.clear()


# ---------------------------------------------------------------------
# Getting the logged-in client
# ---------------------------------------------------------------------
def get_client():
    """
    Return this tab's logged-in Supabase client.

    Every database call goes through here, so every request carries the
    user's login token and Row Level Security applies.
    Raises NotLoggedInError if there is no valid login.
    """
    client = st.session_state.get(SESSION_KEY)
    if client is None:
        raise NotLoggedInError("Please log in first.")

    try:
        # get_session() also refreshes the token if it is about to expire.
        session = client.auth.get_session()
    except Exception:
        session = None

    if session is None or not session.access_token:
        st.session_state.pop(SESSION_KEY, None)
        raise NotLoggedInError(
            "Your session has expired. Please log in again."
        )
    return client


def is_logged_in():
    """Return True if this tab has a valid login."""
    try:
        get_client()
        return True
    except NotLoggedInError:
        return False


def _current_user():
    """Return the logged-in Supabase user object."""
    session = get_client().auth.get_session()
    if session is None or session.user is None:
        raise NotLoggedInError("Please log in first.")
    return session.user


def get_current_user_id():
    """Return the logged-in user's id (taken from the login, not the UI)."""
    return str(_current_user().id)


def get_current_user_email():
    """Return the logged-in user's email, for showing on screen."""
    return _current_user().email
