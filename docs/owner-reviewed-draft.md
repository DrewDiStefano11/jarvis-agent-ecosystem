# Owner-operated draft delivery

The desktop helper supports one public repository, DrewDiStefano11/jarvis-agent-ecosystem,
and its existing signed-in owner. It uses the installed Git and GitHub CLI clients
on Windows. Keep the clients under Program Files, authenticate interactively
through the normal owner session and verify the account and its repository
access. Never configure these credentials in JARVIS, its guest or a development
worker. The application and its unattended publication service receive no new
permissions. No new App, collaborator, web hook or ruleset is needed for this
manual path.

Use only for owner-reviewed local commits from the current main tip. Review
the complete history and patch including intermediate blobs, author details,
test evidence and the Markdown body. The script restricts paths, file types,
history and size. It does not classify confidential text. Confirm that public
disclosure and zero-cost CI are authorized. Never run a helper from an
unreviewed checkout. Keep the trusted helper separate from generated code.

1. Recheck the live main SHA. Use a fresh codex/ branch name with lowercase
   letters, digits, underscores and dashes. Save the reviewed PR body as an
   ordinary local Markdown file.
2. Use the command below with the reviewed absolute paths and full SHAs.
   Offline mode reads Git objects from a temporary bare repository and prints
   the proposal hash. Remove --offline to check the live destination, owner,
   branch and exact proposal. Both previews are read-only.
3. Only the owner can add --publish in a real interactive console after explicit
   approval. The two prompts each require the displayed operation and digest.
   The first creates a branch with an empty expected old object ID. The second
   opens a draft. An existing ref cannot be advanced. If the response is lost,
   run the identical read-only preview first. Reconcile the branch and PR
   before any additional attempt. A changed base, branch, title, author or
   body requires a new review.
4. Run the preview again for CI and review observations at the selected head.
   Check the actual PR and required jobs independently. A base that moved,
   a missing or changed source ref, and a previously closed or merged PR
   are separate observations. Prefix siblings are separate refs. A deleted
   or reused source branch can still have a verified terminal PR. Look for
   `sourceBranch` equal to `absent`, `changed` or `exact`. Only an unambiguous
   matching head with the original author, repositories, base branch, title
   and marked body can be reported. A moved branch cannot be published.
   Reconcile the exact head before taking another action. Missing data, stale
   reviews and a clean status grant no authority. Resolve findings and review
   new changes under CONTRIBUTING.md. Only the owner can authorize integration.

```powershell
$selection = @(
  '--repository', $ReviewedCheckout, '--base', $BaseSha, '--head', $HeadSha,
  '--branch', $NewBranch, '--title', $ReviewedTitle, '--body', $BodyPath
)
& $Python -I -B $TrustedHelper @selection --offline
& $Python -I -B $TrustedHelper @selection
```

The independent review and acceptance obligations still apply. Neither this
manual action nor an iteration-only validation report satisfies the native
publication gate. A task can return its measured local review document without
GitHub access. Any subsequent publication requires a separately reviewed
commit on the owner path or the existing full native publication process.
Unattended merging and self-approval remain unavailable.
