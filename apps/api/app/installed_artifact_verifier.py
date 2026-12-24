"""Offline verifier-side utility. Never run from the API or a candidate workspace."""

import argparse
import base64
import json
import os
import subprocess
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import load_pem_private_key
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from app.models.operational_authorization import (
    ApprovedOperatingPolicy,
    ArtifactMeasurement,
    ArtifactReadback,
    MachineInstallationTrust,
    SignedArtifactReadback,
    VerifierTrust,
)
from app.operational_authorization import readback_message
from app.self_build.policy import digest


class WindowsReport(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    sid: str
    machine_guid: str = Field(pattern=r"^[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}$")
    result: dict
    # The report's time is supplied by the approved, pinned operator script.


class InstalledResult(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    Action: str
    ObservedAtUtc: AwareDatetime
    Release: str
    EnrollmentSha256: str
    ControllerManifestSha256: str
    ControllerFilesVerified: int = Field(strict=True)
    InertGuestTemplateSha256: str
    InertGuestTemplateBytes: int = Field(strict=True)


def sign_windows_report(approval, trust, report, key, *, now):
    """The caller is the enrolled verifier process, not an upload endpoint."""
    report = WindowsReport.model_validate(report)
    result = InstalledResult.model_validate(report.result)
    measurement = _measurement(report, result)
    if isinstance(trust, MachineInstallationTrust):
        if approval.policy.standing_evidence_sha256 is None:
            raise ValueError("installation measurements are restricted to standing work")
        require_installed_measurement(trust, report, now=now)
    elif (
        result.Action != "IndependentInstalledArtifactReadback"
        or report.sid != trust.verifier_id
        or report.sid == trust.staging_principal_id
    ):
        raise ValueError("readback does not match the independently enrolled verifier and policy")
    if (
        trust.verifier_id in {approval.approved_by, approval.policy.runtime_actor_id}
        or key.public_key().public_bytes_raw().hex() != trust.public_key
        or digest(trust.model_dump(mode="json")) != approval.policy.verifier_trust_sha256
        or digest(approval.policy.model_dump(mode="json")) != approval.policy_sha256
        or measurement != trust.approved_artifacts
        or measurement != approval.policy.artifacts
        or not max(approval.approved_at, approval.policy.starts_at)
        <= result.ObservedAtUtc
        <= now
        < approval.policy.expires_at
        or now - result.ObservedAtUtc > timedelta(minutes=5)
    ):
        raise ValueError("readback does not match the independently enrolled verifier and policy")
    readback = ArtifactReadback(
        policy_id=approval.policy_id,
        policy_sha256=approval.policy_sha256,
        challenge=approval.challenge,
        verifier_id=trust.verifier_id,
        key_id=trust.key_id,
        observed_at=result.ObservedAtUtc,
        measurement=measurement,
    )
    return SignedArtifactReadback(
        readback=readback, signature=key.sign(readback_message(readback)).hex()
    )


def _measurement(report, result):
    return ArtifactMeasurement(
        release=result.Release,
        host_id=sha256(report.machine_guid.strip().lower().encode("ascii")).hexdigest(),
        enrollment_sha256=result.EnrollmentSha256,
        controller_manifest_sha256=result.ControllerManifestSha256,
        controller_files=result.ControllerFilesVerified,
        guest_template_sha256=result.InertGuestTemplateSha256,
        guest_template_bytes=result.InertGuestTemplateBytes,
        # The pinned reader returns this action only after protected ACL checks.
        protected_acl=True,
    )


def require_installed_measurement(trust, report, *, now):
    report = WindowsReport.model_validate(report)
    result = InstalledResult.model_validate(report.result)
    if (
        not isinstance(trust, MachineInstallationTrust)
        or result.Action != "AutomatedInstalledArtifactReadback"
        or _measurement(report, result) != trust.approved_artifacts
        or not now - timedelta(minutes=5) <= result.ObservedAtUtc <= now
    ):
        raise ValueError("protected installation validation failed")


def _bounded(path, limit):
    if not path.is_absolute():
        raise ValueError("an operator-managed absolute path is required")
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError("verifier input exceeds its bound")
    return data


def run_windows_readback(script, script_sha256, powershell_sha256):
    if os.name != "nt":
        raise ValueError("the installed artifact reader requires Windows")
    root = Path(os.environ["SystemRoot"])
    powershell = root / "System32/WindowsPowerShell/v1.0/powershell.exe"
    if sha256(_bounded(powershell, 10_000_000)).hexdigest() != powershell_sha256:
        raise ValueError("Windows PowerShell pin mismatch")
    source = _bounded(script, 8_000)
    if sha256(source).hexdigest() != script_sha256:
        raise ValueError("protected readback script pin mismatch")
    # Execute the bytes already verified above. Do not reopen a mutable script path.
    canonical = base64.b64encode(source.decode("utf-8-sig").encode("utf-8")).decode("ascii")
    command = rf"""
    $ErrorActionPreference = 'Stop'
    $id = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = [Security.Principal.WindowsPrincipal]::new($id)
    if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {{
        throw 'The verifier must run in its enrolled protected Windows context.'
    }}
    $hostGuid = (Get-ItemProperty -LiteralPath 'HKLM:\SOFTWARE\Microsoft\Cryptography').MachineGuid
    $source = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{canonical}'))
    $result = & ([ScriptBlock]::Create($source))
    [Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
    [pscustomobject]@{{sid=$id.User.Value; machine_guid=$hostGuid; result=$result}} |
        ConvertTo-Json -Depth 5 -Compress
    """
    encoded = base64.b64encode(command.encode("utf-16le")).decode("ascii")
    result = subprocess.run(
        [str(powershell), "-NoLogo", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
        cwd=root,
        env={"SystemRoot": str(root), "WINDIR": str(root), "PATH": str(root / "System32")},
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=180,
        check=True,
    )
    if len(result.stdout) > 8_192:
        raise ValueError("unexpected protected readback output")
    return json.loads(result.stdout)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--approval", type=Path, required=True)
    parser.add_argument("--trust", type=Path, required=True)
    parser.add_argument("--private-key", type=Path, required=True)
    parser.add_argument("--readback-script", type=Path, required=True)
    args = parser.parse_args()
    try:
        approval = ApprovedOperatingPolicy.model_validate_json(_bounded(args.approval, 8_192))
        trust = VerifierTrust.model_validate_json(_bounded(args.trust, 8_192))
        key = load_pem_private_key(_bounded(args.private_key, 8_192), password=None)
        if not isinstance(key, Ed25519PrivateKey):
            raise ValueError("an enrolled Ed25519 key is required")
        report = run_windows_readback(
            args.readback_script, trust.reader_script_sha256, trust.powershell_sha256
        )
        signed = sign_windows_report(approval, trust, report, key, now=datetime.now(UTC))
    except (KeyError, OSError, ValueError, subprocess.SubprocessError):
        parser.exit(1, "Protected artifact verification failed. No receipt was issued.\n")
    print(signed.model_dump_json())


if __name__ == "__main__":
    main()
