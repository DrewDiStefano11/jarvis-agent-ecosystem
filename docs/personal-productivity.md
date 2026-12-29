# Personal productivity

## Capability and ownership

| Area | Existing capability | Integration in Inbox |
| --- | --- | --- |
| Tasks and projects | Durable native tasks with priority, status and project association. Projects are grouped by native task project ID. | Project briefing and optional reminder links to existing tasks or projects. |
| Reviews, approvals and results | Native authorization queue, results awaiting review, and permission-scoped accepted Library results. | Deterministic briefing with links to the original records. |
| Inbox, notifications and activity | Inbox triage, persisted notifications and read status, append-only audit and event history. | Recorded notifications with read controls and optional grouping of identical informational records. |
| Scheduler and deadlines | Scheduled improvement and publication services own their execution policies. The runtime deadline is internal to a run. | Personal reminders are an in-app view of durable due times. |
| Settings and health | Local display preferences and existing system health and emergency-stop state. | Local activity display preferences and preserved important alerts. |
| Conversational memory and saved summaries | Local personal memory and conversation scope controls are maintained in their own workstream. | Briefing uses workspace records available to the current dashboard session. |
| Follow-up | Goal follow-ups already have a native flow. | An explicit follow-up reminder can link to an existing task. |

Initial validation used main at `5fc11494`. Open work reviewed included #293 (Library and migration), #294 and #302 (Home recall), #297 (CI), #298–299 (results and planning), and #300–301 (layout). Final validation used main at `52fc363d`, including the CI registration updates from #297. The reminder migration appends to the personal memory head on this baseline. The planned order is #293 (Library documents), then #304 (Home accepted work), then #306 (Inbox reminders). Wait for each predecessor to merge before reconciling the next migration parent and advertised revision. Verify one head and rerun migration tests, required CI, and exact-head review.

## Reminders

Open **Inbox → Reminders**. Enter a wall-clock date, an IANA time zone, and an optional task or existing project. UTC due time, original wall time, time zone, recurrence, snooze and completion state are saved in the workspace database. A title-only edit preserves the current due time. Changing the schedule reschedules the occurrence and clears snooze. Use the history toggle to inspect completed, dismissed and cancelled entries. If the browser cannot display a saved time zone, Inbox labels the stored instant in UTC. Edit the reminder to choose a supported zone.

Daily and weekly reminders repeat at the original local wall time. A nonexistent local time shifts forward by the DST gap for that occurrence. An ambiguous fall-back time uses the first occurrence. Completing or dismissing a recurring item advances to the first scheduled occurrence after both its current due time and the server time. After downtime, Inbox shows one overdue occurrence. Resolving it skips elapsed occurrences. Pausing hides the occurrence from active due counts and resuming restores its saved due time. Snooze postpones attention while retaining the original due time.

The Inbox refreshes reminders when opened, when focused and every 30 seconds while visible. Repeated reads return the same occurrence until an explicit change. Reminder state belongs to the existing single local operator origin. There is no background delivery, model use or task admission. The same reminders reappear after restart. Data is independent of simulator reset and restricted to the local operator API boundary used by Home.

## Briefing and activity

Open **Inbox → Briefing** for current overdue and upcoming reminders, pending approvals, blocked or failed tasks, open work and results awaiting review. Choose today, yesterday or the last seven calendar days for completions and accepted results. The period uses the browser time zone. Project filtering uses existing project IDs. Review availability follows the existing result reviewer grant. Briefing uses persisted workspace records and excludes built-in simulator tasks outside showcase mode. Calendar and email are outside its sources.

The **Activity** view uses existing notification records. Identical informational records can be expanded individually, including their read state and linked task. Project and unread filters and informational visibility apply to informational and completed activity. Warnings, errors and emergency stop remain visible. Marking a record read updates acknowledgment state.

## Migration and host acceptance

Alembic upgrades preserve existing tasks, reviews and notifications. Downgrading past the reminder migration drops reminder records. Export any needed reminder information before a downgrade.

After an approved host deployment, verify a reminder becomes due in the configured local zone, survives a process restart, and can be snoozed or resolved. Compare the briefing and project filter against current task, approval and Library records. Check that informational preferences persist in the operator browser and mandatory alerts remain visible.
