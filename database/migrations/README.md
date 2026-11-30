Database Migrations
This folder contains the numbered SQL migration files used to create and update the StudySense database.
Migrations must be executed in numerical order.
Migration Execution Log
Migration Description Executed 001_core_tables.sql Creates the core database tables and relationships Yes (previously executed; date not recorded) 002_rls_policies.sql Creates Row Level Security policies Yes (previously executed; date not recorded) 003_attendance_class_periods.sql Attendance 2.0: adds class type, optional times and an optional timetable link to attendance_records Yes. Executed successfully on 28 November 2026 004_attendance_remove_one_per_day.sql Attendance 2.0: removes the old one-record-per-subject-per-date rule (attendance_one_per_day) from attendance_records No. Prepared only. NOT executed yet. Do not run it until batch 5C is deployed and verified.
Migrations 001 and 002 were executed successfully in the StudySense Supabase project before migration 003. Do not execute them again on the existing project.
Migration 003 was executed successfully in the StudySense Supabase project on 28 November 2026. Do not execute it again.
Migration 004 has been prepared (004_attendance_remove_one_per_day.sql) but has NOT been executed. It must only be run once, after Batch 5C is deployed and verified (see "Required deployment and migration sequence" below). When you run it, record the date here.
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
Give it a descriptive name. For example: 005_add_new_feature.sql (numbers 001 to 004 are already used).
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
database/schema.sql is a final snapshot of the combined structure after migrations 001, 002, 003 and 004. It is documentation, not a script, and must never be executed. Migration Rule 6 still applies to every future migration.
Migration 003 notes (Attendance 2.0)
003_attendance_class_periods.sql adds these columns to attendance_records:
Column Type Meaning class_type text not null default 'regular' regular or extra start_time time, nullable Start of the class period end_time time, nullable End of the class period timetable_entry_id uuid, nullable Advisory link to a timetable entry (no foreign key)
Existing rows become regular, untimed, unlinked records. No times are invented.
It also adds these rules and indexes:
• class_type must be regular or extra. • start_time and end_time are both present or both empty. • end_time must be after start_time. • An extra class must have times. • A record with a timetable_entry_id must have times. • Unique index: one untimed record per user, subject and date. • Unique index: one timed record per user, subject, date and start time. • Unique index: one record per user, timetable entry and date (when the entry is set).
It does NOT change timetable_entries, grants, Row Level Security policies or the user_id trigger.
The old rule was kept by migration 003. The existing rule attendance_one_per_day (one record per subject per date) stays in place until migration 004 is executed. Until then the database still refuses a second record for the same subject and date, even if the times differ. Recording two periods of one subject on one day only works once migration 004 is executed.
Attendance 2.0 batch order
The staged order is 5A, then 5B, then 5C, then 5D. Do not reorder it.
Batch Work Status 5A Migration 003, database/queries.py, tests Implemented and committed. Migration 003 executed on 28 November 2026. 5B Dashboard and analytics compatibility Implemented and committed. 5C New Attendance page Implemented and committed. Confirm it is deployed and checked before running migration 004. 5D Migration 004: removes attendance_one_per_day Migration file, schema snapshot, wording updates and tests prepared. Migration 004 NOT executed yet. Must not run until 5C is deployed and verified.
Required deployment and migration sequence
Follow this sequence. Do not skip ahead:
Migration 003: done. It was reviewed and executed once in the Supabase SQL Editor on 28 November 2026. It was verified manually: the four new columns exist, the existing attendance record is still present and is still regular and untimed, the new constraints exist, and the old attendance_one_per_day constraint is still present. The read-only checks are kept below for reference.
Deploy and verify batches 5A, 5B and 5C, in that order. Batch 5A is committed. Its query code uses the new attendance columns, which migration 003 provides.
Before migration 004, do not expect multiple records for the same subject and date to work. Migration 003 deliberately keeps the old attendance_one_per_day constraint. During this stage, test the new Attendance page without trying to save multiple periods for the same subject on the same date.
Only after batch 5C is deployed and verified, execute migration 004 (004_attendance_remove_one_per_day.sql). It removes the old one-record-per-day constraint. Read the SQL, run it once in the Supabase SQL Editor as a separate migration, and run the read-only checks below. Run migration 004 first, then commit the batch 5D wording updates (queries.py, pages/5_Attendance.py, utils/analytics.py). The app works either way. Until migration 004 is executed, a second period for the same subject and date is refused by the database.
Verify multiple-period attendance after migration 004. Confirm that two or more periods for the same subject and date can be recorded, while duplicate start times and duplicate timetable-entry/date links are still rejected.
Do not run migration 004 before the new Attendance page (5C) is deployed and verified.
Migration 004 notes (Attendance 2.0, final step)
004_attendance_remove_one_per_day.sql runs this in one transaction:
• A safety check confirms the three unique indexes from migration 003 (attendance_one_untimed_uq, attendance_one_timed_uq, attendance_one_per_entry_uq) exist on public.attendance_records, are valid, ready and unique, and have exactly the expected key columns (in order) and partial condition. If any is missing or different it stops and changes nothing. • ALTER TABLE public.attendance_records DROP CONSTRAINT attendance_one_per_day. There is no CASCADE and no IF EXISTS, on purpose.
It changes no rows, no columns, no other constraint or index, no Row Level Security policy, no grant and no trigger.
After migration 004:
• A subject can have several class periods on one date. • A whole-day (untimed) record and timed records can exist for the same subject and date. • Still refused: the same subject, date and start time twice; the same timetable entry on the same date twice; a second untimed record for the same subject and date. • The database does not check that two periods of one subject overlap in time. It never did.
There is no rollback script. Putting attendance_one_per_day back would fail as soon as any subject has two records on one date. If it is ever needed, it must be a new numbered migration, written after the extra records are dealt with.
Checking migration 004 (manual, read-only)
Run these in the Supabase SQL Editor. Before running migration 004, note the row count from the second query (the total_rows query). They only read data.
-- Before running 004 (optional): see the real index definitions. Each
-- indexdef should show the columns and WHERE condition listed above.
select indexname, indexdef from pg_indexes
where schemaname = 'public' and tablename = 'attendance_records'
  and indexname like 'attendance_one_%_uq' order by indexname;
-- Row count: must be the same before and after migration 004
select count(*) as total_rows from public.attendance_records;
-- Expect: attendance_one_per_day is NOT listed. The 5 constraints from
-- migration 003 and attendance_subject_fk must still be listed.
select conname from pg_constraint
where conrelid = 'public.attendance_records'::regclass order by conname;
-- Expect: attendance_one_per_day is NOT listed. These must still be listed:
-- attendance_one_untimed_uq, attendance_one_timed_uq,
-- attendance_one_per_entry_uq, attendance_user_date_idx
select indexname from pg_indexes
where schemaname = 'public' and tablename = 'attendance_records' order by indexname;
-- Expect the same 4 attendance policies as before
select policyname, cmd from pg_policies
where schemaname = 'public' and tablename = 'attendance_records' order by policyname;
Then check in the app that two periods of one subject on one date can be saved, and that saving the same start time again is refused.
Checking migration 003 (manual, read-only)
Migration 003 has already been executed and checked. These queries only read data and can be run again in the Supabase SQL Editor at any time.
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
