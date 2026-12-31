# Owner draft delivery

The protected review document is the local result of the supervised trial. It identifies the reviewed file, source hashes and native validation evidence. The trial leaves it under review. Publishing it is a separate owner decision through the normal [repository contribution process](../CONTRIBUTING.md).

1. Read the protected review as data. Verify its digest, the exact source change and the test and stop evidence. Confirm the file is suitable for public disclosure.
2. On a clean, owner-controlled feature branch based on the current main SHA, apply only the reviewed bytes. Add the new test to its appropriate CI shard. Review the entire diff, commit history and repository scope. Test and obtain explicit approval for the exact commit and branch.
3. Use the owner's ordinary authenticated Git and GitHub workflow to push the approved feature branch and open a draft. Keep GitHub credentials outside JARVIS and the guest. Read the actual source and target revisions before and immediately after creating the draft. If either changed, stop and reconcile the PR before taking further action.
4. Record the exact PR head and intended candidate tree in the review record. Observe required hosted checks and discussions. Obtain fresh review after any relevant revision changes. Merge and deployment remain separately authorized under the existing contribution rules.

This procedure uses the repository's current protections and owner account. The supervised process, worker and guest have no derived publication permission.
