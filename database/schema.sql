-- =====================================================================
-- REFERENCE SNAPSHOT ONLY — DO NOT EXECUTE. This file MUST NOT be run.
-- DO NOT paste it into the Supabase SQL Editor and DO NOT run it anywhere.
-- This file represents the FINAL combined database structure after
-- migrations 001, 002, 003 and 004. It is not a migration and not a
-- script to run in order.
-- For database setup, use the numbered migration files in database/migrations/.
-- Keep this snapshot updated whenever a new migration is added.
-- Included migrations: 001, 002, 003, 004
-- =====================================================================

begin;

-- =====================================================================
-- PART 1 (migration 001): core tables
-- =====================================================================

-- user_settings: one row per user
create table public.user_settings (
  user_id uuid primary key default auth.uid()
    references auth.users (id) on delete cascade,
  timezone text not null default 'Asia/Kolkata',
  weekly_goal_minutes integer not null default 600
    check (weekly_goal_minutes > 0),
  day_start time not null default '08:00',
  day_end time not null default '18:00',
  created_at timestamptz not null default now(),
  constraint user_settings_day_window check (day_end > day_start)
);

-- subjects
create table public.subjects (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null default auth.uid()
    references auth.users (id) on delete cascade,
  name text not null check (length(btrim(name)) > 0),
  code text,
  teacher text,
  color text not null default '#4F46E5'
    check (color ~ '^#[0-9A-Fa-f]{6}$'),
  target_attendance integer not null default 75
    check (target_attendance between 0 and 100),
  weekly_goal_minutes integer
    check (weekly_goal_minutes is null or weekly_goal_minutes >= 0),
  is_archived boolean not null default false,
  created_at timestamptz not null default now(),
  constraint subjects_user_id_id_uq unique (user_id, id)
);

create unique index subjects_user_name_active_uq
  on public.subjects (user_id, lower(name))
  where is_archived = false;

-- timetable_entries (day_of_week: 0 = Monday ... 6 = Sunday)
create table public.timetable_entries (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null default auth.uid()
    references auth.users (id) on delete cascade,
  subject_id uuid not null,
  day_of_week smallint not null check (day_of_week between 0 and 6),
  start_time time not null,
  end_time time not null,
  room text,
  entry_type text not null default 'class'
    check (entry_type in ('class', 'lab', 'tutorial')),
  source text not null default 'manual'
    check (source in ('manual', 'ics', 'ocr')),
  external_uid text,
  created_at timestamptz not null default now(),
  constraint timetable_time_order check (end_time > start_time),
  constraint timetable_subject_fk
    foreign key (user_id, subject_id)
    references public.subjects (user_id, id)
    on delete no action
);

-- study_sessions (running timer = ended_at and duration_seconds empty)
create table public.study_sessions (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null default auth.uid()
    references auth.users (id) on delete cascade,
  subject_id uuid not null,
  started_at timestamptz not null default now(),
  ended_at timestamptz,
  duration_seconds integer check (duration_seconds >= 0),
  notes text,
  source text not null default 'timer'
    check (source in ('timer', 'manual')),
  created_at timestamptz not null default now(),
  constraint sessions_time_order
    check (ended_at is null or ended_at >= started_at),
  constraint sessions_finished_together
    check ((ended_at is null and duration_seconds is null)
        or (ended_at is not null and duration_seconds is not null)),
  constraint sessions_subject_fk
    foreign key (user_id, subject_id)
    references public.subjects (user_id, id)
    on delete no action
);

create unique index study_sessions_one_running_uq
  on public.study_sessions (user_id)
  where ended_at is null;

-- study_plans
create table public.study_plans (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null default auth.uid()
    references auth.users (id) on delete cascade,
  subject_id uuid not null,
  title text not null check (length(btrim(title)) > 0),
  planned_date date not null,
  start_time time not null,
  end_time time not null,
  status text not null default 'planned'
    check (status in ('planned', 'done', 'skipped')),
  created_at timestamptz not null default now(),
  constraint plans_time_order check (end_time > start_time),
  constraint plans_subject_fk
    foreign key (user_id, subject_id)
    references public.subjects (user_id, id)
    on delete no action
);

-- attendance_records: one record per class period. A subject can have
-- several records on one date. Migration 004 removed the old rule
-- attendance_one_per_day (one record per subject per date), so it is not
-- part of this final structure. See PART 3 for the period columns and the
-- unique indexes that prevent duplicate records.
create table public.attendance_records (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null default auth.uid()
    references auth.users (id) on delete cascade,
  subject_id uuid not null,
  class_date date not null,
  status text not null
    check (status in ('present', 'absent', 'cancelled')),
  created_at timestamptz not null default now(),
  constraint attendance_subject_fk
    foreign key (user_id, subject_id)
    references public.subjects (user_id, id)
    on delete no action
);

-- assignments
create table public.assignments (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null default auth.uid()
    references auth.users (id) on delete cascade,
  subject_id uuid not null,
  title text not null check (length(btrim(title)) > 0),
  description text,
  due_date date not null,
  priority text not null default 'medium'
    check (priority in ('low', 'medium', 'high')),
  status text not null default 'pending'
    check (status in ('pending', 'in_progress', 'submitted')),
  marks numeric(6, 2) check (marks is null or marks >= 0),
  created_at timestamptz not null default now(),
  constraint assignments_subject_fk
    foreign key (user_id, subject_id)
    references public.subjects (user_id, id)
    on delete no action
);

-- indexes
create index timetable_user_day_idx
  on public.timetable_entries (user_id, day_of_week, start_time);
create index timetable_subject_idx
  on public.timetable_entries (user_id, subject_id);
create index sessions_user_started_idx
  on public.study_sessions (user_id, started_at desc);
create index sessions_subject_idx
  on public.study_sessions (user_id, subject_id);
create index plans_user_date_idx
  on public.study_plans (user_id, planned_date);
create index plans_subject_idx
  on public.study_plans (user_id, subject_id);
create index attendance_user_date_idx
  on public.attendance_records (user_id, class_date);
create index assignments_user_due_idx
  on public.assignments (user_id, due_date);
create index assignments_subject_idx
  on public.assignments (user_id, subject_id);

-- Row Level Security switched on for every table
alter table public.user_settings      enable row level security;
alter table public.subjects           enable row level security;
alter table public.timetable_entries  enable row level security;
alter table public.study_sessions     enable row level security;
alter table public.study_plans        enable row level security;
alter table public.attendance_records enable row level security;
alter table public.assignments        enable row level security;

-- =====================================================================
-- PART 2 (migration 002): grants, trigger and policies
-- =====================================================================

revoke all on table
  public.user_settings,
  public.subjects,
  public.timetable_entries,
  public.study_sessions,
  public.study_plans,
  public.attendance_records,
  public.assignments
from anon, authenticated;

grant select, insert, update, delete on table
  public.user_settings,
  public.subjects,
  public.timetable_entries,
  public.study_sessions,
  public.study_plans,
  public.attendance_records,
  public.assignments
to authenticated;

-- user_id can never be changed after a row is created
create function public.prevent_user_id_change()
returns trigger
language plpgsql
set search_path = ''
as $$
begin
  if new.user_id is distinct from old.user_id then
    raise exception 'user_id cannot be changed';
  end if;
  return new;
end;
$$;

create trigger user_settings_lock_user_id
  before update on public.user_settings
  for each row execute function public.prevent_user_id_change();
create trigger subjects_lock_user_id
  before update on public.subjects
  for each row execute function public.prevent_user_id_change();
create trigger timetable_entries_lock_user_id
  before update on public.timetable_entries
  for each row execute function public.prevent_user_id_change();
create trigger study_sessions_lock_user_id
  before update on public.study_sessions
  for each row execute function public.prevent_user_id_change();
create trigger study_plans_lock_user_id
  before update on public.study_plans
  for each row execute function public.prevent_user_id_change();
create trigger attendance_records_lock_user_id
  before update on public.attendance_records
  for each row execute function public.prevent_user_id_change();
create trigger assignments_lock_user_id
  before update on public.assignments
  for each row execute function public.prevent_user_id_change();

-- user_settings
create policy user_settings_select_own on public.user_settings
  for select to authenticated
  using (user_id = (select auth.uid()));
create policy user_settings_insert_own on public.user_settings
  for insert to authenticated
  with check (user_id = (select auth.uid()));
create policy user_settings_update_own on public.user_settings
  for update to authenticated
  using (user_id = (select auth.uid()))
  with check (user_id = (select auth.uid()));
create policy user_settings_delete_own on public.user_settings
  for delete to authenticated
  using (user_id = (select auth.uid()));

-- subjects
create policy subjects_select_own on public.subjects
  for select to authenticated
  using (user_id = (select auth.uid()));
create policy subjects_insert_own on public.subjects
  for insert to authenticated
  with check (user_id = (select auth.uid()));
create policy subjects_update_own on public.subjects
  for update to authenticated
  using (user_id = (select auth.uid()))
  with check (user_id = (select auth.uid()));
create policy subjects_delete_own on public.subjects
  for delete to authenticated
  using (user_id = (select auth.uid()));

-- timetable_entries
create policy timetable_entries_select_own on public.timetable_entries
  for select to authenticated
  using (user_id = (select auth.uid()));
create policy timetable_entries_insert_own on public.timetable_entries
  for insert to authenticated
  with check (user_id = (select auth.uid()));
create policy timetable_entries_update_own on public.timetable_entries
  for update to authenticated
  using (user_id = (select auth.uid()))
  with check (user_id = (select auth.uid()));
create policy timetable_entries_delete_own on public.timetable_entries
  for delete to authenticated
  using (user_id = (select auth.uid()));

-- study_sessions
create policy study_sessions_select_own on public.study_sessions
  for select to authenticated
  using (user_id = (select auth.uid()));
create policy study_sessions_insert_own on public.study_sessions
  for insert to authenticated
  with check (user_id = (select auth.uid()));
create policy study_sessions_update_own on public.study_sessions
  for update to authenticated
  using (user_id = (select auth.uid()))
  with check (user_id = (select auth.uid()));
create policy study_sessions_delete_own on public.study_sessions
  for delete to authenticated
  using (user_id = (select auth.uid()));

-- study_plans
create policy study_plans_select_own on public.study_plans
  for select to authenticated
  using (user_id = (select auth.uid()));
create policy study_plans_insert_own on public.study_plans
  for insert to authenticated
  with check (user_id = (select auth.uid()));
create policy study_plans_update_own on public.study_plans
  for update to authenticated
  using (user_id = (select auth.uid()))
  with check (user_id = (select auth.uid()));
create policy study_plans_delete_own on public.study_plans
  for delete to authenticated
  using (user_id = (select auth.uid()));

-- attendance_records
create policy attendance_records_select_own on public.attendance_records
  for select to authenticated
  using (user_id = (select auth.uid()));
create policy attendance_records_insert_own on public.attendance_records
  for insert to authenticated
  with check (user_id = (select auth.uid()));
create policy attendance_records_update_own on public.attendance_records
  for update to authenticated
  using (user_id = (select auth.uid()))
  with check (user_id = (select auth.uid()));
create policy attendance_records_delete_own on public.attendance_records
  for delete to authenticated
  using (user_id = (select auth.uid()));

-- assignments
create policy assignments_select_own on public.assignments
  for select to authenticated
  using (user_id = (select auth.uid()));
create policy assignments_insert_own on public.assignments
  for insert to authenticated
  with check (user_id = (select auth.uid()));
create policy assignments_update_own on public.assignments
  for update to authenticated
  using (user_id = (select auth.uid()))
  with check (user_id = (select auth.uid()));
create policy assignments_delete_own on public.assignments
  for delete to authenticated
  using (user_id = (select auth.uid()));

-- =====================================================================
-- PART 3 (migration 003): attendance class periods (Attendance 2.0)
-- Adds four columns, five CHECK constraints and three partial unique
-- indexes to attendance_records. These indexes are what prevent
-- duplicate class records now that the old one-record-per-subject-per-date
-- rule is gone (see PART 4).
-- No new grants, policies or triggers: those from PART 2 already cover
-- the new columns.
-- =====================================================================

alter table public.attendance_records
  add column class_type text not null default 'regular',
  add column start_time time,
  add column end_time time,
  add column timetable_entry_id uuid;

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

-- =====================================================================
-- PART 4 (migration 004): old one-record-per-day rule removed
-- Migration 004 dropped the constraint attendance_one_per_day (unique on
-- user_id, subject_id, class_date), so one subject can now have several
-- class periods on one date. This snapshot shows the FINAL structure, so
-- that constraint does not appear in PART 1 and there is no statement
-- for it here. Nothing else changed: the CHECK rules and the three
-- partial unique indexes above, the foreign keys, attendance_user_date_idx,
-- Row Level Security, the policies, the grants and the trigger are as
-- shown in the other parts.
-- =====================================================================

commit;
