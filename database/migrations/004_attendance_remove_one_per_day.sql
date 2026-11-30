-- =====================================================================
-- StudySense migration 004: remove the old one-record-per-day rule
-- Run ONCE, AFTER migrations 001, 002 and 003. Do not run it twice.
-- Run it only after the new Attendance page (batch 5C) is deployed and
-- you have checked it. begin/commit makes it all-or-nothing: if the
-- safety check or the drop fails, nothing is changed.
--
-- What it does:
--   Removes the table constraint attendance_one_per_day, the rule
--   unique (user_id, subject_id, class_date) from migration 001, which
--   migration 003 deliberately kept. While it exists the database
--   refuses a second attendance record for the same subject on the
--   same date, even when the class periods differ. Dropping it lets one
--   subject have several class periods on one date.
--
-- Safety check (the DO block):
--   Before dropping anything it confirms that the three unique indexes
--   created by migration 003 exist on public.attendance_records AND have
--   the definitions migration 003 gave them: valid, ready and unique, with
--   exactly these key columns in this order, and this partial condition:
--     attendance_one_untimed_uq
--       (user_id, subject_id, class_date) where start_time is null
--     attendance_one_timed_uq
--       (user_id, subject_id, class_date, start_time)
--       where start_time is not null
--     attendance_one_per_entry_uq
--       (user_id, timetable_entry_id, class_date)
--       where timetable_entry_id is not null
--   These indexes are what still prevent duplicate records after the old
--   rule is gone. If any is missing or defined differently, the script
--   stops with a clear message and changes nothing. (The condition text
--   is compared with brackets and spaces removed, so harmless formatting
--   differences do not matter.)
--
-- What stays, unchanged:
--   * every column, and every row (this script reads and writes no rows)
--   * the primary key, the status CHECK, the foreign keys
--   * the five CHECK rules from migration 003
--   * the three unique indexes above
--   * attendance_user_date_idx
--   * Row Level Security, the four attendance policies, the grants and
--     the user_id trigger
--   * every other table
--
-- Deliberately NOT used: CASCADE (so anything unexpectedly depending on
-- the old rule makes the drop fail instead of being removed) and
-- IF EXISTS (so a missing or renamed rule is reported, not skipped).
--
-- No rollback is included. Putting the old rule back would fail as soon
-- as any subject has two records on one date.
-- =====================================================================

begin;

do $$
declare
  matching_indexes integer;
begin
  select count(*)
  into matching_indexes
  from (
    values
      ('attendance_one_untimed_uq',
       array['user_id', 'subject_id', 'class_date'],
       'start_timeisnull'),
      ('attendance_one_timed_uq',
       array['user_id', 'subject_id', 'class_date', 'start_time'],
       'start_timeisnotnull'),
      ('attendance_one_per_entry_uq',
       array['user_id', 'timetable_entry_id', 'class_date'],
       'timetable_entry_idisnotnull')
  ) as expected (index_name, key_columns, predicate)
  join (
    select
      c.relname::text as index_name,
      (
        select array_agg(
                 pg_get_indexdef(i.indexrelid, key_pos.n, true)::text
                 order by key_pos.n
               )
        from generate_series(1, i.indnkeyatts) as key_pos(n)
      ) as key_columns,
      lower(regexp_replace(
        coalesce(pg_get_expr(i.indpred, i.indrelid), ''),
        '[()[:space:]]', '', 'g'
      )) as predicate
    from pg_index as i
    join pg_class as c on c.oid = i.indexrelid
    where i.indrelid = 'public.attendance_records'::regclass
      and i.indisunique
      and i.indisvalid
      and i.indisready
  ) as actual
    on actual.index_name = expected.index_name
   and actual.key_columns = expected.key_columns
   and actual.predicate = expected.predicate;

  if matching_indexes <> 3 then
    raise exception
      'Migration 004 stopped: the three unique indexes from migration 003 are not all on public.attendance_records with their expected columns and conditions. Run migration 003 first, or check the index definitions. Nothing was changed.';
  end if;
end;
$$;

alter table public.attendance_records
  drop constraint attendance_one_per_day;

commit;
