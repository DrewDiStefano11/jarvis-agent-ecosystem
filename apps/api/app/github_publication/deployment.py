"""Trusted host composition only; not an API, model tool or credential installer."""

from dataclasses import replace
from inspect import iscoroutine

from app.core.errors import DomainError
from app.github_publication.capacity import PublicationSlots
from app.github_publication.observation_profile import (
    GitHubObservationProfileSettings,
    ReadOnlyObservationProfile,
)
from app.github_publication.publisher_app import PublisherBroker
from app.github_publication.service import PublicationService, fail
from app.github_publication.source_link import DeploymentSourceReader
from app.github_publication.validation_consumer import PublicationValidationConsumer
from app.github_publication.windows_credential_reader import WindowsCredentialBroker


def configure_observation(
    app, settings: GitHubObservationProfileSettings, *, reviewer_app=None
) -> ReadOnlyObservationProfile:
    """Install the read-only profile without configuring any publishing state."""
    remote = getattr(app.state, "remote_control_service", None)
    if remote is None:
        fail("GITHUB_OBSERVATION_OPERATOR_UNCONFIGURED", 503)

    def current():
        if (
            getattr(app.state, "github_observation_profile", None) is not profile
            or getattr(app.state, "remote_control_service", None) is not remote
        ):
            fail("NATIVE_PUBLICATION_OBSERVATION_PROFILE_CHANGED")

    profile = ReadOnlyObservationProfile(
        target=replace(settings.repository_target(), reviewer_app=reviewer_app),
        publisher_ids=settings.publisher_ids,
        broker=WindowsCredentialBroker(settings.credential_target),
        configuration_guard=current,
    )
    app.state.github_observation_profile = profile
    return profile


def configure_status_observation(app, client) -> ReadOnlyObservationProfile:
    """Install a credential-free caller for the separate status process."""
    from app.github_publication.status_channel import StatusClient
    from app.github_publication.validation_consumer import require_guard

    remote = getattr(app.state, "remote_control_service", None)
    if remote is None or type(client) is not StatusClient:
        fail("GITHUB_OBSERVATION_OPERATOR_UNCONFIGURED", 503)

    def current():
        if (
            getattr(app.state, "github_observation_profile", None) is not profile
            or getattr(app.state, "remote_control_service", None) is not remote
        ):
            fail("NATIVE_PUBLICATION_OBSERVATION_PROFILE_CHANGED")
        require_guard(client.channel_guard, "GITHUB_OBSERVER_HELD")

    profile = ReadOnlyObservationProfile(
        target=client.target,
        publisher_ids=client.scope.publisher_ids,
        broker=client,
        configuration_guard=current,
    )
    require_guard(client.channel_guard, "GITHUB_OBSERVER_HELD")
    app.state.github_observation_profile = profile
    return profile


def observation_profile(app) -> ReadOnlyObservationProfile | PublicationService | None:
    profile = getattr(app.state, "github_observation_profile", None)
    if profile is not None:
        return profile
    # Legacy credential profiles can supply a reader. A publisher App
    # must never mint write authority on behalf of an observation.
    publication = getattr(app.state, "github_publication_service", None)
    if getattr(publication, "publisher_app", None) is not None:
        return None
    return publication


class ConfiguredNativeConsumer:
    """A captured consumer loses authority when trusted host composition changes."""

    def __init__(self, app, delegate, publication):
        self.app, self.delegate, self.publication = app, delegate, publication

    def current(self):
        if (
            getattr(self.app.state, "native_commit_validation_consumer", None) is not self
            or getattr(self.app.state, "github_publication_service", None) is not self.publication
        ):
            fail("GIT_COMMIT_VALIDATION_PROFILE_CHANGED")

    def _checked(self, callback, actor, workspace_id, request):
        self.current()
        result = callback(actor, workspace_id, request)
        try:
            self.current()
        except DomainError:
            if iscoroutine(result):
                result.close()
            raise
        return result

    def require_commit(self, actor, workspace_id, request):
        return self._checked(self.delegate.require_commit, actor, workspace_id, request)

    def execution_gate(self, actor, workspace_id, request):
        self.current()
        factory = getattr(self.delegate, "execution_gate", None)
        if not callable(factory):
            return self
        gate = self._checked(factory, actor, workspace_id, request)
        if not callable(getattr(gate, "require_commit", None)):
            if iscoroutine(gate):
                gate.close()
            fail("GIT_COMMIT_VALIDATION_UNAVAILABLE")
        owner = self

        class Gate:
            def require_commit(self, actor, workspace_id, request):
                return owner._checked(gate.require_commit, actor, workspace_id, request)

        return Gate()


def configure(
    app,
    *,
    target,
    publisher_ids,
    credential_target=None,
    publisher_app=None,
    publisher_session=None,
    validation_service=None,
    verified_boundary_guard=None,
    hosted_ci_guard=None,
    native_commit_validation_consumer=None,
):
    native = getattr(app.state, "self_build_native_commit_service", None)
    if native is None:
        fail("GITHUB_NATIVE_SERVICE_UNAVAILABLE")
    if native_commit_validation_consumer is not None and not callable(
        getattr(native_commit_validation_consumer, "require_commit", None)
    ):
        fail("GITHUB_VALIDATION_CONSUMER_INVALID")
    # Missing B/broker/cost adapters intentionally leave effects unavailable.
    # Merely enabling a profile never supplies a receipt, secret or authority.
    consumer = PublicationValidationConsumer(
        service=validation_service, verified_boundary_guard=verified_boundary_guard
    )
    if credential_target is not None and (
        publisher_app is not None or publisher_session is not None
    ):
        fail("GITHUB_PUBLISHER_AUTHORITY_REQUIRED", 403)
    if publisher_session is not None and (
        publisher_app is None or type(publisher_session) is not PublisherBroker
    ):
        fail("GITHUB_PUBLISHER_AUTHORITY_REQUIRED", 403)
    broker = (
        WindowsCredentialBroker(credential_target)
        if credential_target is not None
        else publisher_session
    )
    slots = getattr(app.state, "github_publication_slots", None)
    if slots is None:
        maximum = getattr(
            getattr(app.state, "settings", None), "github_publication_max_concurrency", 1
        )
        slots = PublicationSlots(lambda: native.repository.sessions(), maximum=maximum)

    def current():
        if getattr(app.state, "github_publication_service", None) is not result:
            fail("GITHUB_PUBLICATION_PROFILE_CHANGED")

    result = PublicationService(
        native,
        target=target,
        publisher_ids=publisher_ids,
        validation=consumer,
        broker=broker,
        publisher_app=publisher_app,
        hosted_ci_guard=hosted_ci_guard,
        configuration_guard=current,
        slots=slots,
    )
    app.state.native_commit_validation_consumer = (
        ConfiguredNativeConsumer(app, native_commit_validation_consumer, result)
        if native_commit_validation_consumer is not None
        else None
    )
    app.state.github_publication_slots = slots
    app.state.github_publication_service = result
    app.state.development_publication_source_reader = DeploymentSourceReader(app, result)
    return result
