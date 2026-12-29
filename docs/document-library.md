# Library documents

Open **Documents** in the Intelligence section of the local operator navigation.
The Documents view supports multi-file uploads, saved-file selection, passage
preview, retry, original downloads, deletion, and JSON export of analysis and
source passages. Pick a project to work only with its files. Personal workspace
files do not appear in project views. Choose a saved Home conversation to link selected files explicitly or when
asking a document question. The linked-files filter shows those files on
subsequent visits.

The accepted-output Library still displays reviewed task artifacts. Uploads
share the existing Alembic-managed application database and do not create tasks
or reviews. A file's original bytes are stored once by digest and document IDs
are scoped to the exact project selected at upload. The same name and bytes in
the same scope reuse the existing document. Deleting the last reference deletes
the original, its indexed passages and its conversation associations. Existing
SQLite backups may still contain previously saved documents. Document content
does not enter the personal memory store or the event stream.

## Attach documents from Home

Choose **Attach files**, drop files onto the Home composer, or use **Choose
from Library** to reuse an existing document. Select the document project
before adding files. Each question can use up to six documents from that
scope. Home displays upload progress, extraction status, and a retry control
when processing can be retried. Removing a chip detaches it from the draft.
For a saved conversation, **Save attachments** applies the changes without
sending a model request. The original remains available in Documents.

Ask a question after your attachments are ready. Home saves the successful
turn and its links together. Reopen the conversation to restore its links,
continue asking questions, or change the selection. Files uploaded before a
failed or cancelled answer remain in the Library. Use **Choose from Library**
to attach them again after reload. A partial extraction displays its limits
alongside the answer. If a required file is unavailable, Home asks you to
review the selection.

## Extraction limits

| Format | Extraction | Location |
| --- | --- | --- |
| PDF | Text layer. Empty or unreadable pages are reported. Encrypted PDFs are rejected. | Page |
| DOCX | Body paragraphs, heading sections and table text. | Section |
| XLSX | Worksheet cells as stored, including formula text. | Worksheet and cell range |
| CSV | UTF-8, comma-delimited, quoted fields supported. | Record and column range |
| TXT | UTF-8 with optional BOM. | Text passage |
| Markdown | UTF-8, grouped by ATX headings. | Section |
| JSON | UTF-8 JSON parsed into normalized text. | JSON passage |

OCR, password entry, legacy Office formats, spreadsheet calculation, PDF
attachments, and visual fidelity for Word or spreadsheets are outside the
supported extraction. Macros and binary Office objects cause a processing
error. External links and embedded content are never opened. Preview and answer
text render as inert text. Downloaded originals are forced attachments.

Uploads are limited to 12 MiB per file, 250 stored document references and a
128 MiB total reference-byte budget. The parser enforces 24 MiB expanded Office
packages, up to 150 PDF pages, 24 worksheets, 1,500 records per sheet or CSV,
80 columns, 300 passages and 180,000 extracted characters. The request admits
up to two active parsers. Processing is explicitly requested after a durable
upload and runs in a short-lived fixed parser process with a 20-second
deadline. Linux applies an address-space limit and Windows uses a memory-limited Job Object. If the application
stops mid-parse, the processing claim expires after 35 seconds and the file
becomes retryable. A late result cannot replace a newer claim or restore a
deleted file.

## Questions and citations

**Find passages** ranks text matches locally without a model. **Ask local
model** uses the same configured and installed loopback Ollama provider as
Home, with its capacity and emergency-stop checks. The question can include up
to six files from one scope. The service allocates its bounded evidence budget
across those files and reports the passage count used for each file when
passages were omitted. A model-assisted question fails explicitly if the budget
includes no passages from any selected file. Check claims against the cited
source excerpts. Formula text is not evaluated, and sampled evidence cannot
establish a whole-workbook total.

The service keeps the current question intact and can use a bounded portion of
the previous question when the same documents supported that turn. It ranks
passages from the existing extraction, deduplicates repeated text within
each file, and allocates up to 12 passages across the selection. The serialized
sources are limited to 12,000 UTF-8 bytes. The full system and user message
content is limited to 27,000 UTF-8 bytes. A warning reports omitted passages
and partial extraction. Narrow questions work best on long documents. The
document turn uses its own evidence budget within the existing local
admission path. Personal memory, accepted work, and research sources do not
enter document requests.

The model receives untrusted passages as reference data with no tools. Home
and Library both require the configured, installed loopback Ollama model.
Home verifies selected sources before inference and again before committing
the answer. Incomplete replies and invalid citation indexes fail explicitly.
The exact model is displayed with the reply. Each cited passage is expandable
in Home, and its link opens the corresponding location in Documents. Page,
heading, worksheet and cell or row metadata come from the stored extraction.
Answers distinguish available source evidence from model interpretation, and
the excerpts let the operator verify each claim.

Home stores versioned answer blocks and passage identifiers in the existing
conversation turn store. An older build omits those grounded turns. The
original and passages remain in the Library, with no duplicate extraction or
new migration. If any source file becomes unlinked, deleted, or inaccessible
in its project, reopening the conversation suppresses the corresponding
grounded answer. Document answers never enter ordinary chat history prompts
or the explicit one-message hosted route.

## Schema and rollback

Upgrade through Alembic to `20261229_document_library`, which follows
`20261229_personal_memory`. Back up the SQLite database using the existing
runbook before the upgrade. To roll back the document schema while preserving
personal memory, download any originals and export any analysis you want to keep,
remove the document records, then downgrade to `20261229_personal_memory`. The migration refuses a
downgrade while documents exist. Test migration and rollback using a disposable
copy. Windows acceptance should include a real browser upload, interrupted
processing and retry, multi-page PDF and multi-sheet Excel passages, and a
local Ollama answer with working citation navigation. Confirm the local UI
origin before testing and use synthetic documents.

## Permanent-host acceptance

Use the supported local operator origin and an installed Ollama model with
local-only inference and cloud forwarding disabled.

1. Attach a synthetic text-layer PDF and an XLSX workbook in Home. Verify
   upload and processing status. Drop a third file and remove it before sending.
2. Ask for a comparison, open one page citation and one worksheet citation,
   and verify the answer against the extracted text and cell ranges.
3. Ask a follow-up, reload the browser, and reopen the thread. Confirm that
   the same files and citations return. Repeat after a controlled API restart.
4. Attach an existing Library file, save the attachments without sending,
   remove it, and verify that its original stays in the Library. Delete a
   synthetic source in Documents and verify that its old answer and excerpts
   are withheld in Home. Check that a project move blocks out-of-scope files.
5. Retry an intentionally failed extraction, cancel one running answer, and
   test with Ollama unavailable. Check the local provider and runtime logs for
   the exact model, cancellation, and zero hosted requests.

For the isolated Chromium fixture, run `node e2e/home-documents.mjs` from
`apps/web` with Playwright Chromium installed. Set `JARVIS_CHROMIUM` to a
compatible installed Chromium executable if needed. The fixture starts the
real API and dashboard on loopback, uses a fresh migrated database, and
intercepts Ollama HTTP requests. It does not establish real model quality.
