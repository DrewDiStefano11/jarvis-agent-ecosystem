"""Extract citeable text from bytes delivered by an approved public transport.

The caller supplies the original native receipt. Parsing creates no network
authority or durable result and never follows links or executes page content.
"""

import hashlib
import unicodedata
from html.parser import HTMLParser

from app.core.errors import DomainError
from app.model_providers.security import redact_secrets
from app.models.research_retrieval import PageEvidence, PagePassage, RetrievalLimits, RetrievedText

_PASSAGE_LIMIT = 12
_PASSAGE_CHARACTERS = 1200
_BLOCKS = frozenset(
    {"address", "article", "blockquote", "div", "li", "main", "p", "pre", "section", "td", "tr"}
    | {f"h{level}" for level in range(1, 7)}
)
_SKIP = frozenset(
    {"aside", "footer", "form", "iframe", "nav", "noscript", "script", "style", "svg", "template"}
)
_OPTIONAL_END = frozenset(
    {
        "colgroup",
        "dd",
        "dt",
        "li",
        "optgroup",
        "option",
        "p",
        "rp",
        "rt",
        "tbody",
        "td",
        "tfoot",
        "th",
        "thead",
        "tr",
    }
)
_VOID = frozenset(
    {
        "area",
        "base",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "link",
        "meta",
        "param",
        "source",
        "track",
        "wbr",
    }
)


def _text(parts: list[str]) -> str:
    value = "".join(parts)
    visible = "".join(
        char if unicodedata.category(char) not in {"Cc", "Cf"} or char.isspace() else " "
        for char in value
    )
    return " ".join(redact_secrets(visible).split())


class _PageParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title: list[str] = []
        self.blocks: list[str] = []
        self.truncated = False
        self._pending: list[str] = []
        self._head = False
        self._in_title = False
        self._skip: list[str] = []

    def flush(self) -> None:
        if self._pending:
            block = _text(self._pending)
            self._pending.clear()
            if block:
                if len(self.blocks) == _PASSAGE_LIMIT:
                    self.truncated = True
                else:
                    self.truncated |= len(block) > _PASSAGE_CHARACTERS
                    self.blocks.append(block[:_PASSAGE_CHARACTERS].rstrip())

    def handle_starttag(self, tag, attrs):
        if self._skip:
            if tag not in _VOID:
                self._skip.append(tag)
            return
        if tag == "head":
            self._head = True
        if tag == "title":
            self._in_title = True
        hidden = any(
            name == "hidden" or (name == "aria-hidden" and value == "true") for name, value in attrs
        )
        if tag not in _VOID and (tag in _SKIP or hidden):
            self.flush()
            self._skip.append(tag)
        elif tag in _BLOCKS or tag in {"br", "hr"}:
            self.flush()

    def handle_endtag(self, tag):
        if self._skip:
            for index in range(len(self._skip) - 1, -1, -1):
                opened = self._skip[index]
                if opened == tag:
                    del self._skip[index:]
                    break
                # HTMLParser leaves optional ends (for example li) open.
                # Keep the skip in place across other unmatched elements.
                if opened not in _OPTIONAL_END:
                    break
            return
        if tag == "head":
            self._head = self._in_title = False
        if tag == "title":
            self._in_title = False
        if tag in _BLOCKS:
            self.flush()

    def handle_data(self, data):
        if self._skip:
            return
        if self._in_title:
            self.title.append(data)
        elif not self._head:
            self._pending.append(data)


def extract_page_evidence(
    receipt: RetrievedText, body: bytes, *, limits: RetrievalLimits
) -> PageEvidence:
    if len(body) > limits.maximumResponseBytes:
        raise DomainError(
            "RESEARCH_RESPONSE_TOO_LARGE", "Page exceeds its approved byte limit.", 422
        )
    if len(receipt.redirects) > limits.maximumRedirects:
        raise DomainError(
            "RESEARCH_REDIRECT_LIMIT", "Page exceeds the approved redirect limit.", 422
        )
    if len(body) != receipt.byteCount or hashlib.sha256(body).hexdigest() != receipt.contentDigest:
        raise DomainError(
            "RESEARCH_RESPONSE_INVALID", "Page bytes do not match the retrieval receipt.", 422
        )
    try:
        text = body.decode(receipt.encoding)
    except UnicodeError:
        raise DomainError(
            "RESEARCH_CONTENT_UNSUPPORTED", "Page text encoding is invalid.", 422
        ) from None

    parser = _PageParser()
    if receipt.mediaType == "text/plain":
        for paragraph in text.splitlines():
            parser.handle_data(paragraph)
            parser.flush()
    else:
        try:
            parser.feed(text)
            parser.close()
            parser.flush()
        except (AssertionError, ValueError, RecursionError):
            raise DomainError(
                "RESEARCH_CONTENT_UNSUPPORTED", "Page markup is invalid.", 422
            ) from None
    if not parser.blocks:
        raise DomainError("RESEARCH_CONTENT_UNSUPPORTED", "Page has no extractable text.", 422)
    title = _text(parser.title)
    return PageEvidence(
        receipt=receipt,
        title=title[:200].rstrip() or None,
        passages=tuple(
            PagePassage(index=index, text=block) for index, block in enumerate(parser.blocks, 1)
        ),
        truncated=parser.truncated,
    )
