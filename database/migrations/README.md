# StudySense Database Migrations

This directory contains the numbered SQL migration files used to create
and update the StudySense database.

Migrations must be applied in numerical order, once per database. The
execution record below describes the current StudySense Supabase
project.

## Migration execution log

  --------------------------------------------------------------------------------------------------
  Migration                                 Purpose                          Status in the
                                                                             StudySense project
  ----------------------------------------- -------------------------------- -----------------------
  `001_core_tables.sql`                     Creates the core database tables Executed successfully
                                            and relationships                

  `002_rls_policies.sql`                    Creates Row Level Security       Executed successfully
                                            policies                         

  `003_attendance_class_periods.sql`        Adds support for individual      Executed successfully
                                            attendance periods               on 28 November 2026

  `004_attendance_remove_one_per_day.sql`   Removes the old                  Executed successfully
                                            one-record-per-subject-per-day   on 30 November 2026
                                            restriction                      
  --------------------------------------------------------------------------------------------------

**All four migrations have been executed successfully in the existing
StudySense Supabase project. Do not run them again on that project.**

Migrations 001 and 002 were executed before migration 003; their exact
execution dates were not recorded.

## Important database snapshot

`database/schema.sql` is a reference snapshot of the combined database
structure after migrations 001--004.

**DO NOT EXECUTE `database/schema.sql`.**

For database setup, use the numbered migration files. The snapshot is
maintained for reviewing the resulting structure; it is not a
replacement for the migration sequence.

## Migration rules

1.  Apply migrations in numerical order.
2.  Execute each migration only once per database.
3.  Never edit a migration file after it has been executed.
4.  For a future database change, create a new migration using the next
    available number.
5.  Review a migration before execution.
6.  Update this README and the reference snapshot when a new migration
    is introduced and applied.

## Migration 003 --- Attendance 2.0 fields

`003_attendance_class_periods.sql` added the following columns to
`attendance_records`:

  -----------------------------------------------------------------------
  Column                              Purpose
  ----------------------------------- -----------------------------------
  `class_type`                        Identifies a record as `regular` or
                                      `extra`; defaults to `regular`

  `start_time`                        Optional start time of the class
                                      period

  `end_time`                          Optional end time of the class
                                      period

  `timetable_entry_id`                Optional advisory link to a
                                      timetable entry; it is not a
                                      foreign key
  -----------------------------------------------------------------------

Existing attendance records were retained as regular, untimed and
unlinked records. No historical class times were invented.

Migration 003 also introduced validation rules and unique indexes. These
include:

-   `class_type` must be `regular` or `extra`.
-   Start and end times must either both be present or both be empty.
-   The end time must be later than the start time.
-   An extra class must have times.
-   A record linked to a timetable entry must have times.
-   Duplicate untimed records for the same user, subject and date are
    prevented.
-   Duplicate timed records with the same user, subject, date and start
    time are prevented.
-   A timetable entry cannot be linked to more than one attendance
    record for the same user and date.

Migration 003 deliberately retained the older `attendance_one_per_day`
constraint. Migration 004 removed that older restriction after the new
Attendance 2.0 implementation was deployed and checked.

## Migration 004 --- Remove the old one-record-per-day restriction

`004_attendance_remove_one_per_day.sql` removed the old
`attendance_one_per_day` constraint from `attendance_records`.

The migration includes a safety check for the three unique indexes
introduced by migration 003. It checks that the expected indexes exist
and have the expected definitions before dropping the old constraint.
The operation is performed in a transaction.

The migration:

-   Removes only the old `attendance_one_per_day` constraint.
-   Does not delete attendance records.
-   Does not add or remove attendance columns.
-   Does not change the other attendance constraints or indexes.
-   Does not change Row Level Security policies, grants or triggers.

### Resulting attendance behaviour

After migration 004:

-   A subject can have multiple class-period records on the same date.
-   A whole-day untimed record and timed records can coexist for the
    same subject and date.
-   A duplicate untimed record for the same subject and date is still
    prevented.
-   A duplicate timed record with the same subject, date and start time
    is still prevented.
-   The same timetable entry cannot be recorded twice for the same date.
-   The database does not check whether two different periods overlap in
    time.

There is no rollback script. Reintroducing the old one-record-per-day
restriction would fail if a subject already has multiple attendance
records on a date. Any future change must be handled through a new,
reviewed migration after considering the existing data.

## Verification record

Migration 004 was executed successfully on 30 November 2026. The checks
performed for the existing project confirmed that:

-   The old `attendance_one_per_day` constraint was absent.
-   The expected Attendance 2.0 constraints and indexes remained.
-   The attendance row count was unchanged by migration 004.
-   The four expected attendance Row Level Security policies remained in
    place.
-   Multiple periods for the same subject and date could be saved and
    displayed separately in the application.

These checks were performed on the StudySense project. They are not
instructions to execute the migrations again.

## Read-only checks

The following queries inspect the current database state. They do not
modify data or schema and may be run again in the Supabase SQL Editor if
verification is needed.

### Check attendance columns

``` sql
select column_name, data_type, is_nullable, column_default
from information_schema.columns
where table_schema = 'public'
  and table_name = 'attendance_records'
  and column_name in (
    'class_type',
    'start_time',
    'end_time',
    'timetable_entry_id'
  )
order by column_name;
```

### Check attendance constraints

``` sql
select conname
from pg_constraint
where conrelid = 'public.attendance_records'::regclass
order by conname;
```

The old `attendance_one_per_day` constraint should not appear.

### Check attendance indexes

``` sql
select indexname, indexdef
from pg_indexes
where schemaname = 'public'
  and tablename = 'attendance_records'
order by indexname;
```

The Attendance 2.0 unique indexes should remain present.

### Check attendance Row Level Security policies

``` sql
select policyname, cmd
from pg_policies
where schemaname = 'public'
  and tablename = 'attendance_records'
order by policyname;
```

The four expected policies for the user's own attendance records should
remain present.

### Check attendance row count

``` sql
select count(*) as total_rows
from public.attendance_records;
```

This query reports the current row count. Compare it with a previously
recorded count if checking whether a later operation changed the number
of records.

## Adding a future migration

For a future database change:

1.  Create a new SQL file using the next available number, for example
    `005_descriptive_change.sql`.
2.  Write and review the SQL carefully.
3.  Check how the change affects existing data, constraints, indexes and
    Row Level Security.
4.  Execute the migration once in the Supabase SQL Editor.
5.  Record its execution date and purpose in this README.
6.  Update `database/schema.sql` to reflect the resulting combined
    structure.

Do not rerun migrations 001--004 on the existing StudySense database.
