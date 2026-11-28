Database Migrations
This folder contains the numbered SQL migration files used to create and update the StudySense database.
Migrations must be executed in numerical order.
Migration Execution Log
Migration                            Description             Executed
001_core_tables.sql                Creates the core        Yes (date not recorded) database tables and
relationships
002_rls_policies.sql               Creates Row Level       Yes (date not recorded) Security policies
003_attendance_class_periods.sql   Attendance 2.0: adds    No - written, not yet class type, optional    executed times and an optional
timetable link to
attendance_records
Migrations 001 and 002 have already been executed successfully in the StudySense Supabase project. Do not execute them again on the existing project.
Migration 003 has NOT been executed anywhere. It has not been run against a real database, so it is untested SQL. Review it, then run it once in the Supabase SQL Editor (see "Migration 003 notes" below) and update the table above.
Migration Rules
Always execute migrations in numerical order.
Execute each migration only once per database.
Never edit a migration file after it has been executed.
For database structure or policy changes, create a new numbered migration.
Update this README whenever a migration is added or executed.
Keep database/schema.sql updated as a reference snapshot of the combined database structure.
Adding a New Migration
For a future database change:
Create a new SQL file using the next available number.
Give it a descriptive name.
For example: 003_add_new_feature.sql
Write the required SQL statements.
Review the SQL before execution.
Execute it in the Supabase SQL Editor.
Update the execution log in this README.
Update database/schema.sql to reflect the new combined database structure.
Important: schema.sql
database/schema.sql is a reference snapshot only.
DO NOT EXECUTE IT.
It represents the combined database structure after the numbered migrations. It is maintained for reference and review.
For database setup, always use the numbered migration files in this folder.
Migration 003 notes (Attendance 2.0)
003_attendance_class_periods.sql adds these columns to attendance_records:
Column                  Type                                Meaning
class_type            text not null default 'regular'   regular or extra
start_time            time, nullable                    Start of the class period
end_time              time, nullable                    End of the class period
timetable_entry_id    uuid, nullable                    Advisory link to a timetable entry (no foreign key)
Existing rows become regular, untimed, unlinked records. No times are invented.
It also adds these rules and indexes:
class_type must be regular or extra.
start_time and end_time are both present or both empty.
end_time must be after start_time.
An extra class must have times.
A record with a timetable_entry_id must have times.
Unique index: one untimed record per user, subject and date.
Unique index: one timed record per user, subject, date and start time.
Unique index: one record per user, timetable entry and date (when the entry is set).
It does NOT change timetable_entries, grants, Row Level Security policies or the user_id trigger.
The old rule stays for now. The existing rule attendance_one_per_day (one record per subject per date) is kept by migration 003. Until it is removed, the database still refuses a second record for the same subject and date, even if the times differ. Recording two periods of one subject on one day only works after migration 004.
Attendance 2.0 batch order
Batch   Work
5A      Migration 003, database/queries.py, tests 5B      Dashboard and analytics compatibility 5C      New Attendance page 5D      Migration 004: removes attendance_one_per_day
Required deployment and migration sequence
Follow this sequence. Do not skip ahead:
Review and execute migration 003. Run it once in the Supabase SQL Editor, after reviewing the SQL. Verify it using the read-only checks below.
Deploy and verify batches 5A, 5B and 5C. Migration 003 must be in place before deploying the updated query code in 5A, because that code uses the new attendance columns.
Before migration 004, do not expect multiple records for the same subject and date to work. Migration 003 deliberately keeps the old attendance_one_per_day constraint. During this stage, test the new Attendance page without trying to save multiple periods for the same subject on the same date.
Only after batch 5C is deployed and verified, execute migration 004. Migration 004 removes the old one-record-per-day constraint. Review and execute it once, as a separate migration.
Verify multiple-period attendance after migration 004. Confirm that two or more periods for the same subject and date can be recorded, while duplicate start times and duplicate timetable-entry/date links are still rejected.
Do not run migration 004 before the new Attendance page (5C) is deployed and verified.
Checking migration 003 after you run it (manual)
Run these in the Supabase SQL Editor after executing the migration. They only read data.
-- Expect 4 rows: class_type, start_time, end_time, timetable_entry_id
select column_name, data_type, is_nullable, column_default
from information_schema.columns
where table_schema = 'public' and table_name = 'attendance_records'
  and column_name in ('class_type', 'start_time', 'end_time', 'timetable_entry_id');

-- Expect every old row to be regular, untimed and unlinked:
-- all three counts equal total_rows
select count(*) as total_rows,
       count(*) filter (where class_type = 'regular') as regular_rows,
       count(*) filter (where start_time is null and end_time is null) as untimed_rows,
       count(*) filter (where timetable_entry_id is null) as unlinked_rows
from public.attendance_records;

-- Expect 5 constraints and 3 new indexes, plus the old
-- attendance_one_per_day constraint still present
select conname from pg_constraint
where conrelid = 'public.attendance_records'::regclass order by conname;

select indexname from pg_indexes
where schemaname = 'public' and tablename = 'attendance_records' order by indexname;

-- Expect the 4 attendance policies from migration 002, unchanged
select policyname, cmd from pg_policies
where schemaname = 'public' and tablename = 'attendance_records' order by policyname;
schema.sql
database/schema.sql has NOT been updated for migration 003 yet. Migration Rule 6 still applies: update the snapshot once 003 has been reviewed and executed. It is a reference only and must never be executed.
