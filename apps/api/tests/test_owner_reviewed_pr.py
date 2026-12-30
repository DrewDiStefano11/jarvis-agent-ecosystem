"""The manual desktop client cannot approve a merge or update an existing ref."""

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
spec = importlib.util.spec_from_file_location(
    "owner_reviewed_pr", ROOT / "scripts/owner_reviewed_pr.py"
)
client = importlib.util.module_from_spec(spec)
spec.loader.exec_module(client)
BASE, HEAD, BRANCH = "1" * 40, "2" * 40, "codex/local-review"


def candidate(*, changes=None, parents=None):
    def git(operation, *args):
        if operation == "rev-list":
            return (parents or f"{HEAD} {BASE}").encode()
        if operation == "rev-parse":
            return b"3" * 40
        if operation == "diff-tree":
            return (
                ":100644 100644 "
                + "4" * 40
                + " "
                + "5" * 40
                + " M\0"
                + (changes or "apps/api/tests/test_duration.py")
                + "\0"
            ).encode()
        if operation == "cat-file":
            return b"1" if args[0] == "-s" else b"x"
        pytest.fail("unexpected Git operation")

    return client.plan(git, BASE, HEAD, BRANCH, "One regression test", "Reviewed by owner")


class Remote:
    def __init__(self):
        self.branch = None
        self.pulls = []
        self.effects = []
        self.main = BASE
        self.owner = client.OWNER_ID
        self.visible = True

    def read(self, path):
        if path == "user":
            return {"id": self.owner, "login": client.REPOSITORY.split("/")[0]}
        if path == client.REMOTE:
            return {
                "id": client.REPOSITORY_ID,
                "full_name": client.REPOSITORY,
                "owner": {"id": client.OWNER_ID},
                "default_branch": "main",
                "archived": False,
                "private": not self.visible,
                "visibility": "public",
            }
        if path.endswith("/git/ref/heads/main"):
            return {"ref": "refs/heads/main", "object": {"type": "commit", "sha": self.main}}
        if path.endswith("/git/matching-refs/heads/" + BRANCH):
            return (
                []
                if self.branch is None
                else [
                    {
                        "ref": "refs/heads/" + BRANCH,
                        "object": {"type": "commit", "sha": self.branch},
                    }
                ]
            )
        if "/pulls?state=all&" in path:
            return self.pulls
        pytest.fail("Unexpected remote read")

    def push(self, plan):
        assert self.branch is None and plan["head"] == HEAD
        self.branch = HEAD
        self.effects.append("push")

    def create(self, body):
        assert self.branch == HEAD and body["draft"] is True and body["base"] == "main"
        assert not self.pulls
        self.effects.append("draft")
        tip = {"repo": {"id": client.REPOSITORY_ID}}
        self.pulls = [
            body
            | {
                "head": tip | {"ref": BRANCH, "sha": HEAD},
                "base": tip | {"ref": "main", "sha": BASE},
                "user": {"id": self.owner},
                "state": "open",
                "number": 7,
            }
        ]
        return self.pulls[0]

    def observe(self, n):
        assert n == 7
        return {
            "number": 7,
            "headRefOid": HEAD,
            "baseRefOid": BASE,
            "isDraft": True,
            "state": "OPEN",
            "url": f"https://github.com/{client.REPOSITORY}/pull/7",
            "statusCheckRollup": [{"name": "backend", "conclusion": "FAILURE"}],
            "reviews": [
                {"author": {"login": "observer"}, "state": "COMMENTED", "commit": {"oid": BASE}}
            ],
            "reviewDecision": None,
            "mergeStateStatus": "BLOCKED",
        }

    def deliver(self, *, publish=False):
        return client.delivery(
            candidate(), self.read, self.push, self.create, self.observe, publish=publish
        )


def test_manual_read_only_by_default_and_draft_before_reviews(monkeypatch):
    remote = Remote()
    approvals = []
    monkeypatch.setattr(client, "confirm", lambda op, p: approvals.append((op, p["approval"])))
    assert remote.deliver()["publication"] == "unpublished"
    assert remote.effects == approvals == []
    result = remote.deliver(publish=True)
    assert result["publication"] == "draft" and not result["mergeAuthorized"]
    assert result["reviewDecision"] == "unknown" and result["mergeState"] == "BLOCKED"
    assert result["checks"][0]["conclusion"] == "FAILURE" and result["reviews"][0]["commit"] == BASE
    assert remote.deliver(publish=True) == result
    assert remote.effects == ["push", "draft"]
    assert approvals == [(op, candidate()["approval"]) for op in remote.effects]


@pytest.mark.parametrize(
    "field,value", [("main", "c" * 40), ("branch", "d" * 40), ("owner", 7), ("visible", False)]
)
def test_changed_remote_between_approval_and_write_is_refused(monkeypatch, field, value):
    remote = Remote()
    monkeypatch.setattr(client, "confirm", lambda *args: setattr(remote, field, value))
    with pytest.raises(client.Refusal):
        remote.deliver(publish=True)
    assert remote.effects == []


def test_manual_ambiguous_branch_then_draft_are_observed_without_duplicate(monkeypatch):
    remote = Remote()
    monkeypatch.setattr(client, "confirm", lambda *args: None)

    def lost(original):
        def dispatch(arg):
            original(arg)
            raise TimeoutError

        return dispatch

    monkeypatch.setattr(remote, "push", lost(remote.push))
    monkeypatch.setattr(remote, "create", lost(remote.create))
    with pytest.raises(TimeoutError):
        remote.deliver(publish=True)
    assert remote.deliver()["publication"] == "branch_only"
    with pytest.raises(TimeoutError):
        remote.deliver(publish=True)
    assert remote.deliver(publish=True)["publication"] == "draft"
    assert remote.effects == ["push", "draft"]
    monkeypatch.setattr(remote, "observe", lambda _: {})
    assert remote.deliver()["observation"] == "unavailable"
    remote.pulls[0]["body"] = "unrelated"
    with pytest.raises(client.Refusal):
        remote.deliver(publish=True)
    assert remote.effects == ["push", "draft"]


@pytest.mark.parametrize(
    "path",
    [
        ".github/workflows/new.yml",
        "apps/api/.env",
        "apps/api/app/data/private.json",
        "apps/api/app/../foreign.py",
        "scripts/.hidden.py",
        "docs/review.pem",
    ],
)
def test_manual_delivery_rejects_unreviewed_scope(path):
    with pytest.raises(client.Refusal):
        candidate(changes=path)


def test_manual_delivery_rejects_merge_or_unrelated_history():
    for parents in (f"{HEAD} {BASE} {HEAD}", f"{HEAD} {'3' * 40}"):
        with pytest.raises(client.Refusal):
            candidate(parents=parents)


def test_closed_and_merged_pr_never_trigger_writes(monkeypatch):
    remote = Remote()
    monkeypatch.setattr(client, "confirm", lambda *_: None)
    remote.deliver(publish=True)
    remote.pulls[0]["state"] = "closed"
    assert remote.deliver(publish=True)["publication"] == "closed"
    remote.pulls[0]["merged_at"] = "2026-12-19T12:00:00Z"
    assert remote.deliver(publish=True)["publication"] == "merged"
    assert remote.effects == ["push", "draft"]


def test_manual_create_only_cannot_advance_a_racing_git_ref(tmp_path, monkeypatch):
    import os
    import shutil
    import subprocess

    executable = shutil.which("git")
    if not executable:
        pytest.skip("requires native git")
    remote = tmp_path / "remote.git"
    local = tmp_path / "input.git"
    env = {
        k: v
        for k, v in os.environ.items()
        if k in ("PATH", "SYSTEMROOT", "SystemRoot", "TMP", "TEMP")
    }
    env.update(
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_ALLOW_PROTOCOL="file",
        GIT_AUTHOR_NAME="Local Test",
        GIT_AUTHOR_EMAIL="local@example.invalid",
        GIT_COMMITTER_NAME="Local Test",
        GIT_COMMITTER_EMAIL="local@example.invalid",
    )

    def git(*args, at=local):
        return (
            subprocess.run(
                [executable, "--git-dir", str(at), *args],
                env=env,
                cwd=tmp_path,
                check=True,
                capture_output=True,
                input=b"",
            )
            .stdout.strip()
            .decode()
        )

    for path in (remote, local):
        git("init", "--bare", "--template=", at=path)
    tree = git("mktree")
    base = git("commit-tree", tree, "-m", "base")
    head = git("commit-tree", tree, "-p", base, "-m", "candidate")
    monkeypatch.setattr(client, "URL", str(remote))
    ref = "refs/heads/" + BRANCH
    client.push_branch(git, {"branch": BRANCH, "head": base})
    assert git("rev-parse", ref, at=remote) == base
    with pytest.raises(subprocess.CalledProcessError):
        client.push_branch(git, {"branch": BRANCH, "head": head})
    assert git("rev-parse", ref, at=remote) == base
    assert git("for-each-ref", "--format=%(refname)", at=remote) == ref


@pytest.mark.parametrize("merged", [True, False])
def test_read_only_terminal_pr_survives_main_advance_and_branch_removal(monkeypatch, merged):
    remote = Remote()
    monkeypatch.setattr(client, "confirm", lambda *_: None)
    remote.deliver(publish=True)
    remote.branch = None
    remote.main = "4" * 40
    item = remote.pulls[0]
    item["state"] = "closed"
    if merged:
        item["merged_at"] = "2026-12-29T10:00:00Z"
    rest_base = "5" * 40
    item["base"]["sha"] = rest_base
    graph = remote.observe(7)
    monkeypatch.setattr(
        remote,
        "observe",
        lambda _: graph | dict(baseRefOid=rest_base, state="MERGED" if merged else "CLOSED"),
    )
    result = remote.deliver()
    assert result["publication"] == ("merged" if merged else "closed")
    assert result["mainChanged"] and result["prBaseChanged"] and result["sourceBranch"] == "absent"
    assert result["checks"][0]["conclusion"] == "FAILURE" and not result["mergeAuthorized"]
    with pytest.raises(client.Refusal):
        remote.deliver(publish=True)
    assert remote.effects == ["push", "draft"]
    item["head"]["sha"] = "6" * 40
    with pytest.raises(client.Refusal):
        remote.deliver()


@pytest.mark.parametrize("reuse", [True, False])
@pytest.mark.parametrize("merged", [True, False])
def test_terminal_pr_survives_changed_branch_but_never_publishes(monkeypatch, reuse, merged):
    remote = Remote()
    monkeypatch.setattr(client, "confirm", lambda *_: None)
    remote.deliver(publish=True)
    remote.branch = "4" * 40
    with pytest.raises(client.Refusal):
        remote.deliver()  # Open PR with conflicting live ref.
    item = remote.pulls[0]
    if reuse:
        remote.pulls.insert(0, item | {"number": 8, "head": item["head"] | {"sha": remote.branch}})
    item["state"] = "closed"
    if merged:
        item["merged_at"] = "2026-12-29T10:00:00Z"
    graph = remote.observe(7)
    monkeypatch.setattr(
        remote, "observe", lambda _: graph | {"state": "MERGED" if merged else "CLOSED"}
    )
    result = remote.deliver()
    assert result["publication"] == ("merged" if merged else "closed")
    assert result["number"] == 7 and result["sourceBranch"] == "changed"
    with pytest.raises(client.Refusal):
        remote.deliver(publish=True)
    remote.pulls.append(item | {"number": 9})
    with pytest.raises(client.Refusal):
        remote.deliver()  # Same head in two closed PRs is ambiguous.
    remote.pulls.clear()
    with pytest.raises(client.Refusal):
        remote.deliver()
    assert remote.effects == ["push", "draft"]


def test_prefix_siblings_are_distinct_and_duplicate_exact_refs_are_refused(monkeypatch):
    remote = Remote()
    read = remote.read
    sibling = {
        "ref": "refs/heads/" + BRANCH + "-other",
        "object": {"type": "commit", "sha": "2" * 40},
    }

    def with_prefix(path):
        result = read(path)
        return [sibling, *result] if "/matching-refs/" in path else result

    monkeypatch.setattr(remote, "read", with_prefix)
    assert remote.deliver()["sourceBranch"] == "absent"
    remote.branch = HEAD
    assert remote.deliver()["sourceBranch"] == "exact"
    sibling["ref"] = "refs/heads/" + BRANCH
    with pytest.raises(client.Refusal):
        remote.deliver()
    sibling["object"]["sha"] = ""
    with pytest.raises(client.Refusal):
        remote.deliver(publish=True)
    assert not remote.effects


def test_report_drift_before_publication_without_writing(monkeypatch):
    remote = Remote()
    remote.main = "4" * 40
    monkeypatch.setattr(client, "confirm", lambda *_: pytest.fail("ineligible write"))
    for branch in (None, HEAD):
        remote.branch = branch
        preview = remote.deliver()
        assert preview["mainChanged"] and not preview["mergeAuthorized"]
        with pytest.raises(client.Refusal):
            remote.deliver(publish=True)
    assert not remote.effects
