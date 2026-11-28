
# Database Migrations

This folder contains the numbered SQL migration files used to create and update the StudySense database.

Migrations must be executed in numerical order.

## Migration Execution Log

| Migration | Description | Executed |
|---|---|---|
| `001_core_tables.sql` | Creates the core database tables and relationships | Yes (date not recorded) |
| `002_rls_policies.sql` | Creates Row Level Security policies | Yes (date not recorded) |

Both migrations have already been executed successfully in the StudySense Supabase project.

Do not execute them again on the existing project.

## Migration Rules

1. Always execute migrations in numerical order.
2. Execute each migration only once per database.
3. Never edit a migration file after it has been executed.
4. For database structure or policy changes, create a new numbered migration.
5. Update this README whenever a migration is added or executed.
6. Keep `database/schema.sql` updated as a reference snapshot of the combined database structure.

## Adding a New Migration

For a future database change:

1. Create a new SQL file using the next available number.
2. Give it a descriptive name.

For example:

`003_add_new_feature.sql`

3. Write the required SQL statements.
4. Review the SQL before execution.
5. Execute it in the Supabase SQL Editor.
6. Update the execution log in this README.
7. Update `database/schema.sql` to reflect the new combined database structure.

## Important: schema.sql

`database/schema.sql` is a reference snapshot only.

**DO NOT EXECUTE IT.**

It represents the combined database structure after the numbered migrations. It is maintained for reference and review.

For database setup, always use the numbered migration files in this folder.
