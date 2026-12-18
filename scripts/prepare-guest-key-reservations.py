"""Prepare a distinct offline guest partition without any credential values."""

import argparse
import json
import os
import re
import subprocess
import sys
from hashlib import file_digest, sha256
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "apps" / "api"))

from app.validation_runner.guest_image_slots import (
    BLOCK_SIZE,
    CREDENTIAL_NAMES,
    KEY_SIZE,
    slot_marker,
    validate_slots,
)

KEY_DIRECTORY = "/etc/jarvis-validation"
WANTS_DIRECTORY = "/etc/systemd/system/multi-user.target.wants"
SYSTEMD_DIRECTORY = "/etc/systemd/system"
DROP_IN = "jarvis-validation.service.d/10-assignment.conf"


def debugfs(image, *arguments):
    result = subprocess.run(
        ["/usr/sbin/debugfs", *arguments, str(image)],
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
        env={"LC_ALL": "C"},
    )
    if len(result.stderr.strip().splitlines()) != 1 or not result.stderr.startswith(
        "debugfs "
    ):
        raise RuntimeError("Offline filesystem inspection or edit failed.")
    return result.stdout


def clone(template, expected_sha256, output):
    if template.is_symlink() or not template.is_file():
        raise ValueError("Guest partition template must be an ordinary file.")
    if not re.fullmatch(r"[a-f0-9]{64}", expected_sha256):
        raise ValueError("A lowercase template SHA-256 is required.")
    digest = sha256()
    with template.open("rb") as source, output.open("xb") as target:
        while block := source.read(4 * 1024 * 1024):
            digest.update(block)
            target.write(block)
        target.flush()
        os.fsync(target.fileno())
    if digest.hexdigest() != expected_sha256:
        raise ValueError("Guest partition template changed.")


def read_bundle(path, expected_sha256):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 131072:
        raise ValueError("Unsafe guest preparation bundle.")
    with path.open("rb") as source:
        raw = source.read(131073)
    if len(raw) > 131072 or sha256(raw).hexdigest() != expected_sha256:
        raise ValueError("Guest preparation bundle changed.")
    bundle = json.loads(raw.decode("ascii"))
    if type(bundle) is not dict or bundle.keys() != {"assignment", "profile", "units"}:
        raise ValueError("Invalid guest preparation bundle.")
    files = {}
    for name in ("assignment", "profile"):
        value = bundle[name]
        encoded = json.dumps(value, sort_keys=True, separators=(",", ":")).encode(
            "ascii"
        )
        if type(value) is not dict or len(encoded) > 16384:
            raise ValueError("Invalid guest configuration file.")
        files[f"{KEY_DIRECTORY}/{name}.json"] = encoded
    units = bundle["units"]
    if type(units) is not dict or not 2 <= len(units) <= 129:
        raise ValueError("Invalid guest accounting units.")
    slices = []
    for name, value in units.items():
        if name == DROP_IN:
            continue
        if (
            not re.fullmatch(r"jv[a-f0-9]{32}\.slice", name)
            or type(value) is not str
            or not re.fullmatch(
                r"\[Unit\]\nDescription=Jarvis single invocation accounting\n"
                r"\[Slice\]\nCPUAccounting=yes\nMemoryAccounting=yes\nTasksAccounting=yes\n"
                r"CPUQuota=[1-4]00%\nMemoryMax=[1-9][0-9]{0,11}\nTasksMax=[1-9][0-9]{0,5}\n",
                value,
            )
        ):
            raise ValueError("Unexpected systemd accounting instruction.")
        slices.append(name)
        files[f"{SYSTEMD_DIRECTORY}/{name}"] = value.encode("ascii")
    required = " ".join(sorted(slices))
    expected = (
        f"[Unit]\nRequires={required}\nAfter={required}\n[Service]\nRestart=no\n"
        "LoadCredential=assignment.json:/etc/jarvis-validation/assignment.json\n"
        "LoadCredential=command.key:/etc/jarvis-validation/command.key\n"
        "LoadCredential=observation.key:/etc/jarvis-validation/observation.key\n"
        "LoadCredential=boot.key:/etc/jarvis-validation/boot.key\n"
    )
    if not slices or units.get(DROP_IN) != expected:
        raise ValueError("Unexpected guest service drop-in.")
    files[f"{SYSTEMD_DIRECTORY}/{DROP_IN}"] = expected.encode("ascii")
    return files


def reserve(template, expected_sha256, output, *, bundle=None, bundle_sha256=None):
    if (bundle is None) != (bundle_sha256 is None):
        raise ValueError(
            "Guest preparation bundle and SHA-256 must be supplied together."
        )
    configuration = {} if bundle is None else read_bundle(bundle, bundle_sha256)
    clone(template, expected_sha256, output)
    if not re.search(
        r"^Block size:\s+4096\s*$", debugfs(output, "-R", "stats"), re.MULTILINE
    ):
        raise ValueError("Unsupported guest partition block size.")
    original = debugfs(output, "-R", f"ls -p {KEY_DIRECTORY}")
    if re.findall(r"^/\d+/[^/]+/[^/]+/[^/]+/([^/]+)/", original, re.MULTILINE) != [
        ".",
        "..",
    ]:
        raise ValueError(
            "Guest credential directory is already assigned or unavailable."
        )
    with TemporaryDirectory(prefix="jarvis-guest-slots-") as temporary:
        scratch = Path(temporary)
        commands = []
        if configuration:
            commands.append(f"mkdir {SYSTEMD_DIRECTORY}/jarvis-validation.service.d")
        contents = {
            **configuration,
            **{
                f"{KEY_DIRECTORY}/{name}": slot_marker(name)
                for name in CREDENTIAL_NAMES
            },
        }
        for index, (path, content) in enumerate(contents.items()):
            item = scratch / str(index)
            item.write_bytes(content)
            mode = "0100400" if path.startswith(f"{KEY_DIRECTORY}/") else "0100444"
            commands.extend(
                (f"write {item} {path}", f"set_inode_field {path} mode {mode}")
            )
        if configuration:
            commands.append(
                f"symlink {WANTS_DIRECTORY}/jarvis-validation.service ../jarvis-validation.service"
            )
        command_file = scratch / "reserve"
        command_file.write_text("\n".join(commands) + "\n", encoding="ascii")
        debugfs(output, "-w", "-f", str(command_file))
        for index, (path, expected) in enumerate(configuration.items()):
            readback = scratch / f"readback-{index}"
            debugfs(output, "-R", f"dump {path} {readback}")
            if readback.read_bytes() != expected:
                raise ValueError("Assigned guest configuration readback changed.")
            inode = debugfs(output, "-R", f"stat {path}")
            mode = "0400" if path.startswith(f"{KEY_DIRECTORY}/") else "0444"
            if not re.search(
                rf"Type: regular\s+Mode:\s+{mode}\b", inode
            ) or not re.search(r"User:\s+0\s+Group:\s+0\b", inode):
                raise ValueError("Unexpected assigned configuration ownership.")

    offsets = {}
    for name in CREDENTIAL_NAMES:
        path = f"{KEY_DIRECTORY}/{name}"
        inode = debugfs(output, "-R", f"stat {path}")
        if (
            not re.search(r"Type: regular\s+Mode:\s+0400\b", inode)
            or not re.search(
                r"User:\s+0\s+Group:\s+0\s+Project:\s+0\s+Size:\s+32\b", inode
            )
            or not re.search(r"^Links:\s+1\b", inode, re.MULTILINE)
        ):
            raise ValueError("Unexpected guest credential inode.")
        block = debugfs(output, "-R", f"blocks {path}").strip()
        if not re.fullmatch(r"[1-9][0-9]*", block):
            raise ValueError("Guest credential file does not occupy exactly one block.")
        offsets[name] = int(block) * BLOCK_SIZE

    size = output.stat().st_size
    validate_slots(offsets, size)
    enabled = "jarvis-validation.service" in debugfs(
        output, "-R", f"ls -p {WANTS_DIRECTORY}"
    )
    if enabled != bool(configuration):
        raise ValueError("Unexpected guest validation service enablement.")
    if enabled and 'Fast link dest: "../jarvis-validation.service"' not in debugfs(
        output, "-R", f"stat {WANTS_DIRECTORY}/jarvis-validation.service"
    ):
        raise ValueError("Unexpected guest validation service link target.")
    subprocess.run(
        ["/usr/sbin/e2fsck", "-fn", str(output)],
        capture_output=True,
        timeout=120,
        check=True,
        env={"LC_ALL": "C"},
    )
    with output.open("rb") as image:
        for name, offset in offsets.items():
            image.seek(offset)
            if image.read(KEY_SIZE) != slot_marker(name):
                raise ValueError(
                    "Guest credential file does not match its registered block."
                )
        image.seek(0)
        digest = file_digest(image, "sha256").hexdigest()
    return {
        "imageSha256": digest,
        "imageByteCount": size,
        "templateSha256": expected_sha256,
        "offsets": offsets,
        "state": "assigned-reservations" if configuration else "inert-reservations",
        "bundleSha256": bundle_sha256,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("template", type=Path)
    parser.add_argument("template_sha256")
    parser.add_argument("output", type=Path)
    parser.add_argument("layout", type=Path)
    parser.add_argument("--bundle", type=Path)
    parser.add_argument("--bundle-sha256")
    args = parser.parse_args()
    if args.layout.exists():
        raise FileExistsError("Guest slot layout already exists.")
    layout = reserve(
        args.template,
        args.template_sha256,
        args.output,
        bundle=args.bundle,
        bundle_sha256=args.bundle_sha256,
    )
    raw = (json.dumps(layout, sort_keys=True, separators=(",", ":")) + "\n").encode(
        "ascii"
    )
    with args.layout.open("xb") as outcome:
        outcome.write(raw)
        outcome.flush()
        os.fsync(outcome.fileno())
    print(f"Image SHA-256 {layout['imageSha256']}")
    print(f"Layout SHA-256 {sha256(raw).hexdigest()}")


if __name__ == "__main__":
    main()
