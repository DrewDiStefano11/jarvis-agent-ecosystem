"""Extract untrusted documents as bounded text with source locations."""

import csv
import io
import json
import re
from dataclasses import dataclass, field
from zipfile import ZipFile

from defusedxml.ElementTree import fromstring
from docx import Document
from docx.table import Table
from openpyxl import load_workbook
from openpyxl.utils import get_column_letter
from pypdf import PdfReader, apply_configuration
from pypdf.errors import PyPdfError

from app.models.documents import ExtractedSegment, Location

MAX_SEGMENTS = 300
SEGMENT_CHARS = 1800
MAX_CONTENT = 180_000
MAX_PAGES = 150
MAX_ROWS = 1500
MAX_COLUMNS = 80
MAX_SHEETS = 24
MAX_PACKAGE = 24 * 1024 * 1024


class ExtractionError(ValueError):
    pass


@dataclass
class Extraction:
    segments: list[ExtractedSegment] = field(default_factory=list)
    notes: set[str] = field(default_factory=set)
    chars: int = 0

    @property
    def full(self):
        return self.chars >= MAX_CONTENT or len(self.segments) >= MAX_SEGMENTS

    def add(self, text: str, location: Location):
        remaining = text.strip()
        available = MAX_CONTENT - self.chars
        if len(remaining) > available:
            self.notes.add("Extraction reached the text or segment limit.")
            remaining = remaining[:available]
        remaining = remaining.encode("utf-8", errors="replace").decode("utf-8")
        while remaining and not self.full:
            size = min(SEGMENT_CHARS, MAX_CONTENT - self.chars)
            if len(remaining) > size:
                boundary = max(remaining.rfind("\n", 0, size), remaining.rfind(" ", 0, size))
                if boundary >= size // 2:
                    size = boundary
            segment, remaining = remaining[:size], remaining[size:].lstrip()
            self.segments.append(ExtractedSegment(text=segment, location=location))
            self.chars += len(segment)
        if remaining:
            self.notes.add("Extraction reached the text or segment limit.")


def office_package(stream, format):
    part = {"docx": "word/document.xml", "xlsx": "xl/workbook.xml"}[format]
    content_type = {
        "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml",
        "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml",
    }[format]
    embedded = False
    with ZipFile(stream) as archive:
        members = archive.infolist()
        names = archive.namelist()
        if len(members) > 512 or sum(member.file_size for member in members) > MAX_PACKAGE:
            raise ExtractionError("The expanded Office package exceeds the processing limits.")
        if len(set(names)) != len(names) or any(member.flag_bits & 1 for member in members):
            raise ExtractionError("Duplicate or encrypted Office package entries are unsupported.")
        if part not in names or "[Content_Types].xml" not in names:
            raise ExtractionError("Office file contents do not match the extension.")
        for member in members:
            name = member.filename
            if "vbaproject" in name.lower() or name.lower().endswith(".bin"):
                raise ExtractionError("Office files with macros or binary objects are unsupported.")
            if "/embeddings/" in name or "/externalLinks/" in name:
                embedded = True
            if name.endswith((".xml", ".rels")):
                root = fromstring(archive.read(member), forbid_dtd=True)
                if name == "[Content_Types].xml" and not any(
                    item.get("PartName") == "/" + part and item.get("ContentType") == content_type
                    for item in root
                ):
                    raise ExtractionError("Office file contents do not match the extension.")
    stream.seek(0)
    return embedded


def pdf(stream, result):
    reader = PdfReader(stream, strict=False)
    if reader.is_encrypted:
        raise ExtractionError("Encrypted PDFs are unsupported.")
    for index, page in enumerate(reader.pages, 1):
        if index > MAX_PAGES or result.full:
            result.notes.add("Some PDF pages exceed the extraction limits.")
            break
        try:
            page_text = page.extract_text()
        except (PyPdfError, ValueError, TypeError, KeyError, NotImplementedError):
            page_text = ""
        if not page_text.strip():
            result.notes.add("Some PDF pages have no extractable text. Scanned pages require OCR.")
        result.add(page_text, Location(page=index))


def docx(stream, result):
    if office_package(stream, "docx"):
        result.notes.add("Embedded objects and external references were skipped.")
    document = Document(stream)
    section = "Body"
    paragraphs = []
    for item in document.iter_inner_content():
        if result.full:
            result.notes.add("Some Word document content exceeds the extraction limits.")
            break
        if isinstance(item, Table):
            paragraphs.extend(" | ".join(cell.text for cell in row.cells) for row in item.rows)
        elif item.style and (item.style.name or "").startswith("Heading"):
            result.add("\n".join(paragraphs), Location(section=section))
            section = item.text.strip()[:160] or "Body"
            paragraphs = [item.text]
        else:
            paragraphs.append(item.text)
    result.add("\n".join(paragraphs), Location(section=section))
    if document.inline_shapes:
        result.notes.add("Images and other embedded Word content were skipped.")


def add_rows(rows, result, worksheet=None):
    for row_number, row in enumerate(rows, 1):
        if row_number > MAX_ROWS or result.full:
            result.notes.add("Some spreadsheet rows exceed the extraction limits.")
            break
        values = []
        columns = []
        for column, value in enumerate(row, 1):
            if value is None or value == "":
                continue
            if column > MAX_COLUMNS:
                result.notes.add("Some spreadsheet columns exceed the extraction limits.")
                break
            letter = get_column_letter(column)
            columns.append(letter)
            values.append(f"{letter}: {value}")
        if values:
            result.add(
                " | ".join(values),
                Location(
                    worksheet=worksheet,
                    rowStart=row_number,
                    rowEnd=row_number,
                    cells=f"{columns[0]}{row_number}:{columns[-1]}{row_number}",
                ),
            )


def xlsx(stream, result):
    if office_package(stream, "xlsx"):
        result.notes.add("Embedded objects and external references were skipped.")
    book = load_workbook(stream, read_only=True, data_only=False, keep_links=False)
    try:
        if len(book.worksheets) > MAX_SHEETS:
            result.notes.add("Some worksheets exceed the extraction limits.")
        for sheet in book.worksheets[:MAX_SHEETS]:
            if result.full:
                result.notes.add("Some worksheets exceed the extraction limits.")
                break
            # Ignore voluntarily advertised dimensions. Bound published columns ourselves,
            # and let the package and parser execution limits bound traversal.
            sheet.reset_dimensions()
            add_rows(sheet.values, result, sheet.title)
    finally:
        book.close()


def markdown(text, result):
    section = "Document"
    lines = []
    for line in text.splitlines():
        if heading := re.match(r"^#{1,6}\s+(.+)$", line):
            result.add("\n".join(lines), Location(section=section))
            section = heading[1][:160]
            lines = []
        lines.append(line)
    result.add("\n".join(lines), Location(section=section))


def extract(data, format) -> Extraction:
    result = Extraction()
    stream = io.BytesIO(data)
    if format == "pdf":
        with apply_configuration(
            disable_legacy_handling=True,
            jbig2dec_binary=None,
            maximum_declared_stream_length=MAX_PACKAGE,
            zlib_maximum_output_length=MAX_PACKAGE,
            lzw_maximum_output_length=MAX_PACKAGE,
            run_length_maximum_output_length=MAX_PACKAGE,
            brotli_maximum_output_length=MAX_PACKAGE,
            stream_decoding_work_maximum_length=MAX_PACKAGE * 2,
            page_tree_maximum_entries=2500,
        ):
            pdf(stream, result)
    elif format == "docx":
        docx(stream, result)
    elif format == "xlsx":
        xlsx(stream, result)
    else:
        text = data.decode("utf-8-sig")
        if format == "csv":
            add_rows(csv.reader(io.StringIO(text, newline=""), strict=True), result)
        elif format == "json":
            parsed = json.loads(text)
            result.add(
                json.dumps(parsed, ensure_ascii=False, allow_nan=False), Location(section="JSON")
            )
        elif format == "md":
            markdown(text, result)
        else:
            result.add(text, Location(section="Text"))
    if not result.segments:
        raise ExtractionError(
            "No extractable text was found."
            + (" " + " ".join(sorted(result.notes)) if result.notes else "")
        )
    return result
