"""Local operator configuration; no inference or cloud activation side effects."""

import ipaddress
import os
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response

from app.agent_runtime.authorization import RuntimeActorContext
from app.core.errors import DomainError
from app.models.domain import TypedApiResponse
from app.models.groq_acceptance import (
    ApproveGroqAcceptance,
    ExecuteGroqAcceptance,
    GroqAcceptanceView,
    PrepareGroqAcceptance,
)
from app.models.model_benchmark import GroqSmokeResult
from app.models.provider_configuration import (
    ManageProvider,
    ModelConfigurationView,
    ModelOperatorSetupRequest,
    ModelOperatorSetupView,
    OnboardProvider,
    ProviderIntegrationView,
    ProviderMetadataRequest,
    ProviderMetadataView,
    ProviderProfileView,
    SaveProviderProfile,
)
from app.models.screening_benchmark import (
    ExecuteLiveScreening,
    ExecuteManualModelTest,
    LiveScreeningRecord,
    LiveScreeningResult,
    LiveScreeningSummary,
    ManualModelTestResult,
    ManualModelTestSummary,
    PreparedLiveScreening,
    PreparedManualModelTest,
    PrepareLiveScreening,
    PrepareManualModelTest,
    ScreeningComparison,
    ScreeningConfig,
    ScreeningRunSummary,
)


def private_response(response: Response):
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(
    prefix="/api/model-configuration",
    tags=["model configuration"],
    dependencies=[Depends(private_response)],
)


@router.post("/setup", response_model=TypedApiResponse[ModelOperatorSetupView])
def setup_model_operator(body: ModelOperatorSetupRequest, request: Request):
    from app.provider_configuration.provisioning import configure_model_operator

    require_local_operator_origin(request)
    return TypedApiResponse(
        data=ModelOperatorSetupView(actor_id=configure_model_operator(request.app))
    )


def require_local_operator_origin(request):
    host = request.client.host if request.client else None
    try:
        local = host == "testclient" or ipaddress.ip_address(host or "").is_loopback
    except ValueError:
        local = False
    forwarded = any(
        name in request.headers
        for name in (
            "Forwarded",
            "X-Forwarded-For",
            "X-Forwarded-Host",
        )
    )
    if (
        not local
        or forwarded
        or request.headers.get("Origin") != request.app.state.settings.web_origin
    ):
        raise DomainError(
            "MODEL_CONFIGURATION_LOCAL_OPERATOR_REQUIRED",
            "Use the local operator dashboard to configure model providers.",
            403,
        )


def configuration_actor(request: Request):
    require_local_operator_origin(request)
    actor_id = request.headers.get("X-Jarvis-Actor-Id")
    if not actor_id:
        raise DomainError(
            "MODEL_CONFIGURATION_PERMISSION_DENIED", "A model operator is required.", 403
        )
    return request.app.state.agent_runtime_service.authenticate_actor(actor_id)


ConfigurationActor = Annotated[RuntimeActorContext, Depends(configuration_actor)]


# Mounted by the native router and, separately, the authenticated Render entry point.
# The local setup route is intentionally absent from this set.
configuration_routes = APIRouter(dependencies=[Depends(private_response)])


@configuration_routes.post(
    "/groq/acceptance/prepare", response_model=TypedApiResponse[GroqAcceptanceView]
)
def prepare_groq_acceptance(
    body: PrepareGroqAcceptance, request: Request, actor: ConfigurationActor
):
    return TypedApiResponse(data=request.app.state.groq_acceptance_service.prepare(actor, body))


@configuration_routes.get(
    "/groq/acceptance/{identifier}", response_model=TypedApiResponse[GroqAcceptanceView]
)
def get_groq_acceptance(identifier: str, request: Request, actor: ConfigurationActor):
    return TypedApiResponse(data=request.app.state.groq_acceptance_service.get(actor, identifier))


@configuration_routes.post(
    "/groq/acceptance/{identifier}/approve", response_model=TypedApiResponse[GroqAcceptanceView]
)
def approve_groq_acceptance(
    identifier: str,
    body: ApproveGroqAcceptance,
    request: Request,
    actor: ConfigurationActor,
):
    return TypedApiResponse(
        data=request.app.state.groq_acceptance_service.approve(
            actor, identifier, body.expected_plan_hash
        )
    )


@configuration_routes.post(
    "/groq/acceptance/{identifier}/execute", response_model=TypedApiResponse[GroqAcceptanceView]
)
async def execute_groq_acceptance(
    identifier: str,
    body: ExecuteGroqAcceptance,
    request: Request,
    actor: ConfigurationActor,
):
    return TypedApiResponse(
        data=await request.app.state.groq_acceptance_service.execute(
            actor, identifier, body.expected_plan_hash
        )
    )


@configuration_routes.get(
    "/benchmarks/groq-smoke", response_model=TypedApiResponse[list[GroqSmokeResult]]
)
def groq_smoke_history(request: Request, actor: ConfigurationActor):
    return TypedApiResponse(data=request.app.state.groq_acceptance_service.benchmark_history(actor))


@configuration_routes.post(
    "/benchmarks/screening/fixtures", response_model=TypedApiResponse[ScreeningComparison]
)
async def run_screening_fixtures(
    body: ScreeningConfig, request: Request, actor: ConfigurationActor
):
    history = request.app.state.provider_configuration_service.screening
    return TypedApiResponse(data=await history.run(actor, body))


@configuration_routes.get(
    "/benchmarks/screening/fixtures", response_model=TypedApiResponse[list[ScreeningRunSummary]]
)
def screening_history(request: Request, actor: ConfigurationActor):
    history = request.app.state.provider_configuration_service.screening
    return TypedApiResponse(data=history.recent(actor))


@configuration_routes.get(
    "/benchmarks/screening/fixtures/{run_id}", response_model=TypedApiResponse[ScreeningComparison]
)
def screening_run(run_id: UUID, request: Request, actor: ConfigurationActor):
    history = request.app.state.provider_configuration_service.screening
    return TypedApiResponse(data=history.get(actor, run_id))


@configuration_routes.get(
    "/benchmarks/screening/live/runs", response_model=TypedApiResponse[list[LiveScreeningSummary]]
)
def live_screening_history(request: Request, actor: ConfigurationActor):
    history = request.app.state.provider_configuration_service.live_screening_history
    return TypedApiResponse(data=history.recent(actor))


@configuration_routes.get(
    "/benchmarks/screening/live/runs/{run_id}", response_model=TypedApiResponse[LiveScreeningRecord]
)
def live_screening_run(run_id: UUID, request: Request, actor: ConfigurationActor):
    history = request.app.state.provider_configuration_service.live_screening_history
    return TypedApiResponse(data=history.get(actor, run_id))


def live_screening_service(request: Request):
    service = getattr(request.app.state, "live_screening_service", None)
    if service is None:
        raise DomainError("LIVE_SCREENING_DISABLED", "Live screening is disabled.", 404)
    return service


@configuration_routes.post(
    "/benchmarks/screening/live/prepare", response_model=TypedApiResponse[PreparedLiveScreening]
)
def prepare_live_screening(body: PrepareLiveScreening, request: Request, actor: ConfigurationActor):
    return TypedApiResponse(data=live_screening_service(request).prepare(actor, body))


@configuration_routes.post(
    "/benchmarks/screening/live/execute", response_model=TypedApiResponse[LiveScreeningResult]
)
async def execute_live_screening(
    body: ExecuteLiveScreening, request: Request, actor: ConfigurationActor
):
    return TypedApiResponse(data=await live_screening_service(request).execute(actor, body))


@configuration_routes.get(
    "/benchmarks/manual/runs", response_model=TypedApiResponse[list[ManualModelTestSummary]]
)
def manual_model_test_history(request: Request, actor: ConfigurationActor):
    history = request.app.state.provider_configuration_service.manual_test_history
    return TypedApiResponse(data=history.recent(actor))


@configuration_routes.post(
    "/benchmarks/manual/prepare", response_model=TypedApiResponse[PreparedManualModelTest]
)
def prepare_manual_model_test(
    body: PrepareManualModelTest, request: Request, actor: ConfigurationActor
):
    return TypedApiResponse(data=live_screening_service(request).prepare_manual(actor, body))


@configuration_routes.post(
    "/benchmarks/manual/execute", response_model=TypedApiResponse[ManualModelTestResult]
)
async def execute_manual_model_test(
    body: ExecuteManualModelTest, request: Request, actor: ConfigurationActor
):
    return TypedApiResponse(data=await live_screening_service(request).execute_manual(actor, body))


@configuration_routes.get("/profiles", response_model=TypedApiResponse[ModelConfigurationView])
def list_profiles(request: Request, actor: ConfigurationActor):
    from app.provider_configuration.metadata import supported_integrations
    from app.provider_configuration.model_pool import project_model_pool
    from app.provider_configuration.onboarding import onboarding_status

    settings = request.app.state.settings
    service = request.app.state.provider_configuration_service
    vault = service.credential_vault
    saved = service.list(actor)
    profiles = [profile for profile in saved if not profile.removed]
    onboarding = onboarding_status(service, actor, profiles)
    return TypedApiResponse(
        data=ModelConfigurationView(
            profiles=profiles,
            removed_profiles=[profile for profile in saved if profile.removed],
            onboarding=onboarding,
            model_pool=project_model_pool(
                service,
                actor,
                profiles,
                onboarding,
                getattr(request.app.state, "model_router", None),
                settings.model_execution_mode,
            ),
            integrations=supported_integrations(),
            execution_mode=settings.model_execution_mode,
            cloud_execution_enabled=settings.verified_cloud_execution_allowed,
            live_screening_available=getattr(request.app.state, "live_screening_service", None)
            is not None,
            credential_storage=(
                vault.storage
                if vault is not None
                else "windows_dpapi"
                if os.name == "nt"
                else "unavailable"
            ),
            credential_expires_at=vault.expires_at if vault is not None else None,
        )
    )


@configuration_routes.get(
    "/integrations", response_model=TypedApiResponse[list[ProviderIntegrationView]]
)
def list_integrations(request: Request):
    from app.provider_configuration.metadata import supported_integrations

    if request.app.state.provider_configuration_service.credential_vault is None:
        require_local_operator_origin(request)
    return TypedApiResponse(data=supported_integrations())


@configuration_routes.post("/profiles", response_model=TypedApiResponse[ProviderProfileView])
def save_profile(body: SaveProviderProfile, request: Request, actor: ConfigurationActor):
    return TypedApiResponse(data=request.app.state.provider_configuration_service.save(actor, body))


@configuration_routes.post(
    "/profiles/onboard", response_model=TypedApiResponse[ProviderProfileView]
)
def onboard_provider(body: OnboardProvider, request: Request, actor: ConfigurationActor):
    return TypedApiResponse(
        data=request.app.state.provider_configuration_service.onboard(actor, body)
    )


@configuration_routes.post(
    "/profiles/test-and-save", response_model=TypedApiResponse[ProviderProfileView]
)
async def test_and_save(body: OnboardProvider, request: Request, actor: ConfigurationActor):
    from app.provider_configuration.onboarding import test_and_save_provider

    return TypedApiResponse(
        data=await test_and_save_provider(
            request.app.state.provider_configuration_service, actor, body
        )
    )


@configuration_routes.post("/profiles/retest", response_model=TypedApiResponse[ProviderProfileView])
def retest_profile(body: OnboardProvider, request: Request, actor: ConfigurationActor):
    if body.api_key is not None or not body.expected_revision:
        raise DomainError("MODEL_RETEST_REQUIRES_SAVED_PROFILE", "Select a saved provider.", 422)
    return TypedApiResponse(
        data=request.app.state.provider_configuration_service.onboard(actor, body, retest=True)
    )


@configuration_routes.post(
    "/profiles/{provider_name}/manage", response_model=TypedApiResponse[ProviderProfileView]
)
def manage_provider(
    provider_name: str, body: ManageProvider, request: Request, actor: ConfigurationActor
):
    return TypedApiResponse(
        data=request.app.state.provider_configuration_service.save(actor, body, name=provider_name)
    )


@configuration_routes.post(
    "/profiles/{provider_name}/metadata", response_model=TypedApiResponse[ProviderMetadataView]
)
async def check_provider_metadata(
    provider_name: str,
    body: ProviderMetadataRequest,
    request: Request,
    actor: ConfigurationActor,
):
    from app.provider_configuration.metadata import check_profile_metadata

    return TypedApiResponse(
        data=await check_profile_metadata(
            request.app.state.provider_configuration_service,
            actor,
            provider_name,
            body.expected_revision,
        )
    )


router.include_router(configuration_routes)
