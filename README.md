# StudySense

StudySense is a web-based study management system designed to help
students organise their academic work in one place. It brings together
study-time tracking, timetable management, attendance monitoring,
assignment tracking, study planning and academic analytics.

The project was developed as a first-year engineering Python course
project. It uses Python and Streamlit for the application, with Supabase
for authentication and database storage.

## Try StudySense

**Live application:** [Open
StudySense](https://studysense.streamlit.app/)

StudySense can be accessed through a modern web browser on Android, iOS,
iPadOS, Windows, macOS and Linux. It is a web application; users do not
need to install it from an app store.

There are two ways to explore the application:

-   **Create your own account:** Public registration is enabled, so
    visitors can register using their own email address.
-   **Use the demonstration account:** A dedicated demo account with
    fictional sample data is available for evaluation. Contact the
    project team to obtain its login credentials.

The demonstration account is intended only for evaluation. Do not enter
personal or sensitive information into it.

## Features

StudySense currently includes the following sections:

1.  **Dashboard** -- Provides an overview of study activity and relevant
    academic information.
2.  **Subjects** -- Allows users to manage the subjects they are
    studying.
3.  **Timetable** -- Supports weekly timetable organisation.
4.  **Study Timer** -- Helps users track study sessions and review
    recorded study time.
5.  **Study Plans** -- Allows users to create and manage study plans.
6.  **Attendance** -- Records individual class periods, including
    regular and extra classes, and provides attendance history and
    summaries.
7.  **Assignments** -- Helps users record assignments, due dates,
    priorities and progress.
8.  **Analytics** -- Presents summaries and visualisations of study
    activity, attendance, study plans and assignments.

Features and data are associated with the signed-in user's account.

## Technology Stack

-   **Language:** Python
-   **User interface:** Streamlit
-   **Database:** Supabase (PostgreSQL)
-   **Authentication:** Supabase Auth
-   **Data access and security:** Supabase Row Level Security (RLS)
-   **Data analysis and visualisation:** Pandas and Plotly
-   **Calendar support:** icalendar

## Project Structure

``` text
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
│       ├── 001_*.sql
│       ├── 002_*.sql
│       ├── 003_attendance_class_periods.sql
│       ├── 004_attendance_remove_one_per_day.sql
│       └── README.md
├── utils/
│   ├── auth.py
│   ├── analytics.py
│   ├── helpers.py
│   └── ui.py
├── tests/
├── requirements.txt
└── README.md
```

The exact test-file names and migration filenames may vary as the
project evolves. The migration README contains the database migration
history and instructions.

## Running the Project Locally

### Requirements

-   Python 3.10 or later
-   A Supabase project
-   The project source code

### 1. Clone the repository

``` bash
git clone https://github.com/gb-137/StudySence.git
cd StudySence
```

### 2. Create and activate a virtual environment

``` bash
python -m venv .venv
```

On Windows:

``` bash
.venv\Scripts\activate
```

On macOS or Linux:

``` bash
source .venv/bin/activate
```

### 3. Install dependencies

``` bash
pip install -r requirements.txt
```

### 4. Configure Streamlit secrets

Create a file named `.streamlit/secrets.toml` and add the Supabase
project URL and anon/public key:

``` toml
SUPABASE_URL = "your_supabase_project_url"
SUPABASE_ANON_KEY = "your_supabase_anon_key"
```

Use your own Supabase project credentials. Never commit `secrets.toml`,
passwords, service-role keys or other private credentials to GitHub.

### 5. Start the application

``` bash
streamlit run app.py
```

Streamlit will provide a local URL in the terminal. Open that address in
a browser.

## Database and Migrations

The database uses Supabase (PostgreSQL). The project has four
migrations, numbered 001 to 004. All four migrations have been applied
to the deployed project database.

**Important:** - Do not run the completed migrations again against the
same database. - `database/schema.sql` is a reference schema snapshot.
It is not a migration and must not be executed as a setup script. - Read
[`database/migrations/README.md`](database/migrations/README.md) before
making any database changes.

## Security Notes

-   The application uses Supabase authentication.
-   Database access is designed around Supabase Row Level Security so
    users access their own records.
-   The application uses the Supabase anon/public key; the Supabase
    service-role key must never be exposed in client-facing application
    code or committed to the repository.
-   Keep local secrets out of Git and do not share personal account
    credentials.
-   The public demonstration account is separate from personal accounts
    and is intended for fictional sample data only. Its password is
    shared separately with the evaluator, not published in this
    repository.

## Testing

The project includes automated tests for application logic and
supporting functions. The latest recorded test run completed **571
tests: 570 passed, 0 failed and 1 skipped**.

These are automated project tests; they should not be interpreted as a
formal security audit or a guarantee of error-free operation in every
environment.

## Current Scope and Limitations

StudySense is a student-built web application intended to support study
organisation. It is not a learning management system or an official
college attendance system. Users are responsible for entering and
maintaining their own information.

The application currently provides rule-based calculations and visual
summaries. It does not claim to use artificial intelligence or machine
learning.

## Future Scope

Possible future improvements include: - Further usability and
accessibility refinements. - Additional export and reporting options. -
More flexible study-planning and progress insights. - Continued testing
across devices and browsers.

These are potential improvements and are not presented as features
already implemented.

## Project Information

-   **Project:** StudySense
-   **Repository:**
    [github.com/gb-137/StudySence](https://github.com/gb-137/StudySence)
-   **Hosted application:** [Open
    StudySense](https://studysense.streamlit.app/)

------------------------------------------------------------------------

*Developed as a Python course project.*
