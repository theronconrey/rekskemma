# Old schemas

The database schema as it was at two earlier versions. The tests load one,
apply the migrations in `schema/migrations/`, and check that the result is the
same as a new database. Do not edit these files: they are a record.

- `version-0.sql`: before any migration.
- `version-6.sql`: before administration became a group function (007) and the
  engineer's scope (008).
