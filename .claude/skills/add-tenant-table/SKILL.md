---
name: add-tenant-table
description: Checklist for adding a new institution-owned table or a new reference between tenant tables in Alita, covering the model, composite tenant foreign keys, the migration, row-level security, grants and tests. Use whenever a change adds a table with institution_id or a foreign key between tenant tables.
---

# Add a tenant table

Every row that belongs to an institution must be impossible to read or link
from another institution, both in application code and in the database.

1. **Model** (`apps/api/src/alita/models.py`): add `institution_id`
   (non-null, foreign key to `institutions.id`, indexed). Add a unique
   constraint on `(institution_id, id)` if other tables will reference this
   one, named `uq_<table>_tenant_id`.
2. **References to other tenant tables:** use a composite foreign key
   `(institution_id, <x>_id)` to `(<x table>.institution_id, <x table>.id)`,
   named `fk_<child>_<column>_tenant`, and add
   `("<child>", "<column>", "<parent>")` to `TENANT_REFERENCES`. Decide ON
   DELETE explicitly: PostgreSQL checks a composite key without an ON DELETE
   action before a single-column cascade runs, so a delete that works on
   SQLite can fail on PostgreSQL.
3. **Migration** (`apps/api/alembic/versions/NNNN_<name>.py`): next number,
   `down_revision` set to the current head. Create the table, then in the
   same migration:
   - `ALTER TABLE <t> ENABLE ROW LEVEL SECURITY` and a `tenant_isolation`
     policy matching `institution_id` to
     `NULLIF(current_setting('app.institution_id', true), '')::uuid`, for
     USING and WITH CHECK.
   - Grants to `alita_app`: only what the API needs. Append-only evidence
     gets SELECT and INSERT only.
   - A downgrade that drops policies and grants before the table.
4. **Row-level security list:** add the table to `rls.TENANT_TABLES`.
5. **Append-only?** If rows are evidence (decisions, transcripts, audit),
   add the `alita_append_only` trigger like the existing evidence tables.
6. **Code:** every query filters by the principal's `institution_id`; URL
   IDs from another institution return 404. Background jobs bind the job's
   institution with `rls.scope_to_institution` before touching rows.
7. **Tests:**
   - `tests/test_tenancy.py` and `tests/test_rls.py` guard tests pass.
   - A cross-tenant test for each new endpoint (another institution gets
     404 or an empty list).
   - Run the PostgreSQL-only tests from the `alita-checks` skill.
8. **Docs:** add the table to `docs/database/database-design.md`.
