"""Trusted publisher launcher only. No credentials in policy or model input."""

import re
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field

from app.core.errors import DomainError
from app.github_publication.validation_consumer import require_guard


def require_identity(condition):
    if not condition:
        raise DomainError(
            "GITHUB_PUBLISHER_IDENTITY_CHANGED", "Publisher identity unavailable.", 403
        )


@dataclass(frozen=True)
class PublisherApp:
    app_id: int
    installation_id: int
    owner_id: int
    bot_id: int
    slug: str

    def __post_init__(self):
        require_identity(
            all(
                type(i) is int and i > 0
                for i in (self.app_id, self.installation_id, self.owner_id, self.bot_id)
            )
            and self.bot_id != self.owner_id
            and isinstance(self.slug, str)
            and re.fullmatch(r"[a-z0-9][a-z0-9-]{0,38}", self.slug)
        )

    def check(self, target, publisher_ids):
        reviewer = target.reviewer_app
        require_identity(
            tuple(publisher_ids) == (self.bot_id,)
            and (
                reviewer is None
                or (
                    reviewer.owner_id == self.owner_id
                    and reviewer.app_id != self.app_id
                    and reviewer.bot_id != self.bot_id
                    and reviewer.installation_id != self.installation_id
                    and reviewer.slug != self.slug
                )
            )
        )


@dataclass(frozen=True, slots=True)
class PublisherSession:
    """One installed pass. Only the minting context can supply a live credential."""

    target: object
    pins: PublisherApp
    _guard: object = field(repr=False)
    _grant: object = field(init=False, default=None, repr=False)

    def resolve(self):
        require_guard(self._guard, "GITHUB_PUBLICATION_PROFILE_CHANGED")
        require_identity(self._grant is not None)
        return self._grant.resolve()

    def confirm(self, target, publisher_ids, token):
        require_identity(target == self.target and token is self.resolve())
        self.pins.check(target, publisher_ids)


@dataclass(frozen=True, slots=True)
class PublisherBroker:
    """The protected launcher supplies a pass factory, never a raw installation token."""

    target: object
    pins: PublisherApp
    open_session: object = field(repr=False)

    def __post_init__(self):
        require_identity(type(self.pins) is PublisherApp and callable(self.open_session))


@contextmanager
def publication_pass(broker, guard):
    if type(broker) is not PublisherBroker:
        yield broker
        return
    require_guard(guard, "GITHUB_PUBLICATION_PROFILE_CHANGED")
    with ExitStack() as stack:
        try:
            session = stack.enter_context(broker.open_session(guard))
        except DomainError:
            raise
        except Exception:
            raise DomainError(
                "GITHUB_CREDENTIAL_UNAVAILABLE", "Publisher session unavailable.", 503
            ) from None
        require_identity(
            type(session) is PublisherSession
            and session.target == broker.target
            and session.pins == broker.pins
        )
        session.resolve()
        yield session


@contextmanager
def publisher_session(target, pins, signing_key, *, guard):
    """The protected caller verifies installation and destination policy before minting."""
    from app.github_publication.transport import RepositoryTarget
    from app.routine_merge_authority import installation_credential

    require_identity(type(target) is RepositoryTarget and type(pins) is PublisherApp)
    pins.check(target, (pins.bot_id,))
    require_guard(guard, "GITHUB_PUBLICATION_PROFILE_CHANGED")
    session = PublisherSession(target, pins, guard)

    def key():
        try:
            return signing_key()
        except Exception:
            raise DomainError(
                "GITHUB_CREDENTIAL_UNAVAILABLE", "Publisher signing key unavailable.", 503
            ) from None

    with installation_credential(target, pins, key, publisher_guard=guard) as grant:
        object.__setattr__(session, "_grant", grant)
        try:
            session.resolve()
            yield session
        finally:
            object.__setattr__(session, "_grant", None)
