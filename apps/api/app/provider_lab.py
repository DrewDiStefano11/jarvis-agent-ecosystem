"""Single-process, private Render provider lab. Never mount the native API."""

import os
import re
import secrets
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.agent_runtime.authorization import IdentityRuntimeAuthorizer
from app.core.errors import DomainError
from app.main import create_app
from app.models.groq_acceptance import GroqAcceptanceView, PrepareGroqAcceptance
from app.models.provider_configuration import ProviderProfileView, SaveProviderProfile
from app.models.provider_lab import Bootstrap, Report, Trial
from app.provider_configuration.lab import BENCHMARKS, Busy, Lab
from app.provider_configuration.lab_vault import LabVault
from app.provider_configuration.provisioning import configure_model_operator
from app.provider_configuration.service import ProviderConfigurationService


def build(
    directory: Path,
    origin: str,
    token: str,
    key: bytes,
    *,
    assets: Path | None = None,
    transport=None,
    postgres_url: str | None = None,
):
    if not re.fullmatch(r"https://[a-z0-9-]+\.onrender\.com", origin) or not re.fullmatch(
        r"[a-zA-Z0-9_-]{32,128}", token
    ):
        raise ValueError("A private workspace origin and independent operator token are required")
    vault = LabVault(key)
    if os.getenv("JARVIS_DATABASE_URL") or Path(".env").exists():
        raise RuntimeError("Use an isolated lab environment")
    if not postgres_url:
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    core = create_app(
        database_url=postgres_url or f"sqlite:///{(directory / 'lab.db').resolve().as_posix()}",
        recover_interrupted_workflow=False,
    )
    if (
        core.state.settings.model_execution_mode != "disabled"
        or core.state.settings.autonomous_worker_enabled
    ):
        raise ValueError("Native execution must stay disabled")
    core.state.provider_configuration_service = ProviderConfigurationService(core, vault=vault)
    core.state.groq_acceptance_service.configuration = core.state.provider_configuration_service
    actor = IdentityRuntimeAuthorizer(core.state.identity_service).authenticate(
        configure_model_operator(core)
    )
    lab = Lab(core, actor, transport)
    try:
        with lab.exclusive():
            lab.verify_vault()
    except Exception:
        core.state.engine.dispose()
        raise

    @asynccontextmanager
    async def lifespan(app):
        try:
            yield
        finally:
            core.state.engine.dispose()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.lab = lab

    @app.middleware("http")
    async def protect(request: Request, call_next):
        if request.url.path.startswith("/lab/"):
            if (
                request.method != "POST"
                or request.headers.get("origin") != origin
                or not secrets.compare_digest(
                    request.headers.get("x-jarvis-operator", "").encode(), token.encode()
                )
            ):
                return JSONResponse({"error": "Private operator authentication required"}, 403)
            size = request.headers.get("content-length", "")
            if (
                not size.isdecimal()
                or len(size) > 6
                or int(size) > 65536
                or request.headers.get("content-type") != "application/json"
            ):
                return JSONResponse({"error": "Bounded JSON required"}, 400)
        if request.url.path.startswith("/lab/") and request.url.path != "/lab/state":
            try:
                with lab.exclusive():
                    response = await call_next(request)
            except Busy:
                return JSONResponse({"error": "Another request is in progress"}, 409)
        else:
            response = await call_next(request)
        response.headers.update(
            {
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
                "Referrer-Policy": "no-referrer",
                "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
            }
        )
        return response

    @app.exception_handler(RequestValidationError)
    @app.exception_handler(ValueError)
    async def invalid(request, exc):
        return JSONResponse(
            {"error": "Invalid settings or approval. Check model, credential and quota evidence."},
            422,
        )

    @app.exception_handler(DomainError)
    async def denied(request, exc):
        return JSONResponse({"error": exc.code}, 409)

    @app.post("/lab/state")
    def state():
        return {
            "profiles": lab.service.list(actor),
            "history": lab.history(),
            "benchmarks": BENCHMARKS,
            "bootstrap": lab.last_bootstrap(),
        }

    @app.post("/lab/save", response_model=ProviderProfileView)
    async def save(body: SaveProviderProfile):
        if (
            body.provider_name != body.integration
            or body.integration == "ollama"
            or body.enabled
            or body.allowance
            or body.model_assignments
        ):
            raise HTTPException(400)
        if lab.lock.locked():
            raise DomainError("BUSY", "Run in progress.", 409)
        if body.api_key and body.api_key.get_secret_value() in body.model_dump_json(
            exclude={"api_key"}
        ):
            raise HTTPException(400)
        return lab.service.save(actor, body)

    @app.post("/lab/prepare", response_model=GroqAcceptanceView)
    async def prepare(body: PrepareGroqAcceptance):
        if lab.lock.locked() or body.provider_name != "groq":
            raise HTTPException(409)
        return core.state.groq_acceptance_service.prepare(actor, body)

    @app.post("/lab/bootstrap", response_model=GroqAcceptanceView)
    async def bootstrap(body: Bootstrap):
        if lab.lock.locked():
            raise HTTPException(409)
        async with lab.lock:
            service = core.state.groq_acceptance_service
            service.approve(actor, body.id, body.expected_plan_hash)
            async with httpx.AsyncClient(
                transport=transport, trust_env=False, follow_redirects=False, timeout=20
            ) as client:
                return await service.execute(actor, body.id, body.expected_plan_hash, client=client)

    @app.post("/lab/run", response_model=Report)
    async def run(body: Trial):
        return await lab.run(body)

    if assets:
        app.mount("/assets", StaticFiles(directory=assets / "assets"))

        @app.get("/")
        def home():
            return FileResponse(assets / "lab.html")

    return app


def database_url(raw: str) -> str:
    from sqlalchemy.engine import make_url

    url = make_url(raw)
    if not (
        url.drivername in ("postgresql", "postgres")
        and url.host
        and re.fullmatch(r"[a-z0-9.-]+\.neon\.tech", url.host)
        and "-pooler." not in url.host
        and url.username
        and url.password
        and url.database
        and url.port in (None, 5432)
    ):
        raise ValueError("Use a direct Neon project connection")
    return url.set(
        drivername="postgresql+psycopg",
        query={
            "sslmode": "verify-full",
            "sslrootcert": "/etc/ssl/certs/ca-certificates.crt",
            "connect_timeout": "10",
            "channel_binding": "require",
        },
    ).render_as_string(hide_password=False)


def main():
    import uvicorn

    os.umask(0o077)
    if os.environ.get("RENDER") != "true":
        raise RuntimeError("Use the isolated Render service")
    origin = "https://" + os.environ["RENDER_EXTERNAL_HOSTNAME"]
    key = bytes.fromhex(os.environ.pop("JARVIS_LAB_KEY"))
    token = os.environ.pop("JARVIS_LAB_OPERATOR")
    if token.lower() == key.hex():
        raise ValueError("Use separate secrets")
    db = database_url(os.environ.pop("JARVIS_LAB_POSTGRES"))
    app = build(Path("."), origin, token, key, assets=Path("../web/dist-lab"), postgres_url=db)
    uvicorn.run(
        app, host="0.0.0.0", port=int(os.environ["PORT"]), proxy_headers=False, access_log=False
    )


if __name__ == "__main__":
    main()
