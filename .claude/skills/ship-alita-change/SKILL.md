---
name: ship-alita-change
description: End-to-end flow for building and shipping a change to Alita, from understanding the product need to a reviewed pull request with honest notes on what was and was not verified. Use when asked to build a feature or fix in this repo.
---

# Ship a change to Alita

1. **Understand the need.** Read `PRODUCT.md` and the README sections
   "What works today" and "Not production-ready yet". For a product
   question, ask the `alita-domain-expert` agent who the change helps and
   what the smallest useful version is.
2. **Find the pattern.** Look for an existing router, page and test that do
   something similar and follow them (permissions, tenant scoping, audit,
   serializers, page styles).
3. **Build it on a branch** named `feat/<topic>` or `fix/<topic>`.
   - New table or tenant reference: follow the `add-tenant-table` skill.
   - New migration: next number, one head.
   - Write tests that fail without the change; break the code once to prove
     it.
4. **Check it** with the `alita-checks` skill, including the PostgreSQL
   tests when data or tenancy changed.
5. **Review it.** Ask `tenancy-security-reviewer` to review the diff, and
   `migration-reviewer` when a migration changed. Fix blockers.
6. **Update docs:** README (what works, what is not production-ready),
   `PRODUCT.md` if priorities moved, the relevant `docs/` file, an ADR for a
   lasting design choice.
7. **Open the pull request** with: Before, After, How, Checked, and what
   was not verified (for example a real browser, a real Google or Microsoft
   account, a GPU speech model). Keep commits free of secrets; a scanner
   runs on every pull request.

Never claim a check you did not run. Never merge with failing CI.
