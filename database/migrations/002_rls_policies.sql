-- =====================================================================
-- StudySense migration 002: Row Level Security policies
-- Run ONCE, AFTER migration 001. Do not run it twice.
-- begin/commit makes it all-or-nothing.
--
-- Result: only a logged-in user can touch the tables, and only
-- their own rows. Logged-out visitors (role "anon") get nothing.
-- The service_role key is never used by StudySense.
-- =====================================================================

begin;

-- ---------------------------------------------------------------------
-- 1. Grants: which roles may use the tables at all
--    Start from zero, then give "authenticated" only what it needs.
--    TRUNCATE is deliberately not granted (RLS cannot limit it).
-- ---------------------------------------------------------------------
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

-- ---------------------------------------------------------------------
-- 2. Trigger: user_id can never be changed after a row is created
-- ---------------------------------------------------------------------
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

-- ---------------------------------------------------------------------
-- 3. Policies (all "to authenticated", none for anon)
--    using      = which EXISTING rows you may see / change / delete
--    with check = what a NEW or CHANGED row must look like
-- ---------------------------------------------------------------------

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

commit;
