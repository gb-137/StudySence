Database Migrations

This folder contains the numbered SQL migration files used to create and update the StudySense database.

Migrations must be executed in numerical order.

Migration Execution Log

Migration
Description
Executed
001_core_tables.sql
Creates the core database tables and relationships
Yes (previously executed; date not recorded)
002_rls_policies.sql
Creates Row Level Security policies
Yes (previously executed; date not recorded)
003_attendance_class_periods.sql
Attendance 2.0: adds class type, optional times and an optional timetable link to attendance_records
Yes. Executed successfully on 28 November 2026

Migrations 001 and 002 were executed successfully in the StudySense Supabase project before migration 003. Do not execute them again on the existing project.

Migration 003 was executed successfully in the StudySense Supabase project on 28 November 2026. Do not execute it again.

Migration 004 has not been created and has not been executed. It must only be run after Batch 5C is deployed and verified (see "Required deployment and migration sequence" below).

Migration Rules

1. Always execute migrations in numerical order.
2. Execute each migration only once per database.
3. Never edit a migration file after it has been executed.
4. For database structure or policy changes, create a new numbered migration.
5. Update this README whenever a migration is added or executed.
6. Keep database/schema.sql updated as a reference snapshot of the combined database structure.

Adding a New Migration

For a future database change:

1. Create a new SQL file using the next available number.
2. Give it a descriptive name. For example: 005_add_new_feature.sql (number 004 is reserved for Attendance 2.0, see below).
3. Write the required SQL statements.
4. Review the SQL before execution.
5. Execute it in the Supabase SQL Editor.
6. Update the execution log in this README.
7. Update database/schema.sql to reflect the new combined database structure.

Important: schema.sql

database/schema.sql is a reference snapshot only.

DO NOT EXECUTE IT.

It represents the combined database structure after the numbered migrations. It is maintained for reference and review.

For database setup, always use the numbered migration files in this folder.

database/schema.sql now represents the combined structure after migrations 001, 002 and 003. Migration Rule 6 still applies to every future migration.

Migration 003 notes (Attendance 2.0)

003_attendance_class_periods.sql adds these columns to attendance_records:

Column
Type
Meaning
class_type
text not null default 'regular'
regular or extra
start_time
time, nullable
Start of the class period
end_time
time, nullable
End of the class period
timetable_entry_id
uuid, nullable
Advisory link to a timetable entry (no foreign key)

Existing rows become regular, untimed, unlinked records. No times are invented.

It also adds these rules and indexes:

• class_type must be regular or extra.
• start_time and end_time are both present or both empty.
• end_time must be after start_time.
• An extra class must have times.
• A record with a timetable_entry_id must have times.
• Unique index: one untimed record per user, subject and date.
• Unique index: one timed record per user, subject, date and start time.
• Unique index: one record per user, timetable entry and date (when the entry is set).

It does NOT change timetable_entries, grants, Row Level Security policies or the user_id trigger.

The old rule stays for now. The existing rule attendance_one_per_day (one record per subject per date) is kept by migration 003. Until it is removed, the database still refuses a second record for the same subject and date, even if the times differ. Multiple periods for the same subject and date remain blocked until migration 004. Recording two periods of one subject on one day only works after migration 004.

Attendance 2.0 batch order

The staged order is 5A, then 5B, then 5C, then 5D. Do not reorder it.

Batch
5A
Work
Migration 003, database/queries.py, tests
Status
Implemented and committed. Migration 003 executed on 28 November 2026.
5B
Dashboard and analytics compatibility
Planned
5C
New Attendance page
Planned
5D
Migration 004: removes attendance_one_per_day
Planned. Must not run until 5C is deployed and verified.

Required deployment and migration sequence

Follow this sequence. Do not skip ahead:

1. Migration 003: done. It was reviewed and executed once in the Supabase SQL Editor on 28 November 2026. It was verified manually: the four new columns exist, the existing attendance record is still present and is still regular and untimed, the new constraints exist, and the old attendance_one_per_day constraint is still present. The read-only checks are kept below for reference.
2. Deploy and verify batches 5A, 5B and 5C, in that order. Batch 5A is committed. Its query code uses the new attendance columns, which migration 003 provides.
3. Before migration 004, do not expect multiple records for the same subject and date to work. Migration 003 deliberately keeps the old attendance_one_per_day constraint. During this stage, test the new Attendance page without trying to save multiple periods for the same subject on the same date.
4. Only after batch 5C is deployed and verified, execute migration 004. Migration 004 removes the old one-record-per-day constraint. It does not exist yet. When it is written, review and execute it once, as a separate migration.
5. Verify multiple-period attendance after migration 004. Confirm that two or more periods for the same subject and date can be recorded, while duplicate start times and duplicate timetable-entry/date links are still rejected.

Do not run migration 004 before the new Attendance page (5C) is deployed and verified.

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
