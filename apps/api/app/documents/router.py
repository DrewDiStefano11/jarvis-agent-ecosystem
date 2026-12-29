from typing import Annotated
from urllib.parse import quote
from uuid import UUID

from fastapi import APIRouter, Depends, Path, Query, Request, Response
from fastapi.concurrency import run_in_threadpool

from app.core.errors import DomainError
from app.documents.formats import MAX_UPLOAD
from app.models.documents import (
    ConversationRef,
    Document,
    DocumentAnswer,
    DocumentFormat,
    DocumentList,
    DocumentQuestion,
    Evidence,
    LinkDocuments,
    ProjectId,
)
from app.models.domain import TypedApiResponse
from app.provider_configuration.router import require_local_operator_origin

Scope = Annotated[ProjectId | None, Query()]
OriginalMedia = "application/octet-stream"


def privacy(request: Request, response: Response):
    try:
        require_local_operator_origin(request)
    except DomainError:
        raise DomainError(
            "DOCUMENT_LOCAL_OPERATOR_REQUIRED", "Open Jarvis on the local operator origin.", 403
        ) from None
    response.headers["Cache-Control"] = "no-store"


def service(request: Request):
    return request.app.state.document_service


router = APIRouter(
    prefix="/api/documents", tags=["Library documents"], dependencies=[Depends(privacy)]
)


@router.get("", response_model=TypedApiResponse[DocumentList])
def list_documents(
    request: Request,
    projectId: Scope = None,
    q: Annotated[str, Query(max_length=120)] = "",
    format: DocumentFormat | None = None,
    conversationId: ConversationRef | None = None,
    offset: Annotated[int, Query(ge=0, le=250)] = 0,
):
    return TypedApiResponse(
        data=service(request).repository.list(projectId, q.strip(), format, conversationId, offset)
    )


@router.post(
    "",
    response_model=TypedApiResponse[Document],
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                OriginalMedia: {"schema": {"type": "string", "format": "binary"}},
            },
        }
    },
)
async def upload(
    request: Request,
    name: Annotated[str, Query(min_length=1, max_length=180)],
    projectId: Scope = None,
):
    length = request.headers.get("content-length", "")
    if length and (not length.isascii() or not length.isdecimal() or len(length) > 12):
        raise DomainError("DOCUMENT_SIZE_INVALID", "The upload size is invalid.", 400)
    if length and int(length) > MAX_UPLOAD:
        raise DomainError("DOCUMENT_TOO_LARGE", "Each document is limited to 12 MiB.", 413)
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > MAX_UPLOAD:
            raise DomainError("DOCUMENT_TOO_LARGE", "Each document is limited to 12 MiB.", 413)
        data.extend(chunk)
    result = await run_in_threadpool(
        service(request).upload, name, request.headers.get("content-type"), bytes(data), projectId
    )
    return TypedApiResponse(data=result)


@router.post("/question", response_model=TypedApiResponse[DocumentAnswer])
async def question(body: DocumentQuestion, request: Request):
    return TypedApiResponse(data=await service(request).question(body))


@router.post("/attachments", status_code=204)
def attach(body: LinkDocuments, request: Request):
    service(request).repository.associate(body.documentIds, body.projectId, body.conversationId)
    return Response(status_code=204, headers={"Cache-Control": "no-store"})


@router.get("/{identifier}", response_model=TypedApiResponse[Document])
def document(identifier: UUID, request: Request, projectId: Scope = None):
    return TypedApiResponse(data=service(request).repository.read(identifier, projectId))


@router.post("/{identifier}/process", response_model=TypedApiResponse[Document])
def process(identifier: UUID, request: Request, projectId: Scope = None):
    return TypedApiResponse(data=service(request).process(identifier, projectId))


@router.get("/{identifier}/segments/{segment}", response_model=TypedApiResponse[Evidence])
def passage(
    identifier: UUID,
    segment: Annotated[int, Path(ge=1, le=300)],
    request: Request,
    projectId: Scope = None,
):
    return TypedApiResponse(
        data=service(request).repository.segment(identifier, projectId, segment)
    )


@router.get(
    "/{identifier}/original",
    response_class=Response,
    responses={
        200: {"content": {OriginalMedia: {"schema": {"type": "string", "format": "binary"}}}}
    },
)
def original(identifier: UUID, request: Request, projectId: Scope = None):
    name, content = service(request).repository.original(identifier, projectId)
    return Response(
        content,
        media_type=OriginalMedia,
        headers={
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(name, safe='')}",
        },
    )


@router.delete("/{identifier}", status_code=204)
def delete(identifier: UUID, request: Request, projectId: Scope = None):
    service(request).repository.delete(identifier, projectId)
    return Response(status_code=204, headers={"Cache-Control": "no-store"})
