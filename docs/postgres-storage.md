# AKSI PostgreSQL storage configuration

The backend can use PostgreSQL for its current persistent stores by setting
`AKSI_DATABASE_URL` (preferred) or `DATABASE_URL` to a PostgreSQL connection
URI. Installations without either variable continue to use their existing
SQLite paths, which keeps isolated local tests and development workflows intact.

The shared adapter currently covers:

- accounts, password hashes, agents, and hashed authentication sessions
  (`app/db_sqlite.py`);
- owner-scoped world projects and immutable project versions
  (`app/world_store.py`, through the account connection helper);
- task records (`app/task_store.py`);
- session-scoped dialogue memory (`app/core/memory.py`);
- admin user listing and blocking (`app/api/admin.py`).

The adapter preserves the existing qmark SQL interface and SQLite-style row
access used by the application. PostgreSQL-specific DDL compatibility is kept
narrow and covered by the PostgreSQL CI integration test.

## Important migration boundary

Setting the environment variable changes the selected database; it does not
copy existing SQLite records. Before production cutover:

1. Take and verify separate backups of the auth/world SQLite file, task
   SQLite file, and dialogue-memory SQLite file.
2. Provision PostgreSQL and configure its connection URI as a deployment
   secret. Do not commit credentials.
3. Run the PostgreSQL integration test and the full CI suite.
4. Import validated backups with an explicit, repeatable migration utility.
5. Verify user counts, session policy, project/version counts, task ownership,
   and memory-session counts before switching traffic.
6. Keep the original SQLite backups read-only until rollback is no longer
   required.

No automatic production migration or data deletion is performed by this
adapter. The existing Render Free service remains on its current configuration
until a database is provisioned and the migration is separately approved.
