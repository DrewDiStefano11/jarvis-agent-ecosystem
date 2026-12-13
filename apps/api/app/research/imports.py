"""Build a quarantined ZIP from already verified public GitHub source evidence."""

import re
from hashlib import sha1, sha256
from io import BytesIO
from zipfile import ZipFile, ZipInfo

from app.context.security import redact_sensitive_data
from app.db.models import SystemStateRow
from app.models.research_execution import RepositoryEvaluation, ResearchProgress
from app.models.research_import import (
    ResearchImportFile,
    ResearchImportPlan,
    ResearchImportReceipt,
)
from app.research.execution import fail, policy
from app.self_improvement.engine import digest

RECORD_KIND = "research_import"
DEVICE = re.compile(r"(?i)(CON|PRN|AUX|NUL|COM[0-9]|LPT[0-9])(?:\..*)?")


class RepositoryImport:
    def __init__(self, app):
        self.app = app
        self.research = app.state.repository_research_service

    def _require_enabled(self, session):
        if not self.app.state.settings.research_github_import_enabled:
            fail("RESEARCH_IMPORT_DISABLED", 403)
        state = session.get(SystemStateRow, 1)
        if state is None or state.emergency_stop:
            fail("RESEARCH_EMERGENCY_STOPPED", 423)

    def _evaluation(self, session, operator, evaluation_id, operation):
        row = self.research.load(session, evaluation_id, operator, kind="research_evaluation")
        evaluation = RepositoryEvaluation.model_validate(row.payload)
        result = ResearchProgress.model_validate(
            self.research.load(
                session, evaluation.evidence_record_id, operator, kind="research_result"
            ).payload
        )
        plan = self.research.plan(session, result.plan_hash, operator)
        self.research.operator(
            operator, evaluation.task_id, plan.owner.actor_id, "acquire", session
        )
        if (
            evaluation.evaluation_id != evaluation_id
            or digest(evaluation.model_dump(mode="json", exclude={"evaluation_id"}))
            != evaluation_id
            or evaluation.decision not in {"reuse", "adapt"}
            or evaluation.license_status != "compatible"
            or not evaluation.dependencies_reviewed
            or not evaluation.security_reviewed
            or not result.complete
            or result.cached_evaluation_id is not None
            or result.record_id != evaluation.evidence_record_id
            or result.task_id != evaluation.task_id
            or result.operation != operation
            or plan.scope.operation != operation
            or plan.scope.repository != evaluation.repository
            or plan.owner.task_id != evaluation.task_id
            or plan.policy_fingerprint != policy()
            or not any(
                item.checkpoint_id == "research-" + result.record_id
                and item.integrity_digest == "sha256:" + result.record_id
                and item.attempt_id == plan.owner.attempt_id
                and item.state_reference == "research:" + plan.plan_hash
                for item in self.research.runtime.checkpoints_authorized(
                    plan.owner.run_id, operator
                )
            )
        ):
            fail("RESEARCH_IMPORT_EVIDENCE_INVALID")
        return evaluation, result, plan

    @staticmethod
    def _file(result, path):
        if not path or any(
            not re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9_.-]{0,99}", part)
            or part.endswith(".")
            or DEVICE.fullmatch(part)
            for part in path.split("/")
        ):
            fail("RESEARCH_IMPORT_PATH_INVALID")
        item = result.facts.get("files", {}).get(path, {})
        content = item.get("text")
        if (
            item.get("content_available") is not True
            or not isinstance(content, str)
            or redact_sensitive_data(content)[1]
        ):
            fail("RESEARCH_IMPORT_EVIDENCE_INVALID")
        raw = content.encode("utf-8")
        expected_blob = sha1(b"blob " + str(len(raw)).encode() + b"\0" + raw).hexdigest()
        expected_hash = sha256(raw).hexdigest()
        if (
            len(raw) > 65536
            or type(item.get("bytes")) is not int
            or item["bytes"] != len(raw)
            or item.get("blob") != expected_blob
            or item.get("sha256") != expected_hash
        ):
            fail("RESEARCH_IMPORT_EVIDENCE_INVALID")
        return ResearchImportFile(
            path=path,
            blob=expected_blob,
            sha256=expected_hash,
            bytes=len(raw),
            evidence_id=result.record_id,
        ), raw

    def _plan(self, session, operator, source_ids):
        self._require_enabled(session)
        license_id = None
        files = {}
        for source_id in source_ids:
            evaluation, evidence, source_plan = self._evaluation(
                session, operator, source_id, "source"
            )
            if license_id is None:
                license_id = source_plan.scope.evaluation_record_id
                license_eval, license_evidence, _ = self._evaluation(
                    session, operator, license_id, "evidence"
                )
                license_file, raw = self._file(license_evidence, "LICENSE")
                files["license"] = (license_file, raw)
            if (
                source_plan.scope.evaluation_record_id != license_id
                or evaluation.repository != license_eval.repository
                or evaluation.task_id != license_eval.task_id
            ):
                fail("RESEARCH_IMPORT_SCOPE_CHANGED")
            item, raw = self._file(evidence, source_plan.scope.source_path)
            key = item.path.casefold()
            if any(
                key == other or key.startswith(other + "/") or other.startswith(key + "/")
                for other in files
            ):
                fail("RESEARCH_IMPORT_PATH_COLLISION")
            files[key] = (item, raw)
        ordered = tuple(files[key] for key in sorted(files))
        plan = ResearchImportPlan(
            task_id=license_eval.task_id,
            repository=license_eval.repository,
            source_evaluation_ids=source_ids,
            license_evaluation_id=license_id,
            files=tuple(item for item, _ in ordered),
            plan_hash="0" * 64,
        )
        plan = plan.model_copy(
            update={
                "plan_hash": digest(
                    ["research-import-v1", plan.model_dump(mode="json", exclude={"plan_hash"})]
                )
            }
        )
        return plan, ordered

    @staticmethod
    def _archive(plan, files):
        output = BytesIO()
        with ZipFile(output, "w") as bundle:
            entries = [("JARVIS-IMPORT.json", plan.model_dump_json().encode("utf-8"))]
            entries.extend(("source/" + item.path, raw) for item, raw in files)
            for name, raw in entries:
                entry = ZipInfo(name)
                entry.create_system = 3
                entry.external_attr = 0o100644 << 16
                bundle.writestr(entry, raw)
        return output.getvalue()

    def preview(self, operator, selection):
        with self.research.sessions() as session:
            return self._plan(session, operator, selection.source_evaluation_ids)[0]

    def approve(self, operator, approval):
        with self.research.write() as session:
            plan, files = self._plan(session, operator, approval.source_evaluation_ids)
            if plan.plan_hash != approval.expected_plan_hash:
                fail("RESEARCH_IMPORT_PLAN_CHANGED")
            archive_sha256 = sha256(self._archive(plan, files)).hexdigest()
            receipt = ResearchImportReceipt(
                approval_id=digest(
                    [RECORD_KIND, plan.plan_hash, operator.actor_id, archive_sha256]
                ),
                operator_id=operator.actor_id,
                plan=plan,
                archive_sha256=archive_sha256,
            )
            self.research.save(
                session,
                operator,
                plan.task_id,
                RECORD_KIND,
                plan.plan_hash,
                receipt.model_dump(mode="json") | {"task_id": plan.task_id},
                record_id=receipt.approval_id,
            )
        self.research.leases.repository.refresh_event_cursor()
        return receipt

    def download(self, operator, approval_id):
        with self.research.write() as session:
            self._require_enabled(session)
            row = self.research.load(session, approval_id, operator, kind=RECORD_KIND)
            payload = {key: value for key, value in row.payload.items() if key != "task_id"}
            receipt = ResearchImportReceipt.model_validate(payload)
            if receipt.operator_id != operator.actor_id:
                fail("RESEARCH_IMPORT_APPROVAL_REQUIRED", 403)
            plan, files = self._plan(session, operator, receipt.plan.source_evaluation_ids)
            archive = self._archive(plan, files)
            if (
                plan != receipt.plan
                or row.baseline_id != plan.plan_hash
                or row.payload.get("task_id") != plan.task_id
                or receipt.approval_id != approval_id
                or receipt.archive_sha256 != sha256(archive).hexdigest()
                or digest([RECORD_KIND, plan.plan_hash, operator.actor_id, receipt.archive_sha256])
                != approval_id
            ):
                fail("RESEARCH_IMPORT_EVIDENCE_INVALID")
            return archive
