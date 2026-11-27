-- =====================================================================
-- StudySense migration 001: core tables
-- Run ONCE in the Supabase SQL editor. Do not run it twice.
-- begin/commit makes it all-or-nothing: if one statement fails,
-- nothing is created.
--
-- Rules used by every table:
--   id         unique row identifier (UUID)
--   user_id    owner of the row; filled automatically with the
--              logged-in user's id (auth.uid()). The app never sends it.
--   created_at when the row was created
-- =====================================================================

begin;

-- ---------------------------------------------------------------------
-- user_settings: one row per user
-- ---------------------------------------------------------------------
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

-- ---------------------------------------------------------------------
-- subjects
-- unique (user_id, id) lets child tables prove that a subject belongs
-- to the same user as the row pointing at it.
-- ---------------------------------------------------------------------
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

-- Two active subjects cannot share a name (case-insensitive),
-- but an archived one does not block re-using the name.
create unique index subjects_user_name_active_uq
  on public.subjects (user_id, lower(name))
  where is_archived = false;

-- ---------------------------------------------------------------------
-- timetable_entries
-- day_of_week: 0 = Monday ... 6 = Sunday (same as Python's weekday())
-- ---------------------------------------------------------------------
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

-- ---------------------------------------------------------------------
-- study_sessions
-- A running timer is a row with ended_at and duration_seconds empty.
-- started_at defaults to the database clock, so both devices agree.
-- ---------------------------------------------------------------------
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
  -- finished sessions have both values, running sessions have neither
  constraint sessions_finished_together
    check ((ended_at is null and duration_seconds is null)
        or (ended_at is not null and duration_seconds is not null)),
  constraint sessions_subject_fk
    foreign key (user_id, subject_id)
    references public.subjects (user_id, id)
    on delete no action
);

-- Only ONE running timer per user.
create unique index study_sessions_one_running_uq
  on public.study_sessions (user_id)
  where ended_at is null;

-- ---------------------------------------------------------------------
-- study_plans
-- ---------------------------------------------------------------------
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

-- ---------------------------------------------------------------------
-- attendance_records: one record per subject per date
-- ---------------------------------------------------------------------
create table public.attendance_records (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null default auth.uid()
    references auth.users (id) on delete cascade,
  subject_id uuid not null,
  class_date date not null,
  status text not null
    check (status in ('present', 'absent', 'cancelled')),
  created_at timestamptz not null default now(),
  constraint attendance_one_per_day
    unique (user_id, subject_id, class_date),
  constraint attendance_subject_fk
    foreign key (user_id, subject_id)
    references public.subjects (user_id, id)
    on delete no action
);

-- ---------------------------------------------------------------------
-- assignments
-- ---------------------------------------------------------------------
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

-- ---------------------------------------------------------------------
-- Indexes: make the common "my rows" lookups fast
-- ---------------------------------------------------------------------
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

-- ---------------------------------------------------------------------
-- Security: turn on Row Level Security for EVERY table now.
-- With no policies, nobody can read or write anything.
-- Migration 002 adds the policies that let you, and only you, in.
-- ---------------------------------------------------------------------
alter table public.user_settings      enable row level security;
alter table public.subjects           enable row level security;
alter table public.timetable_entries  enable row level security;
alter table public.study_sessions     enable row level security;
alter table public.study_plans        enable row level security;
alter table public.attendance_records enable row level security;
alter table public.assignments        enable row level security;

commit;
