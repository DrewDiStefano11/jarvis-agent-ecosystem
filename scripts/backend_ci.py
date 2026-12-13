"""Serial, isolated backend CI commands. Run from any working directory."""

from __future__ import annotations

import argparse
import io
import json
import math
import os
import re
import stat
import subprocess
import sys
import tempfile
import time
from hashlib import sha256
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
API = ROOT / "apps" / "api"
MANIFEST = ROOT / "scripts" / "backend_ci_shards.json"
SHARDS = ("runtime", "autonomy", "models", "system")
PHASES = ("setup", "call", "teardown")
OUTCOMES = ("passed", "skipped", "failed")
MAX_PROGRESS_BYTES = 8 * 1024 * 1024
MAX_PROGRESS_RECORDS = 80_000
MAX_FAILURES_SHOWN = 32
SOURCE_FIELDS = {
    "repository_id",
    "run_id",
    "run_attempt",
    "checkout_sha",
    "checkout_tree_sha",
    "event_sha",
    "pr_head_sha",
}


def validate_hosted_source(value):
    if not isinstance(value, dict) or set(value) != SOURCE_FIELDS:
        raise ValueError("Invalid hosted source shape")
    if any(
        type(value[key]) is not int or not 1 <= value[key] < 10**18
        for key in ("repository_id", "run_id", "run_attempt")
    ):
        raise ValueError("Invalid hosted run identity")
    revisions = ["checkout_sha", "checkout_tree_sha", "event_sha"]
    if value["pr_head_sha"] is not None:
        revisions.append("pr_head_sha")
    if any(
        not isinstance(value[key], str) or not re.fullmatch(r"[a-f0-9]{40}", value[key])
        for key in revisions
    ):
        raise ValueError("Invalid hosted source revision")
    return value


def capture_hosted_source(env):
    """Capture the actual clean checkout separately from the event and PR revisions."""
    if env.get("GITHUB_ACTIONS") != "true":
        return None
    git_env = dict(env, GIT_OPTIONAL_LOCKS="0")
    try:
        checkout, tree = subprocess.run(
            ["git", "rev-parse", "HEAD", "HEAD^{tree}"],
            cwd=ROOT,
            env=git_env,
            capture_output=True,
            text=True,
            timeout=5,
            check=True,
        ).stdout.split()
        status = subprocess.run(
            ["git", "status", "--porcelain", "--untracked-files=normal"],
            cwd=ROOT,
            env=git_env,
            capture_output=True,
            text=True,
            timeout=5,
            check=True,
        )
        if status.stdout:
            return None
        return validate_hosted_source(
            {
                "repository_id": int(env["GITHUB_REPOSITORY_ID"]),
                "run_id": int(env["GITHUB_RUN_ID"]),
                "run_attempt": int(env["GITHUB_RUN_ATTEMPT"]),
                "checkout_sha": checkout,
                "checkout_tree_sha": tree,
                "event_sha": env["GITHUB_SHA"],
                "pr_head_sha": env.get("JARVIS_CI_PR_HEAD_SHA") or None,
            }
        )
    except (OSError, subprocess.SubprocessError, ValueError, KeyError):
        return None


def load_shards(api: Path = API, manifest: Path = MANIFEST) -> dict[str, list[str]]:
    groups = json.loads(manifest.read_text(encoding="utf-8"))
    if set(groups) != set(SHARDS):
        raise ValueError(f"Expected shard names: {SHARDS}")
    assigned = [name for group in groups.values() for name in group]
    discovered = {
        path.relative_to(api).as_posix()
        for path in (api / "tests").rglob("*.py")
        if path.name.startswith("test_") or path.name.endswith("_test.py")
    }
    if len(assigned) != len(set(assigned)):
        raise ValueError("Duplicate test file assignments")
    if set(assigned) != discovered:
        raise ValueError(
            f"Shard coverage mismatch: missing={sorted(discovered - set(assigned))}, "
            f"stale={sorted(set(assigned) - discovered)}"
        )
    if any(not names for names in groups.values()):
        raise ValueError("Empty shard")
    return groups


def terminate_descendants(processes: list) -> list:
    import psutil

    terminated = []
    for child in reversed(processes):
        try:
            # is_running checks creation time as well as PID. An old record may
            # now refer to an exited process or a PID recycled by Windows.
            if child.is_running():
                child.kill()
                terminated.append(child)
        except psutil.NoSuchProcess:
            pass
    return terminated


def wait_for_descendants(processes: list, timeout: float = 5) -> None:
    # psutil.wait_procs calls wait() on raw PIDs before checking identity. On
    # Windows an exited/recycled PID can make OpenProcess return AccessDenied.
    # Poll only identity-checked records we actually killed instead.
    deadline = time.monotonic() + timeout
    while alive := [child for child in processes if child.is_running()]:
        if time.monotonic() >= deadline:
            raise RuntimeError(
                f"Tracked descendants survived cleanup: {[child.pid for child in alive]}"
            )
        time.sleep(0.05)


def run_command(
    command: list[str],
    *,
    env: dict[str, str],
    log: Path,
    inactivity_timeout: float,
    source: dict | None = None,
) -> int:
    """Stream a durable log and stop inactive commands, including interpreter shutdown.

    Track only this command's descendants, using psutil's PID-reuse protection.
    Clean up survivors after failure or success; never inspect unrelated runtimes.
    """
    import psutil

    started = time.monotonic()
    last_activity = started
    descendants: dict[int, psutil.Process] = {}
    timed_out = False
    with (
        log.open("w", encoding="utf-8") as output,
        log.open(encoding="utf-8", errors="replace") as reader,
    ):
        process = subprocess.Popen(
            command, cwd=API, env=env, stdout=output, stderr=subprocess.STDOUT
        )
        try:
            parent = psutil.Process(process.pid)
        except psutil.NoSuchProcess:
            parent = None
        try:
            while process.poll() is None:
                try:
                    for child in parent.children(recursive=True) if parent else []:
                        descendants[child.pid] = child
                except psutil.NoSuchProcess:
                    pass
                chunk = reader.read()
                if chunk:
                    last_activity = time.monotonic()
                    print(chunk, end="", flush=True)
                if time.monotonic() - last_activity > inactivity_timeout:
                    timed_out = True
                    print(
                        f"COMMAND INACTIVITY TIMEOUT after {inactivity_timeout}s without output: {command}",
                        flush=True,
                    )
                    break
                time.sleep(0.2)
        finally:
            # The timeout plugin can exit without fixture teardown. Discard this
            # command's process tree instead of resuming tests against its SQLite state.
            if process.poll() is None:
                try:
                    for child in parent.children(recursive=True) if parent else []:
                        descendants[child.pid] = child
                except psutil.NoSuchProcess:
                    pass
            try:
                terminated = terminate_descendants(list(descendants.values()))
            finally:
                # A genuine descendant permission error must still stop the
                # pytest command; never leave it running against abandoned state.
                if process.poll() is None:
                    process.kill()
                process.wait(timeout=10)
            wait_for_descendants(terminated)
            chunk = reader.read()
            if chunk:
                last_activity = time.monotonic()
                print(chunk, end="", flush=True)
    elapsed = time.monotonic() - started
    print(
        f"COMMAND COMPLETE: {elapsed:.2f}s; exit={process.returncode}; timeout={timed_out}",
        flush=True,
    )
    progress_sha256 = None
    if source is not None:
        if capture_hosted_source(env) == source:
            try:
                progress, _ = read_diagnostic_artifact(
                    log.parent / "progress.jsonl", MAX_PROGRESS_BYTES
                )
                progress_sha256 = sha256(progress).hexdigest()
            except (OSError, ValueError):
                pass
        if progress_sha256 is None:
            source = None
    log.with_suffix(".json").write_text(
        json.dumps(
            {
                "command": command,
                "elapsed": elapsed,
                "exitstatus": process.returncode,
                "timed_out": timed_out,
                "timeout_kind": "inactivity" if timed_out else None,
                "inactivity_timeout_seconds": inactivity_timeout,
                "last_output_elapsed": last_activity - started,
                "source": source,
                "progress_sha256": progress_sha256,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return 124 if timed_out else process.returncode


def pytest_command(
    files: list[str], artifacts: Path, *, collect: bool = False
) -> list[str]:
    command = [
        sys.executable,
        "-m",
        "pytest",
        *files,
        "-vv",
        "--durations=50",
        "--timeout=300",
        "--timeout-method=thread",
        "-p",
        "backend_ci_plugin",
        f"--junitxml={artifacts / 'junit.xml'}",
    ]
    if collect:
        command.append("--collect-only")
    return command


def migrations(artifacts: Path, env: dict[str, str]) -> int:
    from sqlalchemy.engine import make_url

    # The database exists only for this invocation and is never cached/uploaded.
    with tempfile.TemporaryDirectory(prefix="jarvis-ci-migrations-") as directory:
        normalized = (Path(directory) / "blank.db").as_posix()
        env = dict(env, JARVIS_DATABASE_URL="sqlite:///" + normalized)
        if make_url(env["JARVIS_DATABASE_URL"]).database != normalized:
            raise ValueError("SQLite URL did not preserve the absolute path")
        for index, args in enumerate(
            [
                ["upgrade", "head"],
                ["current"],
                ["history"],
                ["downgrade", "20260729_04"],
                ["upgrade", "head"],
            ]
        ):
            print(f"MIGRATION PHASE {index}: {' '.join(args)}", flush=True)
            result = run_command(
                [sys.executable, "-m", "alembic", *args],
                env=env,
                log=artifacts / f"migration-{index}.log",
                inactivity_timeout=120,
            )
            if result:
                return result
    return 0


def verify_coverage(artifacts: Path) -> int:
    """Prove the collected node-ID union matches full collection exactly once."""
    expected = json.loads(
        (artifacts / "backend-collection" / "collected.json").read_text(
            encoding="utf-8"
        )
    )
    actual = []
    groups = load_shards()
    for shard in SHARDS:
        nodes = json.loads(
            (artifacts / f"backend-{shard}" / "collected.json").read_text(
                encoding="utf-8"
            )
        )
        if any(node.split("::", 1)[0] not in groups[shard] for node in nodes):
            raise ValueError(f"Unexpected file in {shard} collection artifact")
        actual.extend(nodes)
    if len(actual) != len(set(actual)) or len(expected) != len(set(expected)):
        raise ValueError("Duplicate collected node IDs")
    if set(actual) != set(expected):
        raise ValueError(
            f"Collected node-ID coverage mismatch: missing={sorted(set(expected) - set(actual))}, unexpected={sorted(set(actual) - set(expected))}"
        )
    print(
        f"Full backend coverage verified: {len(actual)} unique collected tests across {len(SHARDS)} shards"
    )
    return 0


def read_diagnostic_artifact(path: Path, maximum: int) -> tuple[bytes, int]:
    if not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError("Expected a regular artifact file")
    with path.open("rb") as source:
        before = os.fstat(source.fileno())
        data = source.read(maximum + 1)
        after = os.fstat(source.fileno())
    if (
        len(data) > maximum
        or before.st_size != len(data)
        or before.st_mtime_ns != after.st_mtime_ns
        or after.st_size != before.st_size
    ):
        raise ValueError("Artifact exceeds its bound or changed while reading")
    return data, after.st_mtime_ns


def nonnegative_seconds(value) -> bool:
    return (
        type(value) in (int, float)
        and 0 <= value <= sys.float_info.max
        and math.isfinite(value)
    )


def read_runner(artifacts: Path) -> tuple[dict, int]:
    data, modified = read_diagnostic_artifact(artifacts / "pytest.json", 65_536)
    outcome = json.loads(data)
    if not isinstance(outcome, dict):
        raise TypeError("Expected a runner outcome object")
    command = outcome.get("command")
    timed_out = outcome.get("timed_out")
    if (
        not isinstance(command, list)
        or command[1:3] != ["-m", "pytest"]
        or not all(isinstance(arg, str) for arg in command)
        or type(outcome.get("exitstatus")) is not int
        or type(timed_out) is not bool
        or outcome.get("timeout_kind") != ("inactivity" if timed_out else None)
        or not nonnegative_seconds(outcome.get("elapsed"))
    ):
        raise ValueError("Invalid pytest runner outcome")
    if outcome.get("source") is not None:
        validate_hosted_source(outcome["source"])
        progress_sha256 = outcome.get("progress_sha256")
        if not isinstance(progress_sha256, str) or not re.fullmatch(
            r"[a-f0-9]{64}", progress_sha256
        ):
            raise ValueError("Hosted source requires a bound progress digest")
    return outcome, modified


class ShardProgress:
    def __init__(self) -> None:
        self.shard = None
        self.elapsed = 0
        self.collected = None
        self.exitstatus = None
        self.nodeid = None
        self.pending = None
        self.reports: dict[str, str] = {}
        self.seen: set[str] = set()
        self.counts = dict.fromkeys(OUTCOMES, 0)
        self.failures: list[dict[str, str]] = []
        self.failure_count = 0

    def record(self, record) -> None:
        if not isinstance(record, dict) or self.exitstatus is not None:
            raise ValueError("Invalid progress record")
        shard, elapsed, phase = (
            record.get(key) for key in ("shard", "elapsed", "phase")
        )
        if (
            shard not in (*SHARDS, "check")
            or (self.shard is not None and shard != self.shard)
            or not nonnegative_seconds(elapsed)
            or elapsed < self.elapsed
        ):
            raise ValueError("Inconsistent progress sequence")
        self.shard, self.elapsed = shard, elapsed
        if phase == "collected":
            count = record.get("count")
            if self.collected is not None or type(count) is not int or count < 0:
                raise ValueError("Invalid collection count")
            self.collected = count
            return
        if phase == "sessionfinish":
            exitstatus = record.get("exitstatus")
            if type(exitstatus) is not int or not 0 <= exitstatus <= 5:
                raise ValueError("Invalid pytest session status")
            self.exitstatus = exitstatus
            return
        nodeid = record.get("nodeid")
        if (
            self.shard == "check"
            or self.collected is None
            or not isinstance(nodeid, str)
            or not 1 <= len(nodeid) <= 4096
        ):
            raise ValueError("Invalid test identity")
        if phase == "start":
            if (
                self.nodeid is not None
                or nodeid in self.seen
                or len(self.seen) >= self.collected
            ):
                raise ValueError("Unexpected test start")
            self.seen.add(nodeid)
            self.nodeid = nodeid
            self.reports.clear()
            return
        setup = self.reports.get("setup")
        expected = (
            "setup"
            if setup is None
            else "call"
            if setup == "passed" and "call" not in self.reports
            else "teardown"
        )
        if nodeid != self.nodeid or self.pending not in (None, expected):
            raise ValueError("Unexpected test phase")
        if phase == expected + "_start" and self.pending is None:
            self.pending = expected
            return
        outcome = record.get("outcome")
        if phase != expected or outcome not in OUTCOMES:
            raise ValueError("Unexpected phase report")
        self.pending = None
        self.reports[phase] = outcome
        if outcome == "failed":
            self.failure_count += 1
            if len(self.failures) < MAX_FAILURES_SHOWN:
                self.failures.append({"nodeid": nodeid, "phase": phase})
        if phase == "teardown":
            # These are per-test phase outcomes, rather than pytest's terminal
            # totals. The plugin does not distinguish an xfail from a skip.
            values = self.reports.values()
            result = next(
                outcome for outcome in reversed(OUTCOMES) if outcome in values
            )
            self.counts[result] += 1
            self.nodeid = None


def diagnose(artifacts: Path) -> dict:
    """Summarize bounded runner and flushed phase artifacts without editing them."""
    runner, runner_modified, progress_modified = None, None, None
    progress_sha256 = None
    progress = ShardProgress()
    issues = []
    try:
        runner, runner_modified = read_runner(artifacts)
    except FileNotFoundError:
        issues.append("runner_artifact_missing")
    except (OSError, TypeError, ValueError, RecursionError):
        issues.append("runner_artifact_invalid")
    try:
        data, progress_modified = read_diagnostic_artifact(
            artifacts / "progress.jsonl", MAX_PROGRESS_BYTES
        )
        progress_sha256 = sha256(data).hexdigest()
        for index, line in enumerate(io.BytesIO(data)):
            if (
                index >= MAX_PROGRESS_RECORDS
                or len(line) > 16_384
                or not line.endswith(b"\n")
            ):
                raise ValueError("Invalid progress record length")
            progress.record(json.loads(line))
    except FileNotFoundError:
        issues.append("progress_artifact_missing")
    except (OSError, ValueError, RecursionError):
        issues.append("progress_artifact_invalid")

    mode = None
    if runner is not None:
        mode = "collection" if "--collect-only" in runner["command"] else "execution"
        if progress_modified is not None and (
            progress_modified > runner_modified
            or progress.elapsed > runner["elapsed"]
            or (
                progress.shard is not None
                and (progress.shard == "check") != (mode == "collection")
            )
        ):
            issues.append("artifacts_inconsistent")
            # They may be from separate attempts. Do not attribute either
            # attempt's status or phase evidence to the other.
            runner, progress = None, ShardProgress()
    source = runner.get("source") if runner is not None else None
    if source is not None and progress_sha256 != runner["progress_sha256"]:
        issues.append("progress_binding_unverified")
        source, progress = None, ShardProgress()

    timeout_location = None
    counts = None
    if runner is not None and runner["timed_out"]:
        status = "runner_inactivity_timeout"
        timeout_location = (
            "unknown"
            if issues
            else "after_sessionfinish"
            if progress.exitstatus is not None
            else progress.pending or "before_sessionfinish"
        )
    elif issues or runner is None:
        status = "incomplete"
    elif runner["exitstatus"] not in (0, 1) or (
        progress.exitstatus is not None and runner["exitstatus"] != progress.exitstatus
    ):
        status = "abnormal_exit"
    elif (
        progress.exitstatus is None
        or progress.collected is None
        or progress.nodeid is not None
    ):
        status = "incomplete"
    elif mode == "collection":
        status = "collection_only" if progress.exitstatus == 0 else "abnormal_exit"
    elif (
        not progress.collected
        or sum(progress.counts.values()) != progress.collected
        or bool(progress.counts["failed"]) != bool(progress.exitstatus)
    ):
        status = "incomplete"
    else:
        counts = progress.counts
        if counts["failed"]:
            status = "test_failure"
        elif not counts["passed"]:
            status = "all_skipped"
        else:
            status = "passed"

    return {
        "status": status,
        "mode": mode,
        "shard": progress.shard,
        "runner_exitstatus": runner["exitstatus"] if runner is not None else None,
        "source": source,
        "session_exitstatus": progress.exitstatus,
        "timeout_location": timeout_location,
        "last_active_test": progress.nodeid,
        "last_active_phase": progress.pending,
        "collected": progress.collected,
        "test_counts": counts,
        "failure_count": progress.failure_count,
        "failures": progress.failures,
        "issues": issues,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "shard", choices=(*SHARDS, "check", "migrations", "verify", "diagnose")
    )
    parser.add_argument("--artifacts", type=Path)
    args = parser.parse_args()
    if args.shard == "diagnose":
        if args.artifacts is None:
            parser.error("diagnose requires --artifacts")
        report = diagnose(args.artifacts)
        print(json.dumps(report, ensure_ascii=True))
        return 0 if report["status"] == "passed" else 1
    artifacts = (
        args.artifacts or ROOT / ".local" / "backend-ci" / args.shard
    ).resolve()
    artifacts.mkdir(parents=True, exist_ok=True)
    if args.shard == "verify":
        return verify_coverage(artifacts)
    env = dict(os.environ, PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8")
    if args.shard == "migrations":
        return migrations(artifacts, env)
    groups = load_shards()
    env["PYTHONPATH"] = str(ROOT / "scripts") + os.pathsep + env.get("PYTHONPATH", "")
    env["BACKEND_CI_ARTIFACTS"] = str(artifacts)
    env["BACKEND_CI_SHARD"] = args.shard
    files = ["."] if args.shard == "check" else groups[args.shard]
    print(f"SHARD {args.shard}: {len(files)} selection paths", flush=True)
    # Each invocation gets a new temp tree; neither runtime state nor a previous
    # failed test database is reused. Pytest owns isolated per-test subdirectories.
    with tempfile.TemporaryDirectory(prefix=f"jarvis-ci-{args.shard}-") as directory:
        command = pytest_command(files, artifacts, collect=args.shard == "check")
        command.append(f"--basetemp={Path(directory) / 'pytest'}")
        # A reused directory must not mix a previous invocation's completed
        # evidence with a failure before this invocation starts recording.
        (artifacts / "pytest.json").write_text("", encoding="utf-8")
        (artifacts / "progress.jsonl").write_text("", encoding="utf-8")
        return run_command(
            command,
            env=env,
            log=artifacts / "pytest.log",
            inactivity_timeout=1500,
            source=capture_hosted_source(env),
        )


if __name__ == "__main__":
    raise SystemExit(main())
