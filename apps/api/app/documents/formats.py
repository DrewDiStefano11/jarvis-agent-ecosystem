"""Intake rules shared by the HTTP service and the isolated parser."""

from pathlib import PurePosixPath
from typing import get_args
from unicodedata import category

from app.core.errors import DomainError
from app.models.documents import DocumentFormat

MAX_UPLOAD = 12 * 1024 * 1024
MEDIA_TYPES = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "csv": "text/csv",
    "txt": "text/plain",
    "md": "text/markdown",
    "json": "application/json",
}
_ACCEPTED_ALIASES = {
    "csv": {"application/csv", "application/vnd.ms-excel", "text/plain"},
    "md": {"text/plain", "text/x-markdown"},
    "json": {"text/plain", "text/json"},
    "docx": {"application/zip"},
    "xlsx": {"application/zip"},
}


def validate_upload(name, advertised, data) -> DocumentFormat:
    if (
        not name
        or len(name) > 180
        or name in {".", ".."}
        or any(category(char) in {"Cc", "Cf", "Cs"} or char in "/\\:" for char in name)
    ):
        raise DomainError("DOCUMENT_NAME_INVALID", "Choose a file with a valid name.", 422)
    extension = PurePosixPath(name).suffix.lower().removeprefix(".")
    if extension not in get_args(DocumentFormat):
        raise DomainError("DOCUMENT_FORMAT_UNSUPPORTED", "This file format is unsupported.", 415)
    if not data:
        raise DomainError("DOCUMENT_EMPTY", "The file is empty.", 422)
    if len(data) > MAX_UPLOAD:
        raise DomainError("DOCUMENT_TOO_LARGE", "Each document is limited to 12 MiB.", 413)
    allowed = {
        MEDIA_TYPES[extension],
        "application/octet-stream",
        *_ACCEPTED_ALIASES.get(extension, ()),
    }
    if advertised and advertised.split(";", 1)[0].strip().lower() not in allowed:
        raise DomainError(
            "DOCUMENT_TYPE_MISMATCH", "The media type and file extension disagree.", 415
        )
    if extension == "pdf":
        valid = data.startswith(b"%PDF-")
    elif extension in {"docx", "xlsx"}:
        if data.startswith(bytes.fromhex("D0CF11E0A1B11AE1")):
            raise DomainError(
                "DOCUMENT_OFFICE_CONTAINER",
                "Encrypted or legacy Office files are unsupported.",
                415,
            )
        valid = data.startswith(b"PK\x03\x04")
    else:
        try:
            decoded = data.decode("utf-8-sig")
            valid = all(char >= " " or char in "\r\n\t" for char in decoded)
        except UnicodeDecodeError:
            valid = False
    if not valid:
        raise DomainError(
            "DOCUMENT_TYPE_MISMATCH",
            "File contents do not match the extension or supported UTF-8 encoding.",
            415,
        )
    return extension
