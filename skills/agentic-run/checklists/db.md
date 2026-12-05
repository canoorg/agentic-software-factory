# Database (schema, migrations, queries)

Read on top of the checklist of the repo when the diff changes a migration or a query.

- Migrations only run forward and do not break running versions.
- Database access without N+1.
- A column or a table is removed only after no running version reads it any more: add, copy, switch and drop go into separate releases (expand and contract).
- A merged migration is never edited; a fix is a new migration, and the checksums of the old ones stay.
- What the domain demands is a constraint in the schema (not null, foreign key, unique), not only a check in the code.
- Every new query path has its index; a change that locks a large table for long (an index built without `CONCURRENTLY`, a rewrite of the table) is named in the result.
- The role of the application cannot change the schema; migrations run under a role of their own.
- **Evidence.** Every migration is tested against the real database engine (Testcontainers), from an empty schema and from the last released one, before stopping (skill `agentic-verification-before-completion`).
