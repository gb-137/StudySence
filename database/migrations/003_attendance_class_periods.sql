-- =====================================================================
-- StudySense migration 003: attendance class periods (Attendance 2.0)
-- Run ONCE, AFTER migrations 001 and 002. Do not run it twice.
-- begin/commit makes it all-or-nothing: if one statement fails,
-- nothing is changed.
--
-- What it does:
--   Lets one subject have SEVERAL attendance records on one date, one
--   per class period, by adding four columns to attendance_records:
--     class_type          'regular' or 'extra' (separate from status)
--     start_time          optional
--     end_time            optional
--     timetable_entry_id  optional, ADVISORY link to timetable_entries
--
-- Existing rows:
--   Every existing row becomes class_type = 'regular', with no times and
--   no timetable link (the column defaults). No times are invented.
--
-- What it deliberately does NOT do:
--   * It does not touch timetable_entries.
--   * It does not add a foreign key for timetable_entry_id. The app
--     checks, when it writes, that the entry is yours and belongs to the
--     same subject.
--   * It KEEPS the old rule attendance_one_per_day: unique
--     (user_id, subject_id, class_date). While that rule exists, the
--     database still allows only ONE record per subject per date, timed
--     or not. A later migration 004 removes it, after the new app code
--     has been deployed and checked.
--   * It does not change grants, Row Level Security policies or the
--     user_id trigger. The existing table-level grants already cover
--     the new columns, and the policies filter rows by user_id only.
-- =====================================================================

begin;

-- ---------------------------------------------------------------------
-- 1. New columns
-- ---------------------------------------------------------------------
alter table public.attendance_records
  add column class_type text not null default 'regular',
  add column start_time time,
  add column end_time time,
  add column timetable_entry_id uuid;

-- ---------------------------------------------------------------------
-- 2. Rules (CHECK constraints)
-- ---------------------------------------------------------------------
alter table public.attendance_records
  add constraint attendance_class_type_valid
    check (class_type in ('regular', 'extra')),

  -- start and end are both present or both empty
  add constraint attendance_times_together
    check ((start_time is null) = (end_time is null)),

  add constraint attendance_time_order
    check (start_time is null or end_time > start_time),

  -- an extra class must say when it happened
  add constraint attendance_extra_has_times
    check (class_type <> 'extra' or start_time is not null),

  -- a timetable link only makes sense for a record with times
  add constraint attendance_entry_has_times
    check (timetable_entry_id is null or start_time is not null);

-- ---------------------------------------------------------------------
-- 3. Partial unique indexes: no duplicate records for the same class
-- ---------------------------------------------------------------------
-- At most one UNTIMED record per subject per date.
create unique index attendance_one_untimed_uq
  on public.attendance_records (user_id, subject_id, class_date)
  where start_time is null;

-- At most one TIMED record per subject, date and start time.
create unique index attendance_one_timed_uq
  on public.attendance_records (user_id, subject_id, class_date, start_time)
  where start_time is not null;

-- At most one record per timetable entry per date.
create unique index attendance_one_per_entry_uq
  on public.attendance_records (user_id, timetable_entry_id, class_date)
  where timetable_entry_id is not null;

commit;
