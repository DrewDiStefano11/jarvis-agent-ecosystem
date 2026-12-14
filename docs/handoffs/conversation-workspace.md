# Jarvis UX and conversational autonomy

## 2026-12-14 · Campaign Ledger (`codex/conversation-workspace`)

- **Branch**: `codex/conversation-workspace` (branched from verified `origin/main` `d7e1fe1` / PR #198)
- **Isolated checkout**: `.campaign-work/ux14` (original checkout untouched)
- **Draft PR**: [#199](https://github.com/DrewDiStefano11/jarvis-agent-ecosystem/pull/199) (do NOT auto-merge)
- **Commits on branch**:
  1. `070ccec` — Recover and verify Codex conversation workspace baseline
  2. `9ac0cc3` — Overhaul design system, navigation shell, and global command launcher
  3. `fbfb060` — Redesign Home into ChatGPT-style conversational workspace
  4. `e547712` — Add Memory knowledge graph, Projects roadmap, Tasks Kanban, Inbox briefing, and showcase data
  5. *(pending final commit)* — Fix CI browser smoke compatibility (`client.ts`, `Home.tsx`, `JarvisCommand.tsx`), update campaign ledger

## Completed Milestones

1. **Recovered Codex Baseline (Phase 0 & 1)**:
   - Recovered `.campaign-work/ux14`, moved ad-hoc verification scripts out of checkout, verified frontend & backend goal intake/planning tests, and opened Draft PR #199.
2. **Design System & Shell Overhaul (Phase 2)**:
   - Added `lucide-react` icons (`NavIcon.tsx`), unified obsidian-dark + violet design tokens (`design-system.css`), reorganized sidebar navigation into **Workspace**, **Intelligence**, and **Infrastructure** (`ShellNavigation.tsx`), added `/memory` route (`App.tsx`), and added a floating `Ask Jarvis` conversational command button on non-Home routes (`JarvisCommand.tsx`, `command.css`).
3. **ChatGPT/Claude-Style Conversational Home (Phase 3)**:
   - Redesigned `Home.tsx`, `GoalComposer.tsx`, and `home.css` with a collapsible left conversation history rail, topic/project badges, centered conversation stream, real 4-stage execution stepper, inline pending approval notices, safe bounded text/code file attachments (treated as untrusted reference text), collapsible bounded planning controls, and a split-pane Output Inspector.
4. **Dedicated Memory Visualization & Page Redesigns (Phase 4 & 5)**:
   - Built `/memory` (`Memory.tsx`, `memory.css`, `tests/memory.test.tsx`) with interactive pan/zoom SVG Knowledge Graph, Hierarchy browser, Timeline & category distribution, search/category filters, and Node Inspector with explicit integration boundary for future memory backends.
   - Upgraded `Projects.tsx` with a Linear-inspired Roadmap view (Confirmed Completed / Active & Queued / Blockers & Review) and per-project Priority Policy Preference (`localStorage`, explicitly labeled as policy preference only).
   - Added List / Kanban layout toggle to `TaskIndex.tsx` (`task-index.css`) and a native Daily Briefing summary card to `Inbox.tsx` (`results.css`).
   - Aligned `system-health.css` and `providers.css` to shared obsidian/violet tokens and enriched `showcase.ts` with clearly labeled demonstration data across multiple projects and workflows.

## Verified Evidence (Current Session)

- **Frontend (`apps/web`)**: `pnpm typecheck`, `pnpm lint`, `pnpm test` (45 files, 296 tests passed), `pnpm build`, and `pnpm build:showcase` passed.
- **Backend (`apps/api`)**: `ruff check apps/api` passed; `pytest apps/api/tests/test_goal_intake.py apps/api/tests/test_goal_planning.py` passed (36 tests). Full `pytest apps/api/tests` deferred to GitHub Actions CI (`backend-tests-*` jobs).
- **Browser & Integration Smokes**:
  - `python scripts/smoke-local-planning.py` (default submission contract): passed.
  - `JARVIS_SMOKE_HOME=true python scripts/smoke-local-planning.py` (Home intake, bounded planning, Inbox review, Library artifact hash, reload/restart): passed.
  - `JARVIS_SMOKE_BROWSER=true python scripts/smoke-local-planning.py` (golden path, correction, lost acknowledgement, Office camera/regions, mobile): passed.
- **Playwright Visual Verification**:
  - Inspected `1280×800`, `1440×900`, and `1920×1080` across Home, Projects, Memory, Tasks, and `1440×900` across Agents, Inbox, System, AI providers, Overview, Library, Activity, Business Lab (`0` page/console errors, `0` horizontal overflows).
  - Caught and fixed two visual defects via screenshot inspection: `.jarvis-floating-ask` topbar `backdrop-filter` containing block and Memory graph node label spacing.

## Vercel Preview Status

- **Remote Vercel deployment**: Blocked locally because `vercel` CLI is unauthenticated (`Logged out`) and no Vercel GitHub bot preview comment appeared on PR #199. Production alias was never modified.
- **Reproducible local read-only preview**:
  ```powershell
  pnpm --dir apps/web install --frozen-lockfile
  pnpm --dir apps/web build:showcase
  pnpm --dir apps/web preview
  ```

## Next Continuation Priorities

1. **Conversational Autonomy Pipeline**: Extend backend conversational routing beyond read-only status queries (`workspaceQuestions.ts`) with persisted multi-turn assistant messages, native scheduling intent hooks, and bounded standing authorization UI.
2. **Remaining Page Deepening**: Upgrade `Agents`, `Models` (Resources), `System`, `Audit` (Evolution), `BusinessLab`, and `Dashboard` (Analytics) with richer tables, timelines, and interactive visualizations while preserving all existing contracts.
3. **Vercel Preview**: Authenticate Vercel CLI (`vercel login`) or link the GitHub PR preview integration on `drew-d611/jarvis-agent-ecosystem` to publish a live remote preview URL for `codex/conversation-workspace`.
4. **Out of Scope (Preserve Compatibility)**: Virtual Office redesign, permanent-host activation, Hyper-V deployment, production credentials, advanced memory engine/vector DB, voice interaction, and paid inference providers.
