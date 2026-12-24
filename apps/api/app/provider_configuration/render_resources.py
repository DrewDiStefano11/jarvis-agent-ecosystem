"""Render deployment of the existing Jarvis Resources routes and frontend."""

import asyncio
import os
import re
from contextlib import asynccontextmanager, nullcontext
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from secrets import compare_digest
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

import uvicorn
from fastapi import APIRouter, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from starlette.responses import FileResponse, JSONResponse, RedirectResponse
from starlette.staticfiles import StaticFiles

from app.core.errors import DomainError
from app.main import create_app, run_scheduled_work
from app.model_evaluation.live_screening import LiveScreeningService
from app.provider_configuration.bootstrap import ProviderRuntimeControls
from app.provider_configuration.groq_acceptance import GroqAcceptanceService
from app.provider_configuration.onboarding import tick_provider_onboarding
from app.provider_configuration.provisioning import configure_model_operator
from app.provider_configuration.router import configuration_actor, configuration_routes
from app.provider_configuration.service import ProviderConfigurationService
from app.provider_configuration.temporary_vault import (
    ResourcesCredentialVault,
    TemporaryCredentialVault,
)
from app.remote_control.gateway import RequestBudget

_PREFIX = "/api/resources/model-configuration"
_ROUTES = {
    ("GET", "/profiles"),
    ("GET", "/integrations"),
    ("POST", "/profiles"),
    ("POST", "/profiles/onboard"),
    ("POST", "/profiles/test-and-save"),
    ("POST", "/profiles/retest"),
    ("POST", "/profiles/{provider_name}/manage"),
    ("POST", "/profiles/{provider_name}/metadata"),
    ("GET", "/benchmarks/groq-smoke"),
    ("GET", "/benchmarks/screening/fixtures"),
    ("GET", "/benchmarks/screening/fixtures/{run_id}"),
    ("POST", "/benchmarks/screening/fixtures"),
    ("GET", "/benchmarks/screening/live/runs"),
    ("GET", "/benchmarks/manual/runs"),
    ("GET", "/benchmarks/screening/live/runs/{run_id}"),
    ("POST", "/groq/acceptance/prepare"),
    ("GET", "/groq/acceptance/{identifier}"),
    ("POST", "/groq/acceptance/{identifier}/approve"),
    ("POST", "/groq/acceptance/{identifier}/execute"),
}
_LIVE_ROUTES = {
    ("POST", "/benchmarks/manual/prepare"),
    ("POST", "/benchmarks/manual/execute"),
    ("POST", "/benchmarks/screening/live/prepare"),
    ("POST", "/benchmarks/screening/live/execute"),
}
_SECURITY = {
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
    "Strict-Transport-Security": "max-age=86400",
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data: blob:; font-src 'self'; connect-src 'self'; "
        "base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
    ),
}


def refused(code, status):
    return JSONResponse(
        {"error": {"code": code, "message": "Resources request declined.", "details": {}}},
        status_code=status,
        headers=_SECURITY,
    )


class ResourcesIngress:
    """Validate hosted HTTP before body parsing. This ingress never sees native routes."""

    def __init__(self, app, *, origin, token_digest, vault):
        self.app = app
        self.origin = origin.encode()
        self.host = urlsplit(origin).netloc.encode()
        self.token_digest = token_digest
        self.vault = vault
        self.failed_auth = RequestBudget(30)
        self.requests = RequestBudget(120)

    async def __call__(self, scope, receive, send):
        if scope["type"] == "lifespan":
            return await self.app(scope, receive, send)
        if scope["type"] == "websocket":
            return await send({"type": "websocket.close", "code": 1008})

        def values(name):
            return [value for key, value in scope["headers"] if key == name]

        async def reject(code, status):
            await refused(code, status)(scope, receive, send)

        if values(b"host") != [self.host]:
            return await reject("RESOURCES_HOST_REJECTED", 403)
        if scope["path"].startswith(_PREFIX + "/"):
            if scope["scheme"] != "https" and values(b"x-forwarded-proto") != [b"https"]:
                return await reject("RESOURCES_HTTPS_REQUIRED", 403)
            method = scope["method"]
            if method not in {"GET", "POST"}:
                return await reject("RESOURCES_METHOD_REJECTED", 405)
            if values(b"origin") not in ([], [self.origin]) or (
                method == "POST" and values(b"origin") != [self.origin]
            ):
                return await reject("RESOURCES_ORIGIN_REJECTED", 403)
            token = values(b"authorization")
            if (
                len(token) != 1
                or not re.fullmatch(rb"Bearer [A-Za-z0-9_-]{32,128}", token[0])
                or not compare_digest(sha256(token[0][7:]).digest(), self.token_digest)
            ):
                if not self.failed_auth.take():
                    return await reject("RESOURCES_RATE_LIMITED", 429)
                return await reject("RESOURCES_SIGN_IN_REQUIRED", 401)
            if not self.requests.take():
                return await reject("RESOURCES_RATE_LIMITED", 429)
            if not self.vault.active():
                return await reject("MODEL_REMOTE_SESSION_EXPIRED", 403)
            if method == "POST" and values(b"content-type") != [b"application/json"]:
                return await reject("RESOURCES_JSON_REQUIRED", 415)

            body = bytearray()
            try:
                async with asyncio.timeout(5):
                    while True:
                        part = await receive()
                        if part["type"] == "http.disconnect":
                            return
                        body.extend(part.get("body", b""))
                        if len(body) > 65536:
                            return await reject("RESOURCES_BODY_LIMIT", 413)
                        if not part.get("more_body"):
                            break
            except TimeoutError:
                return await reject("RESOURCES_BODY_TIMEOUT", 408)

            original_receive = receive

            async def buffered_receive():
                nonlocal body
                if body is None:
                    return await original_receive()
                content, body = bytes(body), None
                return {"type": "http.request", "body": content}

            receive = buffered_receive

        response_started = False

        async def secured_send(message):
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
                headers = dict(message.get("headers", []))
                headers.update(
                    {key.lower().encode(): value.encode() for key, value in _SECURITY.items()}
                )
                message = {**message, "headers": list(headers.items())}
            await send(message)

        try:
            await self.app(scope, receive, secured_send)
        except Exception:
            # Exception representations in this service can include untrusted input.
            if not response_started:
                await reject("RESOURCES_REQUEST_FAILED", 500)


def build_resources_deployment(
    core,
    assets,
    origin,
    token,
    vault,
    *,
    live_screening_enabled=False,
    live_screening_controls: ProviderRuntimeControls | None = None,
):
    if not re.fullmatch(r"https://[a-z0-9-]+\.onrender\.com", origin):
        raise ValueError("A fixed Render HTTPS origin is required.")
    if not re.fullmatch(r"[A-Za-z0-9_-]{32,128}", token):
        raise ValueError(
            "A dedicated Resources operator token of at least 32 characters is required."
        )
    settings = core.state.settings
    if (
        settings.model_execution_mode != "disabled"
        or settings.verified_cloud_execution_allowed
        or settings.autonomous_worker_enabled
        or settings.remote_control_enabled
        or settings.simulator_auto_resume
        or settings.sql_echo
    ):
        raise ValueError("Use an isolated Resources database with native execution disabled.")
    service = ProviderConfigurationService(core, credential_vault=vault)
    # The native app is used only to construct services. Its HTTP/WS stack and
    # local actor setup are never mounted on the deployment.
    acceptance = GroqAcceptanceService(
        core, activation=live_screening_controls if live_screening_enabled else None
    )
    acceptance.configuration = service
    actor_id = configure_model_operator(core)
    token_digest = sha256(token.encode()).digest()

    @asynccontextmanager
    async def lifespan(_):
        expire = None
        onboarding = asyncio.create_task(
            run_scheduled_work(
                core.state.repository,
                lambda: tick_provider_onboarding(service),
                "Provider catalog refresh deferred.",
                interval=10,
            )
        )
        if vault.expires_at is not None:
            delay = max(0.0, (vault.expires_at - datetime.now(UTC)).total_seconds())
            expire = asyncio.get_running_loop().call_later(delay, vault.close)
        try:
            yield
        finally:
            onboarding.cancel()
            await asyncio.gather(onboarding, return_exceptions=True)
            if expire is not None:
                expire.cancel()
            vault.close()

    deployment = FastAPI(
        title="Jarvis Resources",
        lifespan=lifespan,
        openapi_url=None,
        docs_url=None,
        redoc_url=None,
        redirect_slashes=False,
    )
    deployment.state.settings = settings
    deployment.state.provider_configuration_service = service
    deployment.state.groq_acceptance_service = acceptance
    live_screening_available = (
        live_screening_enabled is True
        and live_screening_controls is not None
        and live_screening_controls.verified_cloud_requested
    )
    if live_screening_available:
        deployment.state.live_screening_service = LiveScreeningService(
            core, service, live_screening_controls
        )

    def hosted_actor(request: Request):
        # The native dependency remains unchanged on the local app.
        token = request.headers.get("authorization", "").removeprefix("Bearer ")
        if not compare_digest(sha256(token.encode()).digest(), token_digest):
            raise DomainError("RESOURCES_SIGN_IN_REQUIRED", "Operator sign-in required.", 401)
        actor = core.state.agent_runtime_service.authenticate_actor(actor_id)
        with service.repository.sessions() as session:
            service.authorize(actor, session)
        return actor

    # Override only on the hosted route set. The native app retains its own
    # dependency graph and accepts no remotely supplied actor header.
    deployment.dependency_overrides[configuration_actor] = hosted_actor
    mounted = {
        (method, route.path) for route in configuration_routes.routes for method in route.methods
    }
    selected_routes = _ROUTES | (_LIVE_ROUTES if live_screening_available else set())
    if not selected_routes <= mounted:
        raise ValueError("The hosted Resources route contract is incomplete.")
    allowed = [
        route
        for route in configuration_routes.routes
        if {(method, route.path) for method in route.methods} <= selected_routes
    ]
    deployment.include_router(APIRouter(routes=allowed), prefix=_PREFIX)

    @deployment.exception_handler(DomainError)
    async def denied(_, exc):
        return refused(exc.code, exc.status_code)

    @deployment.exception_handler(RequestValidationError)
    async def invalid(_, __):
        return refused("RESOURCES_INVALID_REQUEST", 422)

    @deployment.get("/")
    def root():
        return RedirectResponse("/models", status_code=302)

    @deployment.get("/models")
    def dashboard():
        return FileResponse(assets / "index.html")

    @deployment.get("/jarvis-icon.svg")
    def icon():
        return FileResponse(assets / "jarvis-icon.svg")

    @deployment.get("/manifest.webmanifest")
    def manifest():
        return FileResponse(assets / "manifest.webmanifest")

    deployment.mount("/assets", StaticFiles(directory=assets / "assets"), name="resources-assets")
    return ResourcesIngress(deployment, origin=origin, token_digest=token_digest, vault=vault)


def main():
    if os.environ.get("JARVIS_RESOURCES_HOSTED") != "1":
        raise ValueError("The isolated hosted Resources entry point must be explicitly enabled.")
    origin = os.environ.get("RENDER_EXTERNAL_URL", "")
    token = os.environ.get("JARVIS_RESOURCES_OPERATOR") or os.environ.get("JARVIS_LAB_OPERATOR", "")
    allowed_environment = {
        "JARVIS_RESOURCES_HOSTED",
        "JARVIS_RESOURCES_LIVE_SCREENING",
        "JARVIS_MODEL_EXECUTION_MODE",
        "JARVIS_MODEL_VERIFIED_CLOUD_ENABLED",
        "JARVIS_RESOURCES_SCREENING_TIMEOUT_SECONDS",
        "JARVIS_RESOURCES_OPERATOR",
        "JARVIS_RESOURCES_STATE_DIRECTORY",
        "JARVIS_RESOURCES_STORAGE_KEY",
        "JARVIS_LAB_OPERATOR",
        "JARVIS_LAB_KEY",
        "JARVIS_LAB_POSTGRES",
    }
    if Path(".env").exists() or any(
        name.startswith("JARVIS_") and name not in allowed_environment for name in os.environ
    ):
        raise ValueError("Use only the isolated Resources deployment configuration.")
    # Hosted activation applies only to the exact-plan Resources service. The
    # isolated core remains in disabled mode, including its native model router.
    live_screening_controls = ProviderRuntimeControls(_env_file=None)
    disabled_core_controls = ProviderRuntimeControls(
        _env_file=None,
        JARVIS_MODEL_EXECUTION_MODE="disabled",
        JARVIS_MODEL_VERIFIED_CLOUD_ENABLED=False,
        JARVIS_AUTONOMOUS_WORKER_ENABLED=False,
    )
    assets = Path("/srv/apps/web/dist")
    directory = os.environ.get("JARVIS_RESOURCES_STATE_DIRECTORY")
    storage_key = os.environ.get("JARVIS_RESOURCES_STORAGE_KEY")
    if directory is not None or storage_key is not None:
        if (
            not directory
            or not Path(directory).is_absolute()
            or not storage_key
            or not re.fullmatch(r"[0-9a-fA-F]{64}", storage_key)
            or compare_digest(storage_key.lower(), token.lower())
        ):
            raise ValueError(
                "Persistent Resources needs a dedicated absolute directory and separate storage key."
            )
        state_directory = Path(directory).resolve(strict=True)
        if not state_directory.is_dir():
            raise ValueError("The Resources state directory must exist.")
        storage = nullcontext(str(state_directory))
        vault = ResourcesCredentialVault(storage_key=bytes.fromhex(storage_key))
    else:
        storage = TemporaryDirectory(prefix="jarvis-resources-")
        vault = TemporaryCredentialVault()

    with storage as home:
        os.environ["JARVIS_DATA_DIRECTORY"] = home
        database = (Path(home) / "resources.db").as_posix()
        core = create_app(
            database_url=f"sqlite:///{database}",
            recover_interrupted_workflow=False,
            provider_runtime_controls=disabled_core_controls,
        )
        try:
            deployment = build_resources_deployment(
                core,
                assets,
                origin,
                token,
                vault,
                live_screening_enabled=os.environ.get("JARVIS_RESOURCES_LIVE_SCREENING") == "1",
                live_screening_controls=live_screening_controls,
            )
            uvicorn.run(
                deployment,
                host="0.0.0.0",
                port=int(os.environ.get("PORT", "10000")),
                access_log=False,
                proxy_headers=False,
            )
        finally:
            vault.close()
            core.state.engine.dispose()


if __name__ == "__main__":
    main()
