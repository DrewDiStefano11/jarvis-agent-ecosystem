# Personal memory

Open **Intelligence → Personal memory** in the local dashboard. Saved memories live
in the same migrated workspace database as Home conversations. Preferences, facts,
saved instructions, and project notes are managed from this panel. A project note
requires a project identifier selected from the task workspace.

In Home, choose **Save as memory** on a saved user message. The editor can prefill
a first-person preference, a fact stated by the user, or an explicit “remember”
request. Review the excerpt, category, topic, and expiration before saving. The
record links to the exact source turn and inherits its conversation's saved
project. You can inspect, search, correct, or delete it in Personal memory.

Search accepts up to eight distinct keyword terms and returns at most 50 memories.
It ranks matching terms first and uses update time to break ties. Filter by project,
category, source, status, or update date. Workspace-only filtering excludes project
memories. Conversation search looks through completed Home exchanges, including
exchanges older than the thread's display window, and returns one excerpt per
matching conversation. Conversation search uses Unicode normalization and case
folding for both the query and saved text. Open results with the existing Home conversation viewer.
Use **Project and summary** on a conversation result to associate it with a
workspace project. The same card can save, refresh, and delete an extractive
summary. It keeps up to six recent completed exchanges with separate user and
assistant excerpts, capped at 120 characters each, and indicates when new turns
have arrived. Saving excerpts does not call a model. A conversation with linked memories retains their scope until the
operator deletes the citing memories.

Memory text is case-folded and whitespace-normalized for duplicate detection within
each project and category. An optional topic identifies a single fact, preference,
or instruction within that same scope. A second value for that topic prompts the
operator to correct the existing record. **Save correction** retains the previous
version in **Corrected records**. **Delete memory** erases the selected version's
content and source association. Each earlier corrected version is a separate
record and can also be deleted. Expired records are excluded from search and
retrieval. Expiration timestamps are stored in UTC. Edits, approvals, and deletions require the record's current revision.

The API keeps user-provided, inferred, and model-generated provenance distinct.
Inferred and model-generated suggestions require a completed source turn from the
same scope and explicit approval before they can enter recall. The Suggestions
filter surfaces submitted suggestions for review. Suggestions are submitted
explicitly through the API.

The `/api/personal-memory` endpoints use the existing response envelope and require
the configured browser Origin on a direct loopback request. Search terms are sent
in request bodies to keep them out of request URLs. The recall repository selects
bounded, relevant text from the current project plus workspace-wide records.
Workspace recall defaults to off, and a conversation can independently opt out.
Within a project, a current record takes precedence over a workspace record with
the same category and normalized topic. Expiring or deleting the project record
makes the workspace default eligible again.
The **Preview memory for a message** control shows manual matches and their source
labels without invoking a model. In a saved Home thread, **Conversation memory**
opens the project, recall and summary controls. [Automatic local recall](home-memory-context.md)
excludes saved instructions and budgets the redacted JSON in UTF-8 so oversized
records leave room for later matches. Hosted requests bypass automatic recall.


Migration `20261229_personal_memory` adds memory records and scope controls. It
preserves existing conversation and goal data. Downgrading an unused schema removes
its tables. A downgrade with stored personal-memory data or enabled recall stops
before removing tables. On the host, check schema health after upgrading and verify
the local dashboard can create, find, correct, and delete a disposable memory.
