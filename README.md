
# StudySense

StudySense is a study planner and analytics app for students. It is built with Python and Streamlit, with Supabase (PostgreSQL and Row Level Security) for authentication and data storage.

The app is designed to work on both mobile devices and computers.

## Features

| Page | Purpose |
|---|---|
| Dashboard | View study time, classes, attendance, assignments and running timers |
| Subjects | Add, edit, archive, restore and delete subjects |
| Timetable | Manage weekly classes, labs and tutorials |
| Study Timer | Start and stop study timers or add past sessions manually |
| Study Plans | Plan study sessions and mark them as completed or skipped |
| Attendance | Record attendance by subject and date, with attendance percentages |
| Assignments | Track assignments by due date, priority and status |
| Analytics | View study time, plans, attendance and assignment statistics over 7, 30 or 90 days |

Archived subjects retain their historical study-time and attendance data. Assignments belonging to archived subjects are excluded from the Dashboard and Analytics.

## Technology Stack

- Python
- Streamlit
- Supabase / PostgreSQL
- Pandas
- Plotly
- icalendar (reserved for planned calendar import functionality)

## Project Setup

### 1. Create the Supabase database

Create a Supabase project.

Open its SQL Editor and execute the migration files in this exact order:

1. `database/migrations/001_core_tables.sql`
2. `database/migrations/002_rls_policies.sql`

Each migration should be executed only once.

Record completed migrations in `database/migrations/README.md`.

**Important:** `database/schema.sql` is a reference snapshot only. DO NOT EXECUTE IT.

It represents the combined database structure after migrations 001 and 002. It is provided for reviewing the database structure in one place.

Database setup must always use the numbered migration files in `database/migrations/`.

Never modify a migration that has already been executed. Create a new numbered migration for future database changes.

### 2. Configure secrets

The application requires two Supabase secrets:

```toml
SUPABASE_URL = "https://your-project-id.supabase.co"
SUPABASE_ANON_KEY = "your-anon-public-key"
```

For Streamlit Community Cloud:

- Open the app's Settings.
- Go to Secrets.
- Add the two values above.

For local development:

- Copy `.streamlit/secrets.toml.example` to `.streamlit/secrets.toml`.
- Enter your Supabase URL and anon/publishable key.

The secrets file is excluded from Git using `.gitignore`.

The application must use the anon/publishable key. Never use or expose the Supabase service-role key.

### 3. Run the application locally

Install the dependencies:

```bash
pip install -r requirements.txt
```

Start the application:

```bash
streamlit run app.py
```

### 4. Deploy using Streamlit Community Cloud

- Connect your GitHub repository.
- Select `app.py` as the main application file.
- Configure the Supabase secrets.
- Deploy the application.

New commits to the connected repository trigger redeployment.

## Project Structure

```text
StudySense/
├── app.py
├── pages/
│   ├── 1_Subjects.py
│   ├── 2_Timetable.py
│   ├── 3_Study_Timer.py
│   ├── 4_Study_Plans.py
│   ├── 5_Attendance.py
│   ├── 6_Assignments.py
│   └── 7_Analytics.py
├── database/
│   ├── connection.py
│   ├── queries.py
│   ├── schema.sql
│   └── migrations/
│       ├── 001_core_tables.sql
│       ├── 002_rls_policies.sql
│       └── README.md
├── utils/
│   ├── auth.py
│   ├── analytics.py
│   ├── helpers.py
│   └── ui.py
├── test_batch3a.py
├── test_batch3b.py
├── test_batch3c.py
├── pytest.ini
├── requirements.txt
└── requirements-dev.txt
```

Pages use `database/queries.py` for database operations instead of accessing Supabase directly.

## Running Tests

The project includes automated mock tests for database queries, application pages and analytics.

The tests use simulated Supabase and Streamlit environments. They do not connect to the actual Supabase database or test the deployed application.

Run all tests using Python's unittest:

```bash
python3 -m unittest test_batch3a test_batch3b test_batch3c
```

If pytest is installed:

```bash
python3 -m pytest
```

Individual test files can also be executed separately.

The test files use their own repository location by default. To test another copy of the project, set the `TREE` environment variable to that repository's path.

## Security

- Keep the GitHub repository private.
- Never commit `.env` or `.streamlit/secrets.toml`.
- Never expose the Supabase service-role key.
- Use the anon/publishable key for application access.
- Row Level Security (RLS) protects user data.
- The application does not manually supply user IDs for database operations; user access is enforced through authentication and database policies.

## Known Limitations

- The default timezone is Asia/Kolkata.
- The default weekly study goal is 600 minutes.
- There is currently no settings page to customise these values.
- Study sessions cannot currently be edited or deleted through the app.
- Refreshing the browser may require the user to log in again.
- Calendar (ICS) timetable import is planned but not implemented.
- Timetable overlap detection is not currently available.
- The automated tests use mocks rather than a live database.

## Future Improvements

Planned improvements include calendar timetable import, additional timer controls, custom settings, improved authentication persistence and interface enhancements.
