StudySense
StudySense is a study planner and analytics app for students. It is built with Streamlit and uses Supabase (Postgres with Row Level Security) for accounts and data. It is designed to work well on a phone as well as a computer.
What it does
Each student signs in with their own account and sees only their own data.
Page
Purpose
Dashboard (app.py)
Today at a glance: study time, classes, attendance, assignments due, running timer
Subjects
Add, edit, archive, restore and delete subjects
Timetable
Weekly timetable of classes, labs and tutorials
Study Timer
Start and stop a timer, or add a past session by hand
Study Plans
Plan study sessions and mark them done or skipped
Attendance
Mark attendance per subject and date, with percentages against a target
Assignments
Track assignments by due date, priority and status
Analytics
Study time, plans, attendance and assignments over the last 7, 30 or 90 days
Archived subjects keep their history in study time and attendance figures. Assignments (a "to do" list) count active subjects only, on both the Dashboard and the Analytics page.
Setup
1. Database (Supabase)
Create a Supabase project.
Open SQL Editor and run the migration files in database/migrations/ in number order, each one once: 001_core_tables.sql, then 002_rls_policies.sql.
Record each run in the log in database/migrations/README.md.
database/schema.sql is a reference snapshot only. Do not run it. It shows the combined result of migrations 001 and 002 in one file, so the database structure can be read and reviewed in one place. Database setup must always use the numbered migrations in database/migrations/, run in order. Whenever a new migration is added, schema.sql is updated to match.
Never edit a migration that has already been run. Add a new numbered migration instead (see the rules in database/migrations/README.md).
2. Secrets
The app reads two secrets through Streamlit's secrets system:
SUPABASE_URL = "https://your-project-id.supabase.co"
SUPABASE_ANON_KEY = "your-anon-public-key-goes-here"
Deployed on Streamlit Community Cloud: paste them into the app's Settings → Secrets.
Running locally: copy .streamlit/secrets.toml.example to .streamlit/secrets.toml and fill in your values. That file is ignored by git.
The app only accepts the anon (publishable) key. If a service_role key is supplied, the app rejects it with a configuration error.
3. Run or deploy
Locally: pip install -r requirements.txt, then streamlit run app.py.
Streamlit Community Cloud: connect the repository, set the main file to app.py, and add the secrets above. Each new commit redeploys the app.
Project layout
app.py                 Dashboard and login screen (the entry point)
pages/                 The seven other pages, one file each
database/
  connection.py        Supabase client and login handling
  queries.py           All database reads and writes
  schema.sql           Reference snapshot (do NOT run; see above)
  migrations/          Numbered SQL migrations and their log
utils/
  auth.py              Login, registration, page protection
  analytics.py         Calculations behind the Dashboard and Analytics
  helpers.py           Dates, timezones, durations
  ui.py                Shared styling and small display components
test_batch3a.py        Mock tests: queries and pages
test_batch3b.py        Mock tests: Dashboard
test_batch3c.py        Mock tests: Analytics and archived subjects
Pages never talk to Supabase directly. They go through database/queries.py.
Running the tests
The tests are mock tests. They run the real application code against an in-memory fake of Supabase (with simulated Row Level Security) and a fake of Streamlit. They do not test a real Supabase database or the deployed app, so they cannot catch problems in your actual Supabase configuration.
From the repository folder:
python3 -m unittest test_batch3a test_batch3b test_batch3c
or, if you have pytest installed (pip install -r requirements-dev.txt):
python3 -m pytest
Each file can also be run on its own, for example python3 test_batch3a.py. The tests use the repository folder they sit in, from any working directory. To test a different copy of the code, set TREE=/path/to/that/copy.
Security notes
Keep the GitHub repository private.
Only the anon key is used; the service_role key must never be put in any file or in the app's secrets.
user_id is never sent by the app. The database fills it in from the login, and Row Level Security lets each user see and change only their own rows.
Never commit .env, .streamlit/secrets.toml or exported data. They are listed in .gitignore.
Known limitations
The timezone defaults to Asia/Kolkata and weekly goal to 600 minutes. There is no settings screen to change them yet.
Study sessions cannot be edited or deleted in the app.
A user stays logged in only while their browser tab session lasts; refreshing the page may require logging in again.
Timetable import from calendar (ICS) files is planned but not built.
