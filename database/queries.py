"""
All database reads and writes for StudySense.

How it works:
- Every function gets the logged-in client from connection.get_client().
- We never send user_id. The database fills it in from the login, and
  Row Level Security only shows you your own rows.
- Only table and column names listed in TABLE_COLUMNS are accepted.
- Problems raise DatabaseError (database trouble) or ValueError
  (bad input), never a silent failure.
- If nobody is logged in, connection.NotLoggedInError is raised.
  Pages should catch it and show the login screen.

Pages and services should call the functions in this file, and should
not talk to Supabase directly.
"""

from datetime import date, datetime, time, timezone
from decimal import Decimal
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from database.connection import get_client, get_current_user_id

DEFAULT_TIMEZONE = "Asia/Kolkata"

# Supabase returns at most 1000 rows per request, so we fetch in pages.
PAGE_SIZE = 1000
MAX_SESSION_SECONDS = 12 * 60 * 60


class DatabaseError(Exception):
    """A database problem, with a message that is safe to show the user."""

    def __init__(self, message, code=None):
        super().__init__(message)
        self.code = code


class SubjectInUseError(DatabaseError):
    """
    A subject cannot be deleted because other records still use it.
    .counts is {table_name: number_of_records} for the records found.
    It is a DatabaseError, so pages that already catch DatabaseError
    keep working and show its message.
    """

    def __init__(self, counts):
        self.counts = dict(counts)
        super().__init__(_in_use_message(self.counts), "23503")


# ---------------------------------------------------------------------
# What the app may write. This list matches migration 001 exactly.
# id, user_id and created_at are NOT here: the database sets them.
# ---------------------------------------------------------------------
TABLE_COLUMNS = {
    "user_settings": {
        "timezone", "weekly_goal_minutes", "day_start", "day_end",
    },
    "subjects": {
        "name", "code", "teacher", "color", "target_attendance",
        "weekly_goal_minutes", "is_archived",
    },
    "timetable_entries": {
        "subject_id", "day_of_week", "start_time", "end_time", "room",
        "entry_type", "source", "external_uid",
    },
    "study_sessions": {
        "subject_id", "started_at", "ended_at", "duration_seconds",
        "notes", "source",
    },
    "study_plans": {
        "subject_id", "title", "planned_date", "start_time", "end_time",
        "status",
    },
    "attendance_records": {
        "subject_id", "class_date", "status",
    },
    "assignments": {
        "subject_id", "title", "description", "due_date", "priority",
        "status", "marks",
    },
}

# Columns that may be used in filters and ordering (reading only).
READABLE_EXTRA = {"id", "created_at"}

# Fixed-choice fields. These mirror the CHECK rules in the database.
CHOICES = {
    ("timetable_entries", "entry_type"): {"class", "lab", "tutorial"},
    ("timetable_entries", "source"): {"manual", "ics", "ocr"},
    ("study_sessions", "source"): {"timer", "manual"},
    ("study_plans", "status"): {"planned", "done", "skipped"},
    ("attendance_records", "status"): {"present", "absent", "cancelled"},
    ("assignments", "priority"): {"low", "medium", "high"},
    ("assignments", "status"): {"pending", "in_progress", "submitted"},
}

# Friendly messages for common PostgreSQL error codes.
ERROR_MESSAGES = {
    "23505": "That record already exists (duplicates are not allowed).",
    "23503": "It links to a record that does not exist, or the record "
             "is still being used by other data.",
    "23514": "A value broke a database rule (for example, an end time "
             "must be after the start time).",
    "23502": "A required value is missing.",
    "22P02": "A value has the wrong format.",
    "42501": "Permission denied. Please log in again.",
    "PGRST301": "Your session has expired. Please log in again.",
}


# ---------------------------------------------------------------------
# Small private helpers
# ---------------------------------------------------------------------
def _check_table(table):
    """Only accept table names from our fixed list."""
    if table not in TABLE_COLUMNS:
        raise ValueError(f"Unknown table: {table}")


def _check_has_id(table):
    """user_settings has no 'id' column (its key is user_id)."""
    _check_table(table)
    if table == "user_settings":
        raise ValueError(
            "user_settings has no id column. Use get_user_settings(), "
            "create_default_settings() or update_user_settings()."
        )


def _check_column(table, column):
    """Only accept column names that exist in that table."""
    if column not in TABLE_COLUMNS[table] and column not in READABLE_EXTRA:
        raise ValueError(f"Unknown column '{column}' for table {table}")


def _check_uuid(value, name="id"):
    """Make sure a value is a valid UUID, and return it as text."""
    try:
        return str(UUID(str(value)))
    except (ValueError, TypeError, AttributeError):
        raise ValueError(f"{name} is not a valid id.") from None


def _clean_value(value):
    """Turn Python dates, times and decimals into values Supabase accepts."""
    if isinstance(value, datetime):
        if value.tzinfo is None:
            # A naive datetime would be read as UTC by the database.
            raise ValueError("Date-times must include a timezone.")
        # Send everything as UTC with a trailing Z. It is the same
        # moment in time, and "Z" is safe inside a web address.
        utc_value = value.astimezone(timezone.utc)
        return utc_value.isoformat().replace("+00:00", "Z")
    if isinstance(value, (date, time)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    return value


def _filter_value(value):
    """Prepare a value used in a filter (booleans become true/false)."""
    if isinstance(value, bool):
        return "true" if value else "false"
    return _clean_value(value)


def _table(table):
    """Return a query builder for a table, using the logged-in client."""
    _check_table(table)
    return get_client().table(table)


def _friendly_error(error):
    """Return (message, code) for an error raised by Supabase."""
    code = getattr(error, "code", None)
    text = str(getattr(error, "message", "") or error)
    if code in ERROR_MESSAGES:
        return ERROR_MESSAGES[code], code
    if "jwt" in text.lower():
        return ERROR_MESSAGES["PGRST301"], "PGRST301"
    return f"Database error: {text}", code


def _execute(request, action):
    """Run a prepared request. Return its rows, or raise DatabaseError."""
    try:
        response = request.execute()
    except Exception as error:
        message, code = _friendly_error(error)
        raise DatabaseError(f"Could not {action}. {message}", code) from error
    return response.data or []


def _prepare_values(table, values):
    """Check and clean the values a page wants to save."""
    _check_table(table)
    if not isinstance(values, dict) or not values:
        raise ValueError("No values were given to save.")

    allowed = TABLE_COLUMNS[table]
    unknown = [name for name in values if name not in allowed]
    if unknown:
        hint = ""
        if "user_id" in unknown:
            hint = " (user_id is set by the database and can never be sent)"
        raise ValueError(
            f"These fields are not allowed for {table}: "
            f"{', '.join(unknown)}{hint}"
        )

    clean = {}
    for column, value in values.items():
        if column == "subject_id":
            value = _check_uuid(value, "subject_id")
        choices = CHOICES.get((table, column))
        if choices is not None and value not in choices:
            raise ValueError(
                f"'{value}' is not a valid {column}. "
                f"Choose from: {', '.join(sorted(choices))}"
            )
        if table == "user_settings" and column == "timezone":
            try:
                ZoneInfo(value)
            except (ZoneInfoNotFoundError, ValueError, TypeError):
                raise ValueError(f"'{value}' is not a valid timezone.") from None
        clean[column] = _clean_value(value)
    return clean


def _check_subject_is_mine(subject_id):
    """
    Confirm the subject exists and belongs to the logged-in user.
    Row Level Security hides other users' subjects, so they look missing.
    """
    request = _table("subjects").select("id").eq("id", subject_id).limit(1)
    if not _execute(request, "check the subject"):
        raise DatabaseError(
            "That subject does not exist, or it is not yours."
        )


def _only_given(**kwargs):
    """Return only the keyword arguments whose value is not None."""
    return {name: value for name, value in kwargs.items() if value is not None}


def _label(table):
    """Readable name for messages, e.g. study_plans -> study plans."""
    return table.replace("_", " ")


def _check_duration(duration_seconds):
    """Duration must be a whole number of seconds, 0 or more."""
    if (
        not isinstance(duration_seconds, int)
        or isinstance(duration_seconds, bool)
        or duration_seconds < 0
    ):
        raise ValueError("duration_seconds must be a whole number, 0 or more.")


def _check_aware_datetime(value, name):
    """Session times must be datetimes with a valid timezone."""
    if (
        not isinstance(value, datetime)
        or value.tzinfo is None
        or value.utcoffset() is None
    ):
        raise ValueError(
            f"{name} must be a date-time that includes a valid timezone."
        )

# ---------------------------------------------------------------------
# Generic building blocks (used by the table-specific functions below)
# ---------------------------------------------------------------------
def _order_columns(table, order_by):
    """
    Return the list of columns to sort by. 'id' is always added last as
    a tie-breaker, so paging never repeats or skips rows.
    """
    if order_by is None:
        columns = []
    elif isinstance(order_by, str):
        columns = [order_by]
    else:
        columns = list(order_by)
    for column in columns:
        _check_column(table, column)
    if "id" not in columns:
        columns.append("id")
    return columns


def _build_select(table, filters, gte, lte, order_by, descending):
    """Build one SELECT request with safe filters."""
    query = _table(table).select("*")

    for column, value in (filters or {}).items():
        _check_column(table, column)
        if column in ("id", "subject_id"):
            value = _check_uuid(value, column)
        if value is None:
            query = query.is_(column, "null")  # "column is empty"
        else:
            query = query.eq(column, _filter_value(value))

    for column, value in (gte or {}).items():
        _check_column(table, column)
        query = query.gte(column, _filter_value(value))

    for column, value in (lte or {}).items():
        _check_column(table, column)
        query = query.lte(column, _filter_value(value))

    for column in _order_columns(table, order_by):
        # The id tie-breaker is always ascending.
        query = query.order(column, desc=descending and column != "id")
    return query


def fetch_all(table, filters=None, gte=None, lte=None,
              order_by=None, descending=False, limit=None):
    """
    Return a list of rows (dictionaries) from one table.

    filters: {"column": value} means column equals value.
             A value of None means "column is empty (NULL)".
    gte / lte: {"column": value} means column >= value / column <= value.
    order_by: one column name, or a list of names. Rows with equal
              values are then sorted by id, so paging is stable.
    Rows are fetched in pages of 1000 until all are collected.
    """
    _check_has_id(table)
    if limit is not None and limit < 1:
        raise ValueError("limit must be at least 1.")

    rows = []
    start = 0
    while True:
        page_size = PAGE_SIZE
        if limit is not None:
            remaining = limit - len(rows)
            if remaining <= 0:
                break
            page_size = min(PAGE_SIZE, remaining)

        query = _build_select(table, filters, gte, lte, order_by, descending)
        query = query.range(start, start + page_size - 1)
        page = _execute(query, f"load {_label(table)}")
        rows.extend(page)

        if len(page) < page_size:
            break
        start += page_size
    return rows


def fetch_by_id(table, row_id):
    """Return one row (a dictionary) by its id, or None if not found."""
    _check_has_id(table)
    row_id = _check_uuid(row_id)
    request = _table(table).select("*").eq("id", row_id).limit(1)
    rows = _execute(request, f"load {_label(table)}")
    return rows[0] if rows else None


def insert_row(table, values):
    """Save a new row and return it. user_id is filled in by the database."""
    clean = _prepare_values(table, values)
    if "subject_id" in clean:
        _check_subject_is_mine(clean["subject_id"])
    rows = _execute(_table(table).insert(clean), f"save {_label(table)}")
    if not rows:
        raise DatabaseError(f"The {_label(table)} row was not saved.")
    return rows[0]


def update_row(table, row_id, values, only_if_null=None):
    """
    Change some columns of one row and return the updated row.

    only_if_null: optional column name. The update only happens if that
    column is currently empty (used to stop a timer only once).
    """
    _check_has_id(table)
    clean = _prepare_values(table, values)
    row_id = _check_uuid(row_id)
    if "subject_id" in clean:
        _check_subject_is_mine(clean["subject_id"])

    request = _table(table).update(clean).eq("id", row_id)
    if only_if_null is not None:
        _check_column(table, only_if_null)
        request = request.is_(only_if_null, "null")

    rows = _execute(request, f"update {_label(table)}")
    if not rows:
        raise DatabaseError(
            f"Could not update {_label(table)}: the record was not found, "
            "was already changed, or is not yours."
        )
    return rows[0]


def delete_row(table, row_id):
    """Delete one row. Raises DatabaseError if nothing was deleted."""
    _check_has_id(table)
    row_id = _check_uuid(row_id)
    request = _table(table).delete().eq("id", row_id)
    rows = _execute(request, f"delete {_label(table)}")
    if not rows:
        raise DatabaseError(
            f"Could not delete {_label(table)}: the record was not found "
            "or is not yours."
        )
    return True


# ---------------------------------------------------------------------
# user_settings (one row per user; its key is user_id, not id)
# ---------------------------------------------------------------------
def get_user_settings():
    """Return the logged-in user's settings row, or None if none exists."""
    request = _table("user_settings").select("*").limit(1)
    rows = _execute(request, "load settings")
    return rows[0] if rows else None


def create_default_settings():
    """Create the settings row for a new user, using the default timezone."""
    return insert_row("user_settings", {"timezone": DEFAULT_TIMEZONE})


def get_or_create_user_settings():
    """Return the user's settings, creating them on first login."""
    settings = get_user_settings()
    if settings is not None:
        return settings
    try:
        return create_default_settings()
    except DatabaseError as error:
        if error.code == "23505":
            # Another tab created it a moment ago, so just load it.
            settings = get_user_settings()
            if settings is not None:
                return settings
        raise


def update_user_settings(values):
    """Change the logged-in user's settings and return the updated row."""
    clean = _prepare_values("user_settings", values)
    # The id comes from the login, never from the screen.
    request = (
        _table("user_settings")
        .update(clean)
        .eq("user_id", get_current_user_id())
    )
    rows = _execute(request, "update settings")
    if not rows:
        raise DatabaseError("Settings were not found. Please log in again.")
    return rows[0]


# ---------------------------------------------------------------------
# subjects
# ---------------------------------------------------------------------
def list_subjects(include_archived=False):
    """Return subjects ordered by name. Archived ones are hidden by default."""
    filters = None if include_archived else {"is_archived": False}
    return fetch_all("subjects", filters=filters, order_by="name")


def get_subject(subject_id):
    """Return one subject, or None."""
    return fetch_by_id("subjects", subject_id)


def add_subject(values):
    """Add a subject. Example: {"name": "Maths", "color": "#4F46E5"}."""
    return insert_row("subjects", values)


def update_subject(subject_id, values):
    """Change a subject's details."""
    return update_row("subjects", subject_id, values)


def archive_subject(subject_id):
    """Hide a subject without deleting its history."""
    return update_row("subjects", subject_id, {"is_archived": True})


def unarchive_subject(subject_id):
    """
    Bring an archived subject back.
    Active subjects must have different names, so this is refused if an
    active subject already uses the same name (case does not matter).
    """
    try:
        return update_row("subjects", subject_id, {"is_archived": False})
    except DatabaseError as error:
        if error.code == "23505":
            raise DatabaseError(
                "Could not restore this subject. An active subject with "
                "the same name already exists. Rename one of them first.",
                "23505",
            ) from error
        raise


# Everything that points at a subject: (table, singular, plural).
# All five use the composite foreign key (user_id, subject_id) with
# ON DELETE NO ACTION, so even ONE row in any of them blocks deleting
# the subject. Keep this list in step with the schema.
SUBJECT_DEPENDENTS = (
    ("timetable_entries", "timetable entry", "timetable entries"),
    ("study_sessions", "study session", "study sessions"),
    ("study_plans", "study plan", "study plans"),
    ("attendance_records", "attendance record", "attendance records"),
    ("assignments", "assignment", "assignments"),
)


def describe_dependents(counts):
    """
    Turn {table: number} into readable pieces, such as
    ['12 study sessions', '1 study plan']. Tables with 0 are left out.
    """
    parts = []
    for table, singular, plural in SUBJECT_DEPENDENTS:
        number = counts.get(table, 0)
        if number:
            parts.append(str(number) + " " + (singular if number == 1 else plural))
    return parts


def _in_use_message(counts):
    """The message shown when a subject cannot be deleted."""
    parts = describe_dependents(counts)
    if not parts:
        return (
            "This subject is still used by other records, so it cannot be "
            "deleted. Archive it instead to keep its history."
        )
    return (
        "Could not delete this subject. It is still used by: "
        + ", ".join(parts)
        + ". Archive it instead to keep its history."
    )


def count_subject_dependents(subject_id):
    """
    Count the records that use one subject, per table, for example
    {"timetable_entries": 0, "study_sessions": 12, ...} (all five tables
    are always present).

    Uses the logged-in client, so Row Level Security applies: you only
    ever count your own rows. A subject that is not yours looks missing
    and raises DatabaseError, so nothing about another user is shown.
    A count the database does not return raises DatabaseError, and is
    never treated as zero.
    """
    subject_id = _check_uuid(subject_id, "subject_id")
    _check_subject_is_mine(subject_id)

    counts = {}
    for table, _singular, _plural in SUBJECT_DEPENDENTS:
        request = (
            _table(table)
            .select("id", count="exact")
            .eq("subject_id", subject_id)
            .limit(1)
        )
        try:
            response = request.execute()
        except Exception as error:
            message, code = _friendly_error(error)
            raise DatabaseError(
                f"Could not count {_label(table)}. {message}", code
            ) from error
        number = getattr(response, "count", None)
        if not isinstance(number, int) or isinstance(number, bool):
            raise DatabaseError(
                f"Could not count {_label(table)}: "
                "the database did not return a number."
            )
        counts[table] = number
    return counts


def delete_subject(subject_id):
    """
    Delete a subject that nothing uses.

    If any timetable entries, study sessions, study plans, attendance
    records or assignments still use it, raises SubjectInUseError (which
    lists them) and deletes nothing. Dependent records are never deleted.
    The database foreign keys remain the final safety net.
    """
    subject_id = _check_uuid(subject_id, "subject_id")
    counts = count_subject_dependents(subject_id)
    if any(counts.values()):
        raise SubjectInUseError(counts)
    try:
        return delete_row("subjects", subject_id)
    except DatabaseError as error:
        if error.code != "23503":
            raise  # an unrelated problem: keep its own message
        # A record was added after the check above. Say exactly what.
        raise SubjectInUseError(count_subject_dependents(subject_id)) from error


# ---------------------------------------------------------------------
# timetable_entries (day_of_week: 0 = Monday ... 6 = Sunday)
# ---------------------------------------------------------------------
def list_timetable_entries(day_of_week=None, subject_id=None):
    """Return timetable entries, optionally for one day or one subject."""
    filters = _only_given(day_of_week=day_of_week, subject_id=subject_id)
    return fetch_all("timetable_entries", filters=filters,
                     order_by=["day_of_week", "start_time"])


def add_timetable_entry(values):
    """Add a class, lab or tutorial to the weekly timetable."""
    return insert_row("timetable_entries", values)


def update_timetable_entry(entry_id, values):
    """Change a timetable entry."""
    return update_row("timetable_entries", entry_id, values)


def delete_timetable_entry(entry_id):
    """Delete a timetable entry."""
    return delete_row("timetable_entries", entry_id)


# ---------------------------------------------------------------------
# study_sessions
# The timer: a running session has ended_at and duration_seconds empty.
# ---------------------------------------------------------------------
def get_running_session():
    """Return the currently running timer session, or None."""
    rows = fetch_all(
        "study_sessions",
        filters={"ended_at": None},
        order_by="started_at",
        descending=True,
        limit=1,
    )
    return rows[0] if rows else None


def start_session(subject_id, notes=None):
    """
    Start the timer. started_at is set by the database clock, so both of
    your devices agree and a refresh cannot lose it.
    """
    values = {"subject_id": subject_id, "source": "timer"}
    if notes:
        values["notes"] = notes
    try:
        return insert_row("study_sessions", values)
    except DatabaseError as error:
        if error.code == "23505":
            raise DatabaseError(
                "A timer is already running. Stop it first.", "23505"
            ) from error
        raise


def stop_session(session_id, ended_at, duration_seconds):
    """
    Stop a running timer. The service calculates ended_at (with timezone)
    and duration_seconds. Only works if the session is still running.
    """
    _check_aware_datetime(ended_at, "ended_at")
    _check_duration(duration_seconds)
    return update_row(
        "study_sessions",
        session_id,
        {"ended_at": ended_at, "duration_seconds": duration_seconds},
        only_if_null="ended_at",
    )


def add_manual_session(subject_id, started_at, ended_at,
                       duration_seconds, notes=None):
    """Save a finished session that was typed in by hand."""
    _check_aware_datetime(started_at, "started_at")
    _check_aware_datetime(ended_at, "ended_at")
    if ended_at < started_at:
        raise ValueError("ended_at cannot be earlier than started_at.")
    _check_duration(duration_seconds)
    values = {
        "subject_id": subject_id,
        "started_at": started_at,
        "ended_at": ended_at,
        "duration_seconds": duration_seconds,
        "source": "manual",
    }
    if notes:
        values["notes"] = notes
    return insert_row("study_sessions", values)


def list_sessions(subject_id=None, started_from=None, started_to=None,
                  limit=None):
    """Return sessions, newest first, optionally filtered."""
    return fetch_all(
        "study_sessions",
        filters=_only_given(subject_id=subject_id),
        gte=_only_given(started_at=started_from),
        lte=_only_given(started_at=started_to),
        order_by="started_at",
        descending=True,
        limit=limit,
    )


def update_session(session_id, values):
    """Generic session update retained for backward compatibility."""
    return update_row("study_sessions", session_id, values)


def edit_session(session_id, subject_id, started_at, ended_at, notes=None):
    """
    Safely edit a completed study session.

    Duration is calculated from the timestamps, never supplied separately.
    Running sessions cannot be edited.
    """
    session_id = _check_uuid(session_id, "session_id")
    subject_id = _check_uuid(subject_id, "subject_id")

    _check_aware_datetime(started_at, "started_at")
    _check_aware_datetime(ended_at, "ended_at")

    start_utc = started_at.astimezone(timezone.utc)
    end_utc = ended_at.astimezone(timezone.utc)
    now_utc = datetime.now(timezone.utc)

    if end_utc <= start_utc:
        raise ValueError("The end time must be after the start time.")

    if end_utc > now_utc or start_utc > now_utc:
        raise ValueError("Session times cannot be in the future.")

    duration_seconds = int((end_utc - start_utc).total_seconds())

    if duration_seconds > MAX_SESSION_SECONDS:
        raise ValueError("A study session cannot exceed 12 hours.")

    if notes is not None:
        if not isinstance(notes, str):
            raise ValueError("Notes must be text.")
        if len(notes) > 500:
            raise ValueError("Notes cannot exceed 500 characters.")

    # Check that the session exists, belongs to this user, and is finished.
    existing = fetch_by_id("study_sessions", session_id)

    if existing is None:
        raise DatabaseError(
            "Could not edit session: the record was not found or is not yours."
        )

    if (
        existing.get("ended_at") is None
        or existing.get("duration_seconds") is None
    ):
        raise DatabaseError(
            "A running timer cannot be edited. Stop it first."
        )

    # Confirm the replacement subject belongs to the logged-in user.
    _check_subject_is_mine(subject_id)

    values = {
        "subject_id": subject_id,
        "started_at": started_at,
        "ended_at": ended_at,
        "duration_seconds": duration_seconds,
        "notes": notes,
    }
    clean = _prepare_values("study_sessions", values)

    # The old values are included in the filters. If another operation
    # changes or stops the session meanwhile, this update will not proceed.
    request = (
      _table("study_sessions")
      .update(clean)
      .eq("id", session_id)
      .eq("ended_at", existing["ended_at"])
      .eq("duration_seconds", existing["duration_seconds"])
      .select("*")
    )

    rows = _execute(request, "edit study session")

    if not rows:
        raise DatabaseError(
            "Could not edit session: it was changed, deleted, or is not yours."
        )

    return rows[0]


def delete_session(session_id):
    """
    Delete a completed session only.

    A running timer cannot be deleted through this function.
    """
    session_id = _check_uuid(session_id, "session_id")
    existing = fetch_by_id("study_sessions", session_id)

    if existing is None:
        raise DatabaseError(
            "Could not delete session: the record was not found or is not yours."
        )

    if (
        existing.get("ended_at") is None
        or existing.get("duration_seconds") is None
    ):
        raise DatabaseError(
            "A running timer cannot be deleted from session history."
        )

    # Guard against the session changing between the read and deletion.
    request = (
        _table("study_sessions")
        .delete()
        .eq("id", session_id)
        .eq("ended_at", existing["ended_at"])
        .eq("duration_seconds", existing["duration_seconds"])
        .select("id")
    )

    rows = _execute(request, "delete study session")

    if not rows:
        raise DatabaseError(
            "Could not delete session: it was changed, deleted, or is not yours."
        )

    return True
    
    
def discard_running_session(session_id):
    """
    Discard a running timer without saving it as a completed session.
    Only deletes the specified session if it is still running.
    """
    session_id = _check_uuid(session_id, "session_id")

    request = (
       _table("study_sessions")
       .delete()
       .eq("id", session_id)
       .is_("ended_at", "null")
       .is_("duration_seconds", "null")
       .select("id")
    )

    rows = _execute(request, "discard running timer")

    if not rows:
        raise DatabaseError(
            "Could not discard timer: it was already stopped, "
            "deleted, or is not yours."
        )

    return True

# ---------------------------------------------------------------------
# study_plans
# ---------------------------------------------------------------------
def list_plans(subject_id=None, date_from=None, date_to=None, status=None):
    """Return study plans ordered by date, then start time."""
    return fetch_all(
        "study_plans",
        filters=_only_given(subject_id=subject_id, status=status),
        gte=_only_given(planned_date=date_from),
        lte=_only_given(planned_date=date_to),
        order_by=["planned_date", "start_time"],
    )


def add_plan(values):
    """Add a study plan."""
    return insert_row("study_plans", values)


def update_plan(plan_id, values):
    """Change a study plan (for example mark it done)."""
    return update_row("study_plans", plan_id, values)


def delete_plan(plan_id):
    """Delete a study plan."""
    return delete_row("study_plans", plan_id)


# ---------------------------------------------------------------------
# attendance_records (one record per subject per date)
# ---------------------------------------------------------------------
def list_attendance(subject_id=None, date_from=None, date_to=None):
    """Return attendance records ordered by date."""
    return fetch_all(
        "attendance_records",
        filters=_only_given(subject_id=subject_id),
        gte=_only_given(class_date=date_from),
        lte=_only_given(class_date=date_to),
        order_by="class_date",
    )


def _find_attendance(subject_id, class_date):
    """Return the existing attendance row for that subject and date."""
    rows = fetch_all(
        "attendance_records",
        filters={"subject_id": subject_id, "class_date": class_date},
        limit=1,
    )
    return rows[0] if rows else None


def set_attendance(subject_id, class_date, status):
    """
    Record attendance for one subject on one date.
    If a record already exists, its status is changed instead.
    """
    choices = CHOICES[("attendance_records", "status")]
    if status not in choices:
        raise ValueError(
            f"'{status}' is not a valid status. "
            f"Choose from: {', '.join(sorted(choices))}"
        )

    existing = _find_attendance(subject_id, class_date)
    if existing:
        return update_row("attendance_records", existing["id"],
                          {"status": status})
    try:
        return insert_row(
            "attendance_records",
            {"subject_id": subject_id, "class_date": class_date,
             "status": status},
        )
    except DatabaseError as error:
        if error.code == "23505":
            # Another tab saved this date a moment ago, so update it.
            existing = _find_attendance(subject_id, class_date)
            if existing:
                return update_row("attendance_records", existing["id"],
                                  {"status": status})
        raise


def delete_attendance(record_id):
    """Delete an attendance record."""
    return delete_row("attendance_records", record_id)


# ---------------------------------------------------------------------
# assignments
# ---------------------------------------------------------------------
def list_assignments(subject_id=None, status=None):
    """Return assignments ordered by due date."""
    return fetch_all(
        "assignments",
        filters=_only_given(subject_id=subject_id, status=status),
        order_by="due_date",
    )


def add_assignment(values):
    """Add an assignment."""
    return insert_row("assignments", values)


def update_assignment(assignment_id, values):
    """Change an assignment (status, marks and so on)."""
    return update_row("assignments", assignment_id, values)


def delete_assignment(assignment_id):
    """Delete an assignment."""
    return delete_row("assignments", assignment_id)


# END OF FILE: database/queries.py
