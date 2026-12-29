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

This endpoint returns provenance metadata for the current selection and does not
copy result text or save that selection on the thread. The source remains in the
existing Library. Home prompt wiring and a Library selector can consume these
references after the overlapping Home changes are reconciled; any use of the body
must go back through the existing authorized source resolution. File and document
references belong to the separate document API and should use that session's
native authorization and identifiers.
