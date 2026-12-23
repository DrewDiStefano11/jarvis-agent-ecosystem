"""A real isolated detached installation, including rollback and backup retention."""

import os
import shutil
import subprocess
from dataclasses import replace
from hashlib import sha256
from pathlib import Path

import pytest

from app.core.errors import DomainError
from app.routine_changes import Risk
from app.routine_deployment import _validate
from app.runtime_supervisor.backup import create_backup
from app.runtime_supervisor.backup_verification import verify_backup
from app.runtime_supervisor.io import ensure_runtime_home
from app.runtime_supervisor.release_checkout import LocalCheckout, ReleasePins, deployment_backup
from tests.test_routine_changes import DOC, change
from tests.test_routine_deployment import release
from tests.test_runtime_supervisor import create_database, make_config
from tests.test_task_leases import database_url


def test_rollout_backup_is_verified_and_never_rotates_existing_backups(tmp_path):
    config = replace(make_config(tmp_path), backup_retention_count=1)
    ensure_runtime_home(config.runtime_home, config.repository)
    create_database(config)
    first = create_backup(config)
    second = create_backup(config, preserve_existing=True)
    assert second["retentionRemoved"] == []
    for item in (first, second):
        assert verify_backup(config, item["backupFile"])["valid"]


@pytest.fixture
def installed(tmp_path):
    config = replace(
        make_config(tmp_path, JARVIS_DATABASE_URL=database_url(tmp_path / "release.sqlite")),
        backup_retention_count=1,
    )
    ensure_runtime_home(config.runtime_home, config.repository)
    path = config.repository
    gitpath = Path(shutil.which("git")).resolve()

    def git(*args):
        return subprocess.run(
            [str(gitpath), *args], cwd=path, capture_output=True, check=True, text=True
        ).stdout.strip()

    git("init", "--initial-branch=main")
    git("config", "user.name", "Isolated checkout")
    git("config", "user.email", "isolated@localhost.invalid")
    git("config", "commit.gpgsign", "false")
    git("config", "core.autocrlf", "false")
    git("remote", "add", "origin", "https://github.com/operator/repository.git")
    (path / ".gitignore").write_text(
        "apps/api/data/\napps/web/node_modules/\n.env\n", encoding="utf-8"
    )
    item = change()
    (path / DOC).parent.mkdir()
    (path / DOC).write_bytes(item.before)
    git("add", ".")
    git("commit", "-m", "base")
    baseline = git("rev-parse", "HEAD")
    git("switch", "-c", "codex/jarvis-" + "a" * 32)
    (path / DOC).write_bytes(item.after)
    git("add", DOC)
    git("commit", "-m", "candidate")
    head = git("rev-parse", "HEAD")
    git("switch", "main")
    git("merge", "--no-ff", "--no-edit", head)
    merged = git("rev-parse", "HEAD")
    tree = git("rev-parse", "HEAD^{tree}")
    git("switch", "--detach", baseline)
    create_database(config)
    prior = create_backup(config)
    proposed = release(item)
    candidate = proposed.model_copy(
        update={
            "code": proposed.code.model_copy(update={"base_sha": baseline, "head_sha": head}),
            "revision": merged,
            "tree": tree,
        }
    )
    pins = ReleasePins(
        repository=path,
        repository_identity="github.com/operator/repository",
        repository_id=1,
        git=gitpath,
        git_sha256=sha256(gitpath.read_bytes()).hexdigest(),
        git_config_sha256=sha256((path / ".git/config").read_bytes()).hexdigest(),
        schema_revision="revision-test",
        allowed_paths=(DOC,),
    )
    return config, LocalCheckout(pins), candidate, git, prior


@pytest.mark.skipif(os.name != "nt", reason="Windows service deployment")
def test_native_release_preserves_database_and_rolls_back_to_detached_parent(installed):
    config, checkout, candidate, git, prior = installed
    original = config.database_path.read_bytes()
    _validate(checkout, candidate)
    checkout.require_position(candidate.code.base_sha)
    assert len(deployment_backup(config, checkout.pins, candidate)) == 64
    checkout.switch(candidate, candidate.revision)
    assert (config.repository / DOC).read_bytes() == change().after
    assert git("rev-parse", "HEAD") == candidate.revision
    checkout.switch(candidate, candidate.code.base_sha)
    assert (config.repository / DOC).read_bytes() == change().before
    assert git("rev-parse", "HEAD") == candidate.code.base_sha
    assert not git("branch", "--show-current")
    assert config.database_path.read_bytes() == original
    assert verify_backup(config, prior["backupFile"])["valid"]


@pytest.mark.parametrize(
    "fault",
    [
        "dirty",
        "unknown",
        "branch",
        "tree",
        "base",
        "config",
        "sha",
        "scope",
        "schema",
        "risk",
        "files",
    ],
)
def test_unsafe_release_fails_before_switch(installed, fault):
    config, checkout, candidate, git, prior = installed
    head = git("rev-parse", "HEAD")
    if fault == "dirty":
        (config.repository / DOC).write_bytes(b"uncommitted")
    if fault == "unknown":
        (config.repository / "other.py").write_bytes(b"# unknown")
    if fault == "branch":
        git("switch", "-c", "test-base")
    if fault == "tree":
        candidate = candidate.model_copy(update={"tree": "e" * 40})
    if fault == "base":
        candidate = candidate.model_copy(
            update={"code": candidate.code.model_copy(update={"base_sha": "e" * 40})}
        )
    if fault == "config":
        git("config", "filter.something.clean", "test")
    if fault == "sha":
        checkout = LocalCheckout(checkout.pins.model_copy(update={"git_sha256": "f" * 64}))
    if fault == "scope":
        checkout = LocalCheckout(
            checkout.pins.model_copy(update={"allowed_paths": ("docs/product-spec.md",)})
        )
    if fault == "risk":
        candidate = candidate.model_copy(update={"risk": Risk.MODERATE})
    if fault == "files":
        candidate = candidate.model_copy(
            update={"code": candidate.code.model_copy(update={"changes": ()})}
        )
    with pytest.raises(DomainError):
        if fault == "schema":
            deployment_backup(
                config, checkout.pins.model_copy(update={"schema_revision": "changed"}), candidate
            )
        else:
            checkout.switch(candidate, candidate.revision)
    assert git("rev-parse", "HEAD") == head
    assert verify_backup(config, prior["backupFile"])["valid"]
