"""Bounded detached application updates. No build hooks, merges or database restore."""

import os
import re
import subprocess
from contextlib import ExitStack
from pathlib import Path

from pydantic import Field, model_validator

from app.core.errors import DomainError
from app.models.self_build import Contract, Digest, Identifier
from app.routine_changes import Change, routine_path
from app.routine_deployment import _check, _validate
from app.runtime_supervisor.backup import create_backup
from app.runtime_supervisor.backup_verification import verify_backup
from app.self_build.git_image import pinned_image
from app.tool_execution.filesystem import check_stat


class ReleasePins(Contract):
    repository: Path
    repository_identity: str = Field(
        pattern=r"^github\.com/[a-z0-9][a-z0-9_-]{0,99}/[a-z0-9][a-z0-9._-]{0,99}$"
    )
    repository_id: int = Field(strict=True, gt=0)
    git: Path
    git_sha256: Digest
    git_config_sha256: Digest
    schema_revision: Identifier
    allowed_paths: tuple[str, ...] = Field(min_length=1, max_length=32)
    autocrlf: bool = Field(default=False, strict=True)
    credential_helper: Path | None = None
    helper_sha256: Digest | None = None

    @model_validator(mode="after")
    def enrolled(self):
        if (
            (self.credential_helper is None) != (self.helper_sha256 is None)
            or len(set(self.allowed_paths)) != len(self.allowed_paths)
            or not all(routine_path(path) for path in self.allowed_paths)
        ):
            raise ValueError("invalid application release scope")
        for path in (self.repository, self.git, self.credential_helper):
            if path and (
                not path.is_absolute() or path.drive.startswith("\\\\") or ".." in path.parts
            ):
                raise ValueError("absolute local paths are required")
        return self


def deployment_backup(config, pins, candidate):
    _check(config.repository == pins.repository)
    saved = create_backup(config, preserve_existing=True)
    checked = verify_backup(config, saved["backupFile"])
    _check(
        saved["gitSha"] == candidate.code.base_sha
        and checked["valid"] is True
        and not saved["retentionRemoved"]
        and saved["sha256"] == checked["sha256"]
        and checked["alembicRevision"] == saved["alembicRevision"] == pins.schema_revision,
        "ROUTINE_RECOVERY_POINT_INVALID",
    )
    return checked["sha256"]


def _git_environment():
    env = {
        name: os.environ[name]
        for name in ("SystemRoot", "WINDIR", "TMP", "TEMP", "LOCALAPPDATA", "USERPROFILE")
        if name in os.environ
    }
    env.update(
        {
            "GIT_TERMINAL_PROMPT": "0",
            "GCM_INTERACTIVE": "Never",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_NO_REPLACE_OBJECTS": "1",
            "GIT_OPTIONAL_LOCKS": "0",
            "GIT_ALLOW_PROTOCOL": "https",
            "GIT_ATTR_NOSYSTEM": "1",
        }
    )
    if os.name == "nt":
        env["PATH"] = str(Path(env["SystemRoot"]) / "System32")
    return env


class LocalCheckout:
    """Only a clean detached checkout whose configuration and Git image are pinned."""

    def __init__(self, pins):
        self.pins = ReleasePins.model_validate(pins.model_dump())
        self.allowed_paths = pins.allowed_paths
        self.path = pins.repository

    def _run(self, *args, fetch=False, before_effect=None):
        git = self.pins.git
        cfg = self.path / ".git" / "config"
        command = [
            str(git),
            "--no-pager",
            "--no-replace-objects",
            "-c",
            "core.hooksPath=" + os.devnull,
            "-c",
            "core.fsmonitor=false",
            "-c",
            "core.autocrlf=" + str(self.pins.autocrlf).lower(),
            "-c",
            "core.untrackedCache=false",
            "-c",
            "core.pager=",
            "-c",
            "credential.helper=",
            "-c",
            "http.followRedirects=false",
            "-c",
            "maintenance.auto=false",
            "-c",
            "gc.auto=0",
            "-c",
            "submodule.recurse=false",
        ]
        try:
            with ExitStack() as stack:
                launch = stack.enter_context(pinned_image(git, self.pins.git_sha256))
                stack.enter_context(pinned_image(cfg, self.pins.git_config_sha256))
                if fetch and self.pins.credential_helper is not None:
                    helper = self.pins.credential_helper
                    _check(
                        os.name == "nt"
                        and re.fullmatch(
                            r"[a-zA-Z]:/[a-zA-Z0-9 ._/-]+/git-credential-manager\.exe",
                            helper.as_posix(),
                        )
                    )
                    stack.enter_context(pinned_image(helper, self.pins.helper_sha256))
                    command.extend(["-c", 'credential.helper="' + helper.as_posix() + '"'])
                if before_effect is not None:
                    before_effect()
                result = subprocess.run(
                    [*command, *args],
                    **launch,
                    cwd=self.path,
                    env=_git_environment(),
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    timeout=120 if fetch else 30,
                    check=True,
                )
                _check(len(result.stdout) <= 2_000_000)
                return result.stdout
        except (OSError, subprocess.SubprocessError):
            raise DomainError(
                "ROUTINE_CHECKOUT_INVALID", "Registered checkout unavailable.", 409
            ) from None

    def _one(self, *args):
        return self._run(*args).decode("utf-8").strip()

    def _configuration(self):
        for file in (
            "objects/info/alternates",
            "objects/info/http-alternates",
            "info/grafts",
            "info/attributes",
            "shallow",
            "config.worktree",
        ):
            _check(not os.path.lexists(self.path / ".git" / file))
        keys = self._one("config", "--local", "--no-includes", "--name-only", "--list").splitlines()
        allowed = re.compile(
            r"core\.(?:repositoryformatversion|filemode|bare|logallrefupdates|symlinks|ignorecase|autocrlf)"
            r"|branch\..+\.(?:remote|merge)|user\.(?:name|email)|commit\.gpgsign|remote\.origin\.(?:url|fetch)"
        )
        _check(all(allowed.fullmatch(key) for key in keys), "ROUTINE_GIT_CONFIG_CHANGED")
        url = self._one(
            "config", "--local", "--no-includes", "--get-all", "remote.origin.url"
        ).lower()
        _check(
            url in {"https://" + self.pins.repository_identity + ending for ending in ("", ".git")}
        )

    def require_position(self, *revisions):
        self._configuration()
        current = self._one("rev-parse", "--verify", "HEAD")
        _check(
            current in revisions
            and self._one("rev-parse", "--abbrev-ref", "HEAD") == "HEAD"
            and not self._run("status", "--porcelain=v1", "-z", "--untracked-files=all")
            and all(
                entry.startswith(b"H ")
                for entry in self._run("ls-files", "-v", "-z").split(b"\0")
                if entry
            ),
            "ROUTINE_DIRTY_OR_STALE_CHECKOUT",
        )
        return current

    def fetch(self, candidate):
        self.require_position(candidate.code.base_sha)
        _check(candidate.code.repository_identity == self.pins.repository_identity)
        self._run(
            "fetch",
            "--no-tags",
            "--no-write-fetch-head",
            "--no-recurse-submodules",
            "--no-auto-maintenance",
            "https://" + self.pins.repository_identity + ".git",
            "refs/heads/main",
            fetch=True,
        )
        _validate(self, candidate)

    def changes(self, candidate):
        from app.routine_deployment import ApplicationRelease

        candidate = ApplicationRelease.model_validate(candidate.model_dump(mode="json"))
        code = candidate.code
        current = self.require_position(code.base_sha, candidate.revision)
        _check(
            candidate.repository_id == self.pins.repository_id
            and code.repository_identity == self.pins.repository_identity
            and self._one("rev-list", "-1", "--parents", candidate.revision).split()
            == [candidate.revision, code.base_sha, code.head_sha]
            and self._one("rev-list", "-1", "--parents", code.head_sha).split()
            == [code.head_sha, code.base_sha]
            and self._one("rev-parse", candidate.revision + "^{tree}") == candidate.tree
            and self._one("rev-parse", code.head_sha + "^{tree}") == candidate.tree,
            "ROUTINE_RELEASE_TREE_MISMATCH",
        )
        entries = self._run(
            "diff",
            "--no-ext-diff",
            "--no-textconv",
            "--no-renames",
            "--ignore-submodules=none",
            "--raw",
            "--no-abbrev",
            "-z",
            code.base_sha,
            candidate.revision,
            "--",
        ).split(b"\0")
        _check(
            1 <= len(code.changes) <= 10
            and len(entries) == len(code.changes) * 2 + 1
            and entries[-1] == b""
        )
        measured = []
        for raw, path_bytes in zip(entries[:-1:2], entries[1:-1:2], strict=True):
            match = re.fullmatch(rb":100644 100644 ([a-f0-9]{40}) ([a-f0-9]{40}) M", raw)
            path = path_bytes.decode("utf-8")
            _check(match and path in self.allowed_paths and routine_path(path))
            blobs = []
            for oid in match.groups():
                name = oid.decode("ascii")
                _check(0 < int(self._one("cat-file", "-s", name)) <= 65536)
                blobs.append(self._run("cat-file", "blob", name))
            expected = blobs[0 if current == code.base_sha else 1]
            target = self.path / path
            for parent in target.parents:
                if parent == self.path:
                    break
                check_stat(parent.lstat(), directory=True, internal=True)
            check_stat(target.lstat(), directory=False, internal=True)
            _check(
                target.stat().st_size <= 131072
                and target.read_bytes()
                in (
                    expected,
                    expected.replace(b"\n", b"\r\n") if self.pins.autocrlf else expected,
                ),
                "ROUTINE_WORKTREE_CHANGED",
            )
            measured.append(Change(path, *blobs, "100644", "100644"))
        return measured

    def switch(self, candidate, revision, *, before_effect=None):
        _check(revision in {candidate.revision, candidate.code.base_sha})
        _validate(self, candidate)
        current = self.require_position(candidate.code.base_sha, candidate.revision)
        if current != revision:
            self._run(
                "switch",
                "--detach",
                "--no-overwrite-ignore",
                "--no-recurse-submodules",
                revision,
                before_effect=before_effect,
            )
        self.require_position(revision)
        _validate(self, candidate)
