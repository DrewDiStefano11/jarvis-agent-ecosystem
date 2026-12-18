"""Compose authenticated native admission and recorded review; no authority importer."""

import asyncio

from app.development_agent.config import local_development_router_enabled
from app.development_agent.dispatch import DevelopmentDispatchService
from app.model_qualification.roles import QualificationRole
from app.model_qualification.scheduled_routing import coding_unavailable, ranked_installed_profiles


class DevelopmentReviewService:
    def __init__(self, app):
        self.app = app
        self.dispatches = DevelopmentDispatchService(app)

    def preview(self, actor, workspace_id, request):
        return self.dispatches.preview(
            actor, workspace_id, request.authority, request.selection, request.limits
        )

    async def preview_qualified(self, actor, workspace_id, request):
        state = self.app.state
        configuration = state.development_provider_settings
        router = state.development_model_router
        if not configuration.coding_profile_pool or not local_development_router_enabled(
            configuration, router
        ):
            raise coding_unavailable()
        await asyncio.to_thread(
            self.dispatches.reader.require_ready, actor, workspace_id, request.authority
        )
        providers = router.registry.list()
        ranked = await ranked_installed_profiles(
            state.settings, configuration.coding_profile_pool, QualificationRole.CODING, providers
        )
        if not ranked:
            raise coding_unavailable()
        fingerprint, profile = ranked[0]
        selected = request.limits.model_copy(
            update={
                "provider": profile.provider,
                "model": profile.model,
                "local_endpoint": providers[0].base_url,
                "hosted_route_digest": None,
                "coding_profile_sha256": fingerprint,
            }
        )
        return await asyncio.to_thread(
            self.dispatches.preview,
            actor,
            workspace_id,
            request.authority,
            request.selection,
            selected,
        )

    def approve(self, operator, workspace_id, request):
        # Resolve a live native execution principal; no body supplies permissions.
        owner = self.app.state.agent_runtime_service.authenticate_actor(request.execution_actor_id)
        return self.dispatches.admit(
            operator,
            owner,
            workspace_id,
            request.authority,
            request.selection,
            request.limits,
            request.expected_plan_hash,
        )

    def read(self, actor, workspace_id, request):
        return self.dispatches.admission(actor, workspace_id, request.authority)

    def editing(self, actor, workspace_id, dispatch_id, request):
        _, plan = self.dispatches.editing(actor, workspace_id, request.authority, dispatch_id)
        return plan
