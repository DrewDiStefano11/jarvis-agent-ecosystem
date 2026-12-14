# Jarvis UX and conversational autonomy

## 2026-12-14 · Conversation workspace

Branch `codex/conversation-workspace` from verified GitHub main `d7e1fe19` (PR #198, successful main workflow). The original checkout had unrelated staged files. Continue in the isolated clone at `.campaign-work/ux14` or fetch this branch. No merge or production activation.

- The shell keeps the existing routes and emergency stop, with tighter desktop navigation and route titles. Ctrl+K searches projects and the latest 30 conversations in addition to existing records.
- Home uses Automatic or Draft only. A narrow set of status questions reads shared records directly. These ephemeral answers do not call a model or create a task. Other submissions retain the existing draft or explicitly consented bounded planning path. A queued task record can be a draft. No workspace execution is implied.
- Projects groups loaded records by exact task project ID. Follow-up intake inherits the original task project. A conflict fails before planning capture. An optional project ID is part of the request fingerprint. No new database, scheduler, authorization, or model provider.
- A synthetic read-only build uses sample records, no event socket, and no remote entry. In apps/web run `pnpm install --frozen-lockfile`, `pnpm build:showcase`, then `pnpm preview`. This is for inspection only. Some advanced pages require live services.

## Evidence

- Recovered isolated clone at `.campaign-work/ux14` on branch `codex/conversation-workspace` (from `origin/main` `d7e1fe1`).
- Verified baseline before UI/UX redesign:
  - `apps/web`: `pnpm typecheck` passed, `pnpm lint` passed, `pnpm test` passed (44 test files, 295 tests), `pnpm build` passed, `pnpm build:showcase` passed.
  - `apps/api`: `ruff check apps/api` passed; focused `pytest apps/api/tests/test_goal_intake.py apps/api/tests/test_goal_planning.py` passed (36 tests). Full backend pytest still pending for final milestone validation.
- Prior Codex baseline notes: Playwright checks used loopback API + isolated SQLite with disabled live inference; ad-hoc local verification scripts moved out of checkout to session scratch.

## Current work and continuation

Finish rendering saved output and verify the final build and preview. No published PR or preview recorded yet. Next extend conversational routing beyond read-only status queries, with persisted lightweight conversation turns, explicit capability limits, categorized history and native scheduling integration. Follow with project roadmaps, richer Activity, Agents, Resources, System, Inbox, Library, analytics, evolution, Memory and Business. Attachments, syntax highlighting, standing authorization beyond native consent and scheduling remain outstanding. Preserve default-off execution and existing approval gates. Office, host activation, voice and new providers are out of scope.
