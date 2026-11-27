# StudySense database migrations

A migration is a numbered SQL file that makes one change to the
database. Files are run in number order, each one only once.

## How to run a migration (Supabase website, works on Android)

1. Open your project in Supabase, then SQL Editor, then New query.
2. Paste the whole migration file and tap Run.
3. If it succeeds, record it in the log below and commit the change.
4. If it fails, nothing is changed (each file is wrapped in
   begin/commit). Fix the cause, then run it again.

Never run a migration twice, and never edit one that has already
been run. Add a new migration instead.

## Migration log

| No. | File | What it does | Run in Supabase? |
|-----|------|--------------|------------------|
| 001 | 001_core_tables.sql | Creates the 7 tables, constraints, indexes, turns RLS on | No |
| 002 | 002_rls_policies.sql | Grants, ownership policies, user_id lock trigger | No |
| 003 | (Release 2) | Index for ICS re-imports | Not written yet |

Change "No" to "Yes (date)" after running each one.

## Rules for every new migration

1. Name it with the next number, for example 003_short_name.sql.
2. Wrap it in begin; and commit;.
3. Every new table must have:
   - a user_id column: uuid not null default auth.uid(),
     referencing auth.users (id) on delete cascade
   - row level security enabled
   - revoke all from anon and authenticated, then grant only
     select, insert, update, delete to authenticated
   - four policies (select, insert, update, delete) using
     user_id = (select auth.uid())
   - the prevent_user_id_change trigger on update
4. A new table that points to subjects must use the composite
   foreign key (user_id, subject_id) referencing subjects (user_id, id).
5. Add the change to database/schema.sql and update its
   "Included migrations" line.
6. Never put the service_role key in any file.

## Order matters

001 must be run before 002. 002 refers to tables created by 001.
