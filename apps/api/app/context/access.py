"""Current source permissions over immutable assembled references."""


class FrozenContextAccess:
    def __init__(self, reviewed_artifacts, repository_research):
        self.reviewed_artifacts = reviewed_artifacts
        self.repository_research = repository_research

    def authorize(self, actor_id, assembly):
        # Existing resolvers own source RBAC. Never reread source content on replay.
        self.reviewed_artifacts.authorize_context_references(
            actor_id, assembly.reviewedArtifactReferences
        )
        self.repository_research.authorize_references(actor_id, assembly.researchReferences)


def authorize_frozen_context(access, actor_id, assembly):
    if assembly is None or not (assembly.reviewedArtifactReferences or assembly.researchReferences):
        return
    if access is None:
        from app.core.errors import DomainError

        raise DomainError(
            "CONTEXT_SOURCE_AUTHORIZATION_UNAVAILABLE", "Source authorization is unavailable.", 403
        )
    access.authorize(actor_id, assembly)
