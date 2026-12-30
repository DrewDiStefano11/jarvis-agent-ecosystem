"""Manual, owner-only draft delivery for reviewed local commits.

Run the trusted script with python -I -B. No agent route, credential input,
merge, branch update, review decision or standing publication grant.
"""

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

REPOSITORY = "DrewDiStefano11/jarvis-agent-ecosystem"
REPOSITORY_ID = 1306725973
OWNER_ID = 128870501
URL = f"https://github.com/{REPOSITORY}.git"
GIT = Path("C:/Program Files/Git/cmd/git.exe")
GH = Path("C:/Program Files/GitHub CLI/gh.exe")
REMOTE = f"repos/{REPOSITORY}"
MAX_COMMITS = 24
MAX_FILES = 128
MAX_BYTES = 4 * 1024 * 1024
OID = re.compile("[0-9a-f]{40}")
BRANCH = re.compile(r"codex/[a-z0-9][a-z0-9_-]{1,88}")
PATH = re.compile(
    r"(?:apps/api/(?:app|tests)/|apps/web/src/|scripts/|docs/)[A-Za-z0-9_/-]+\.(?:py|ps1|md|tsx?|css|json)"
)
REPORT_FIELDS = "number,url,isDraft,state,headRefOid,baseRefOid,reviewDecision,mergeStateStatus,statusCheckRollup,reviews"


class Refusal(Exception):
    pass


def require(condition, code):
    if not condition:
        raise Refusal(code)


def fingerprint(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def changed_paths(git, commits, base):
    """Inspect every intermediate tree too. An added-then-removed file is still public."""
    seen = set()
    total = 0
    changes = set()
    parent = base
    for commit in commits:
        raw = git(
            "diff-tree",
            "-r",
            "--raw",
            "--no-abbrev",
            "--no-renames",
            "-z",
            parent,
            commit,
        )
        parts = raw.split(b"\0")
        require(
            parts[-1] == b"" and len(parts) % 2 == 1 and len(parts) > 1,
            "empty_or_invalid_diff",
        )
        for header, name in zip(parts[:-1:2], parts[1:-1:2], strict=True):
            before, after, _, oid, status = header.decode("ascii").split(" ")
            path = name.decode("ascii")
            require(
                before in {":100644", ":000000"}
                and after in {"100644", "000000"}
                and status in {"A", "M", "D"}
                and PATH.fullmatch(path)
                and not any(
                    x in path.lower().split("/")
                    for x in (
                        "data",
                        "credentials",
                        "secrets",
                        "private",
                        "node_modules",
                    )
                )
                and OID.fullmatch(oid),
                "file_outside_review_scope",
            )
            changes.add(path)
            require(len(changes) <= MAX_FILES, "file_count_exceeded")
            if after == "000000" or oid in seen:
                continue
            seen.add(oid)
            length = int(git("cat-file", "-s", oid))
            total += length
            require(
                0 <= length <= 512 * 1024 and total <= MAX_BYTES, "review_size_exceeded"
            )
            blob = git("cat-file", "blob", oid)
            require(len(blob) == length and b"\0" not in blob, "binary_content")
            blob.decode("utf-8")
        parent = commit
    return sorted(changes)


def plan(git, base, head, branch, title, body):
    require(
        OID.fullmatch(head)
        and OID.fullmatch(base)
        and base != head
        and BRANCH.fullmatch(branch),
        "invalid_commit_or_branch",
    )
    require(
        1 <= len(title) <= 120
        and title.isprintable()
        and title.strip() == title
        and 1 <= len(body.encode()) <= 50000
        and body.strip()
        and not any(ord(ch) < 32 and ch not in "\n\t" for ch in body)
        and "<!-- jarvis-owner:" not in body,
        "invalid_pr_text",
    )
    lines = (
        git("rev-list", "--reverse", "--parents", "--max-count=25", head, "^" + base)
        .decode()
        .splitlines()
    )
    require(1 <= len(lines) <= MAX_COMMITS, "commit_limit")
    commits = []
    for line in lines:
        current, *parents = line.split()
        require(
            OID.fullmatch(current) and parents == [commits[-1] if commits else base],
            "not_linear_from_base",
        )
        commits.append(current)
    require(commits[-1] == head, "head_changed")
    tree = git("rev-parse", "--verify", head + "^{tree}").strip().decode()
    require(OID.fullmatch(tree), "tree_invalid")
    data = {
        "repository": REPOSITORY,
        "repositoryId": REPOSITORY_ID,
        "ownerId": OWNER_ID,
        "baseBranch": "main",
        "base": base,
        "head": head,
        "tree": tree,
        "commits": commits,
        "branch": branch,
        "paths": changed_paths(git, commits, base),
        "title": title,
        "body": body,
        "draft": True,
    }
    return data | {"approval": fingerprint(data)}


def identity(read):
    repo = read(REMOTE)
    owner = read("user")
    require(
        repo["id"] == REPOSITORY_ID
        and repo["full_name"] == REPOSITORY
        and repo["owner"]["id"] == OWNER_ID
        and repo["default_branch"] == "main"
        and repo["archived"] is False
        and repo["private"] is False
        and repo["visibility"] == "public"
        and owner["id"] == OWNER_ID
        and owner["login"] == REPOSITORY.split("/")[0],
        "destination_or_owner_changed",
    )
    base = read(REMOTE + "/git/ref/heads/main")
    require(
        base["ref"] == "refs/heads/main"
        and base["object"]["type"] == "commit"
        and OID.fullmatch(base["object"]["sha"]),
        "main_unverified",
    )
    return base["object"]["sha"]


def reconcile(read, selection, *, publishing=False):
    main = identity(read)
    if publishing:
        require(main == selection["base"], "main_changed")
    ref = "refs/heads/" + selection["branch"]
    refs = read(REMOTE + "/git/matching-refs/heads/" + selection["branch"])
    require(isinstance(refs, list), "ambiguous_remote_branch")
    exact = []
    for candidate in refs:
        require(
            isinstance(candidate, dict)
            and isinstance(candidate.get("ref"), str)
            and candidate["ref"].startswith(ref)
            and isinstance(candidate.get("object"), dict)
            and candidate["object"].get("type") == "commit"
            and isinstance(candidate["object"].get("sha"), str)
            and OID.fullmatch(candidate["object"]["sha"]),
            "invalid_remote_branch",
        )
        if candidate["ref"] == ref:
            exact.append(candidate["object"]["sha"])
    require(len(exact) <= 1, "ambiguous_remote_branch")
    moved = bool(exact and exact[0] != selection["head"])
    require(not (publishing and moved), "remote_branch_conflict")
    pulls = read(
        REMOTE
        + "/pulls?state=all&per_page=100&head="
        + REPOSITORY.split("/")[0]
        + ":"
        + selection["branch"]
    )
    require(isinstance(pulls, list) and len(pulls) < 100, "ambiguous_pr")
    if len(pulls) > 1:
        # A reused branch can have unrelated later PRs. Only observe a unique,
        # fully verified terminal result. Never select among PRs for a write.
        require(not publishing, "ambiguous_pr")
        historical = [
            item for item in pulls if item["head"]["sha"] == selection["head"]
        ]
        require(
            len(historical) == 1 and historical[0]["state"] == "closed",
            "ambiguous_pr",
        )
        pulls = historical
    tips = {
        "mainHead": main,
        "mainChanged": main != selection["base"],
        "sourceBranch": "changed" if moved else "exact" if exact else "absent",
    }
    if not pulls:
        require(not moved, "remote_branch_conflict")
        return "branch_only" if exact else "unpublished", None, tips
    item = pulls[0]
    number = item["number"]
    require(
        type(number) is int
        and number > 0
        and item["head"]["repo"]["id"] == item["base"]["repo"]["id"] == REPOSITORY_ID
        and item["head"]["ref"] == selection["branch"]
        and item["head"]["sha"] == selection["head"]
        and item["base"]["ref"] == "main"
        and OID.fullmatch(item["base"]["sha"])
        and item["user"]["id"] == OWNER_ID
        and item["title"] == selection["title"]
        and item["body"] == draft_body(selection),
        "pr_conflict",
    )
    # A closed PR can retain its exact head even after deletion or reuse.
    # Verify both repository identities and the original approval marker above,
    # independently of a moving target branch. Never write against drift.
    tips.update(
        prBase=item["base"]["sha"],
        prBaseChanged=item["base"]["sha"] != selection["base"],
    )
    if publishing:
        require(exact and not tips["prBaseChanged"], "pr_conflict")
    if item["state"] == "closed":
        return ("merged" if item.get("merged_at") else "closed"), number, tips
    require(item["state"] == "open" and type(item["draft"]) is bool, "unverified_pr")
    require(exact and not moved, "open_pr_missing_or_changed_branch")
    return ("draft" if item["draft"] else "open"), number, tips


def draft_body(selection):
    return selection["body"] + "\n\n<!-- jarvis-owner:" + selection["approval"] + " -->"


def confirm(operation, selection):
    require(sys.stdin.isatty() and sys.stdout.isatty(), "interactive_owner_required")
    print(
        "Confirm local validation, all intermediate contents, public disclosure and $0 CI scope."
    )
    expected = operation + " " + selection["approval"]
    require(
        input(f"Type {expected} to authorize this operation > ").strip() == expected,
        "declined",
    )


def delivery(selection, read, push, create, observe, *, publish=False):
    # Every write is separately confirmed and preceded by a new independent read.
    # A response lost after dispatch requires a new read-only invocation first.
    state, number, tips = reconcile(read, selection, publishing=publish)
    if publish and state == "unpublished":
        confirm("push", selection)
        require(
            reconcile(read, selection, publishing=True)[:2] == ("unpublished", None),
            "remote_changed",
        )
        print(
            "Dispatching one create-only branch push. On interruption re-run preview.",
            flush=True,
        )
        push(selection)
        state, number, tips = reconcile(read, selection, publishing=publish)
        require(state == "branch_only", "push_requires_reconciliation")
    if publish and state == "branch_only":
        confirm("draft", selection)
        require(
            reconcile(read, selection, publishing=True)[:2] == ("branch_only", None),
            "remote_changed",
        )
        print(
            "Dispatching one draft creation. On interruption re-run preview.",
            flush=True,
        )
        created = create(
            {
                "title": selection["title"],
                "body": draft_body(selection),
                "head": selection["branch"],
                "base": "main",
                "draft": True,
            }
        )
        state, number, tips = reconcile(read, selection, publishing=publish)
        require(
            state == "draft" and created["number"] == number,
            "draft_requires_reconciliation",
        )
    result = {"publication": state, "number": number, "mergeAuthorized": False, **tips}
    if number is not None:
        result["url"] = f"https://github.com/{REPOSITORY}/pull/{number}"
        try:
            observation = observe(number)
            require(
                observation["number"] == number
                and observation["headRefOid"] == selection["head"]
                and observation["baseRefOid"] == tips["prBase"]
                and observation["state"]
                == ("OPEN" if state in {"open", "draft"} else state.upper())
                and (
                    state not in {"open", "draft"}
                    or observation["isDraft"] is (state == "draft")
                )
                and observation["url"] == result["url"],
                "observation_changed",
            )
            result["checks"] = [
                {
                    k: item.get(k)
                    for k in ("name", "context", "status", "state", "conclusion")
                }
                for item in observation["statusCheckRollup"]
            ]
            result["reviews"] = [
                {
                    "author": r["author"]["login"],
                    "state": r["state"],
                    "commit": (r.get("commit") or {}).get("oid"),
                }
                for r in observation["reviews"]
            ]
            result["reviewDecision"] = observation["reviewDecision"] or "unknown"
            result["mergeState"] = observation["mergeStateStatus"] or "unknown"
        except (
            Refusal,
            KeyError,
            ValueError,
            TypeError,
            subprocess.SubprocessError,
            OSError,
        ):
            result["observation"] = "unavailable"
    return result


def local_input(path):
    require(
        path.is_absolute()
        and re.fullmatch(r"[A-Za-z]:", path.drive)
        and ".." not in path.parts
        and ":" not in str(path)[2:],
        "local_path_required",
    )
    for component in (*reversed(path.parents), path):
        require(
            not component.is_symlink() and not component.is_junction(),
            "local_path_required",
        )
    require(path.resolve(strict=True) == path, "local_path_required")
    return path


def push_branch(git, data):
    ref = "refs/heads/" + data["branch"]
    # An empty expected old OID permits only creation. A competing writer
    # cannot be fast-forwarded, overwritten or deleted.
    git(
        "-c",
        "credential.helper=!gh auth git-credential",
        "-c",
        "credential.useHttpPath=true",
        "-c",
        "http.followRedirects=false",
        "push",
        "--porcelain",
        "--no-follow-tags",
        "--force-with-lease=" + ref + ":",
        URL,
        data["head"] + ":" + ref,
    )


def execute(args):
    require(os.name == "nt" and sys.flags.isolated, "isolated_windows_console_required")
    require(GIT.is_file() and GH.is_file(), "installed_clients_required")
    root = local_input(args.repository)
    body_path = local_input(args.body)
    require(
        body_path.is_file() and body_path.suffix.lower() == ".md",
        "markdown_body_required",
    )
    require(
        root.is_dir() and root.drive and not root.drive.startswith("\\\\"),
        "local_repository_required",
    )
    system = Path("C:/Windows")
    env = {
        k: os.environ[k]
        for k in ("USERPROFILE", "LOCALAPPDATA", "APPDATA", "TEMP", "TMP")
        if k in os.environ
    }
    env.update(
        SystemRoot=str(system),
        PATH=os.pathsep.join(
            str(p) for p in [GH.parent, GIT.parent, system / "System32", system]
        ),
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_TERMINAL_PROMPT="0",
        GIT_NO_REPLACE_OBJECTS="1",
        GIT_ALLOW_PROTOCOL="https",
        GH_HOST="github.com",
        GH_PROMPT_DISABLED="1",
        GH_NO_UPDATE_NOTIFIER="1",
    )
    with tempfile.TemporaryDirectory(prefix="jarvis-owner-review-") as temp:
        bare = Path(temp) / "review.git"

        def run(program, *argv, data=None, environment=env):
            completed = subprocess.run(
                [str(program), *argv],
                cwd=temp,
                env=environment,
                input=data if data is not None else b"",
                capture_output=True,
                timeout=120,
                check=False,
            )
            require(
                completed.returncode == 0, "client_failed_check_remote_before_retry"
            )
            return completed.stdout

        objects = Path(
            run(
                GIT,
                "-C",
                str(root),
                "rev-parse",
                "--path-format=absolute",
                "--git-path",
                "objects",
            )
            .decode()
            .strip()
        )
        require(
            objects.is_absolute()
            and not objects.drive.startswith("\\\\")
            and objects.is_dir()
            and objects.resolve(strict=True) == objects
            and ";" not in str(objects)
            and not (objects / "info" / "alternates").exists(),
            "local_object_store_required",
        )
        run(GIT, "init", "--bare", "--template=", "--initial-branch=main", str(bare))
        git_env = env | {"GIT_ALTERNATE_OBJECT_DIRECTORIES": str(objects)}

        def git(*argv):
            return run(GIT, "--git-dir", str(bare), *argv, environment=git_env)

        def read(path):
            return json.loads(
                run(GH, "api", "--hostname", "github.com", "--method", "GET", path)
            )

        def push(data):
            push_branch(git, data)

        def create(data):
            return json.loads(
                run(
                    GH,
                    "api",
                    "--hostname",
                    "github.com",
                    "--method",
                    "POST",
                    REMOTE + "/pulls",
                    "--input",
                    "-",
                    data=json.dumps(data).encode(),
                )
            )

        def observe(number):
            return json.loads(
                run(
                    GH,
                    "pr",
                    "view",
                    str(number),
                    "--repo",
                    REPOSITORY,
                    "--json",
                    REPORT_FIELDS,
                )
            )

        with body_path.open("rb") as stream:
            raw = stream.read(50001)
        require(len(raw) <= 50000, "body_too_large")
        selection = plan(
            git,
            args.base,
            args.head,
            args.branch,
            args.title,
            raw.decode("utf-8").replace("\r\n", "\n").strip(),
        )
        print(json.dumps(selection, indent=2, ensure_ascii=True), flush=True)
        if args.offline:
            return {"publication": "not_observed", "mergeAuthorized": False}
        return delivery(selection, read, push, create, observe, publish=args.publish)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository", type=Path, required=True)
    for key in ("base", "head", "branch", "title"):
        parser.add_argument("--" + key, required=True)
    parser.add_argument("--body", type=Path, required=True)
    behavior = parser.add_mutually_exclusive_group()
    behavior.add_argument("--publish", action="store_true")
    behavior.add_argument("--offline", action="store_true")
    args = parser.parse_args()
    try:
        print(json.dumps(execute(args), indent=2, ensure_ascii=True))
        return 0
    except Refusal as exc:
        print(str(exc), file=sys.stderr)
    except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError):
        print(
            "Unverified client response. Reconcile read-only before retry.",
            file=sys.stderr,
        )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
