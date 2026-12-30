"""Read-only protected Hyper-V activation preflight for the local operator.

This tool only reads pinned records under the protected registry root and,
when an operator-supplied read-only acceptance config is provided, inspects
the enrolled VM through the existing pinned native transport. It never
starts or stops a VM, attaches media, writes a registry record, creates a
boot claim, or supplies approvals. Passing this tool does not start a gate:
the protected controller must still pass its own boot-path checks.

All digest pins and IDs come from the original protected host records; this
tool reconstructs none of them. Run it from the deployed checkout, for
example::

    python -I scripts/hyperv-activation-preflight.py --json \
        --registry-root <protected-registry-root> \
        --enrollment-sha256 <pin> --activation-sha256 <pin> \
        --enrollment-id <id> --start-script-sha256 <pin> \
        --storage-sha256 <pin> \
        --maintenance-profile-sha256 <pin> \
        --binding-json <protected-binding.json> \
        --readonly-acceptance-config <protected-inspect-config.json>

Exit codes: 0 = every supplied prerequisite passed (unless a required
probe was not supplied, in which case the report is blocked, never ready),
1 = an integrity/state prerequisite failed, 2 = blocked by platform,
missing configuration, or an unsupplied required probe.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "apps" / "api"))

from app.core.errors import DomainError
from app.models.hyper_v_control import HyperVBinding
from app.validation_runner.activation_preflight import evaluate_activation_preflight


def _load_bounded_json(path: Path) -> dict:
    with path.open("rb") as stream:
        raw = stream.read(16385)
    if len(raw) > 16384:
        raise ValueError("configuration exceeds bound")
    data = json.loads(raw.decode("utf-8"))
    if not isinstance(data, dict):
        raise TypeError("configuration must be a JSON object")
    return data


def _load_binding(path: Path) -> HyperVBinding:
    data = _load_bounded_json(path)
    if isinstance(data.get("binding"), dict):
        data = data["binding"]
    return HyperVBinding.model_validate(data)


def _read_only_vm_probe(config: dict, binding: HyperVBinding):
    """Build an inspect-only VM probe from the protected acceptance config.

    The config shape matches the existing read-only acceptance fixture:
    ``{"binding": {...}, "transport": {...}}``. The authority guard refuses
    every operation except ``inspect`` of the bound VM, so this probe can
    never start, stop or reconfigure anything.
    """
    from app.validation_runner.hyper_v import NativeHyperVAdapter, NativeHyperVTransport

    def read_only(current, operation):
        if current != binding or operation != "inspect":
            raise DomainError(
                "HYPERV_ACCEPTANCE_READ_ONLY", "Read-only inspection required.", 409
            )

    transport = NativeHyperVTransport(**config["transport"], authority_check=read_only)
    adapter = NativeHyperVAdapter(transport, authority_check=read_only)
    return lambda: adapter.inspect(binding)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--registry-root", type=Path, required=True)
    parser.add_argument("--enrollment-sha256", required=True)
    parser.add_argument("--activation-sha256", required=True)
    parser.add_argument("--enrollment-id", required=True)
    parser.add_argument("--start-script-sha256", required=True)
    parser.add_argument("--storage-sha256")
    parser.add_argument("--maintenance-profile-sha256")
    parser.add_argument("--expected-registration-id")
    parser.add_argument("--expected-journal-id")
    parser.add_argument("--binding-json", type=Path)
    parser.add_argument("--readonly-acceptance-config", type=Path)
    parser.add_argument(
        "--json", action="store_true", help="Print only the JSON report"
    )
    parser.add_argument(
        "--out",
        type=Path,
        help="Also write the JSON report to this operator-chosen evidence file",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    vm_inspect = None
    binding = None
    binding_error = ""
    try:
        if args.binding_json is not None:
            binding = _load_binding(args.binding_json)
        if args.readonly_acceptance_config is not None:
            inspect_config = _load_bounded_json(args.readonly_acceptance_config)
            inspect_binding = HyperVBinding.model_validate(inspect_config["binding"])
            if binding is not None and inspect_binding != binding:
                binding_error = "binding_source_mismatch"
                binding = None
            else:
                binding = inspect_binding
                vm_inspect = _read_only_vm_probe(inspect_config, binding)
        if binding is None and not binding_error:
            binding_error = "binding_source_missing"
    except (OSError, ValueError, KeyError, TypeError, DomainError):
        binding_error = "binding_source_invalid"
        binding, vm_inspect = None, None

    if binding is None:
        report_data = {
            "overall_code": "MISSING_CONFIGURATION",
            "overall_category": "configuration",
            "overall_detail": binding_error or "binding_source_missing",
            "ready_for_activation": False,
            "checks": [
                {
                    "name": "configuration",
                    "category": "configuration",
                    "status": "fail",
                    "code": "MISSING_CONFIGURATION",
                    "detail": binding_error or "binding_source_missing",
                    "blocking": True,
                }
            ],
        }
        _emit(report_data, args)
        return 2

    report = evaluate_activation_preflight(
        registry_root=args.registry_root,
        enrollment_digest=args.enrollment_sha256,
        activation_digest=args.activation_sha256,
        enrollment_id=args.enrollment_id,
        binding=binding,
        start_script_digest=args.start_script_sha256,
        storage_digest=args.storage_sha256,
        maintenance_profile_digest=args.maintenance_profile_sha256,
        expected_registration_id=args.expected_registration_id,
        expected_journal_id=args.expected_journal_id,
        vm_inspect=vm_inspect,
    )
    _emit(report.to_dict(), args)
    return report.exit_code()


def _emit(report_data: dict, args) -> None:
    text = json.dumps(report_data, indent=2) + "\n"
    if args.out is not None:
        args.out.write_text(text, encoding="utf-8")
    if args.json:
        print(text, end="")
        return
    for check in report_data["checks"]:
        detail = f" ({check['detail']})" if check["detail"] else ""
        print(f"{check['status']:13} {check['name']}: {check['code']}{detail}")
    print(
        f"overall: {report_data['overall_code']} "
        f"(ready_for_activation={str(report_data['ready_for_activation']).lower()})"
    )


if __name__ == "__main__":
    raise SystemExit(main())
