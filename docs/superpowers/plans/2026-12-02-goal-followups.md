# Linked goal follow-ups implementation plan

Goal: continue saved Home work through the existing native planning and review flow, preserving immutable earlier work and exact retries.

Design: each follow-up is a fresh goal, conversation intake record and task, with a nullable `continuedFromGoalId` link. Retain the existing one-goal/one-planning-admission schema. Traverse at most eight parent requests; preserve older originals and disclose bounded history. Historical requests are `task_request` context, current input remains explicit operator input, and model outputs are not automatically recalled. Context assembly still enforces provenance, injection screening and token limits. Follow-ups never inherit planning authority. The local-only goals boundary remains authoritative; remote control is unchanged.

Implementation uses FastAPI, SQLAlchemy/Alembic and React shared state. No new dependencies or execution engine. Campaign authorization delegates ordinary design decisions and asks implementation to continue without additional instructions.

- [x] Add regression tests for history, restart, exact replay, parent mismatch, missing parents and bounds in existing intake tests.
- [x] Extend optional contracts and goal persistence; preserve legacy serialization; add nullable self-reference without rebuilding tables with live foreign keys.
- [x] Feed prior requests into native planning context with hashes and historical trust classification.
- [x] Freeze parent with browser retry state and connect Home follow-up composer/history links.
- [ ] Validate native fixture execution and independent review, populated upgrade/downgrade safety and browser acceptance.
- [ ] Run backend Ruff/pytest and frontend typecheck/ESLint/Vitest/build before commit; inspect publication CI at checkpoints.

Review focus: no parent mutation; no consent inheritance; reload never changes parent/key/body; optional historical context cannot displace current operator instructions; migrations preserve prior admissions; old response envelopes remain compatible. Full clarification/resumption, in-place goal revisions and live model quality are outside this slice.
