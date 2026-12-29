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

The service separates operator questions from untrusted sources and provides no
tools to the model. It validates the model's numbered source references before
returning an answer. Selecting a citation opens the saved passage. Answers live
in the Documents view and can be exported as JSON. The association stores document
IDs only. Sending attachments in Home's conversation composer and showing
document answers in its turn history depend on coordination with the pending
Home and conversation changes.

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
