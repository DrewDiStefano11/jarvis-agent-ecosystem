# Home public research workflow

Home's **Research draft** mode saves a question for explicit review, including
when bounded planning consent is active. It uses existing goal intake and retry
semantics. Originating a draft makes no provider request and does not imply
approval. Ordinary Home conversation, workspace lookup and the independent
document attachment flow retain their paths.

The backend workflow can be exercised with injected providers in an isolated
runtime. These interfaces are separate from chat, document attachment, and
GitHub repository research.

| Stage | Inputs and effects |
| --- | --- |
| Discovery | An approved explicit public query is passed to the existing search adapter and budget. Normalized leads remain untrusted. Discovery does not open links or grant retrieval authority. |
| Retrieval | An independently approved selection binds up to three exact URLs and request identities to one native task and run. Each source is checked against its actual receipt and bytes. A bounded access failure can leave the result partial. Scope, policy and authority errors stop the operation. |
| Local answer | The existing router verifies the named loopback Ollama model is installed locally immediately before dispatch and allows one model request without fallback. The model sees the explicit question and a bounded set of untrusted passages. It selects indexes, and the server renders the corresponding literal excerpts, URL, retrieval time, passage number and digest. Invalid selections and absent evidence never become factual answers. |
| Library handoff | The reviewable projection includes retrieval status and cited source excerpts. It uses the existing planning result format with operator review required. Only the normal native result review can accept it into Library. The workflow has no independent save or acceptance action. |

There is no production dispatch binding in this branch. The workflow callbacks
are an internal boundary for the native controller. In production they must
resolve approval from the authorized durable run, verify the exact query or
source selection, check stop state and the current lease, account for the
effect before dispatch, and preserve checkpoint and audit/outbox semantics.
The transport must separately implement and verify the existing pinning
contract. The callers in this branch are isolated tests. Library acceptance is
exercised through the existing authenticated review and artifact routes with a
fixture worker and disposable database.

The selector considers only the first four passages from each retrieved source
and skips passages flagged as sensitive. Its result reports this sampling bound
separately from extraction truncation. A valid empty selection means there was
insufficient evidence. A malformed model response produces a model failure.
Before live dispatch, the native controller must bind the separately approved
public question without appended attachment text and revalidate any reloaded
outcome against the original source receipts and bytes.

## Coordination

This branch is based on #309 and does not modify its adapters. It does not
require #308 for draft admission or the offline workflow. The independent Home
conversation guard in #308 still handles ordinary web requests. The direct
document attachment owner retains document references, local document answers
and attachment controls. This workflow has no access to attachments, saved
conversation, memory, or workspace search.

Existing research permissions for GitHub repository metadata do not authorize
general web search or page retrieval. Activation remains a separate owner
decision and is independent of initial deployment. See the
[public research adapter boundaries](public-research-adapters.md).
