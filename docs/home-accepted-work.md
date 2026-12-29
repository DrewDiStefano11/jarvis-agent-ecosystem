# Accepted-work references for Home

The local dashboard API can resolve selected accepted work against a saved
conversation. Call `POST /api/personal-memory/conversations/{id}/accepted-work`
with up to four distinct `artifactIds` from the existing result Library. Use the
configured local browser Origin and the established result reviewer header.

The result carries the artifact, source task, review, execution, and result
digest. The existing result-review service checks current task read permission,
the acceptance receipt, stored output integrity, and project match. The server
uses the conversation's saved project. Unscoped conversations can reference
only unscoped work. Acceptance records the review decision. It does not verify
every claim in the work.

This endpoint previews provenance for the requested IDs. The source remains in
the existing Library. File and document references use the separate document
API and its native authorization and identifiers.

## Saved selections and local questions

Open **Accepted work** in a saved Home conversation. Choose up to four Library
results from its project and save the selection. A workspace-scoped
conversation can use workspace-scoped results. The selection belongs to the
conversation and result reader. It stores artifact, task, review and execution
identifiers and the accepted result hash. Result bodies remain in the Library.

The existing POST endpoint continues to resolve proposed IDs. GET reads the
saved selection, PUT replaces it, and PUT with an empty artifact list clears
it. All three use the existing local Origin and result-reader header. Reads and
questions resolve the saved provenance again using the current task permission,
acceptance receipt, content hash and project. If a selection has become
unavailable or the conversation has moved to another project, clear it and
select currently accessible work.

**Ask about saved selection** sends the exact selected IDs and question to
the scoped answer endpoint. The configured installed loopback model receives
the result data and provenance as untrusted references. The serialized
question, sources and system instruction share a 10,000-byte UTF-8 input budget.
Choose fewer results or smaller results when a selection exceeds that budget.
The request uses existing local inference admission and emergency stop checks.
Current permissions and provenance are checked again before returning the
answer. The Home panel retains drafts and in-flight questions during a workspace
refresh for the same reader. It checks the saved references again before showing
the answer or allowing edits. Unavailable references clear the answer. Switching
conversations or losing the current reader closes the panel. Ordinary
conversation history and qualified hosted chat use their existing separate paths.

Migration \`20261229_home_accepted_work\` adds the selection table. Clear saved
selections before downgrading. If the document library migration is integrated
first, reparent this revision to it and revalidate the resulting single-head
migration graph before integrating this follow-up.
