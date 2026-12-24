"""Measure the installed execution inputs independently of the Git revision."""

import os
from contextlib import ExitStack
from hashlib import file_digest
from pathlib import Path

from app.routine_deployment import _check
from app.runtime_supervisor.config import _is_remote_windows_path
from app.runtime_supervisor.supervisor import build_process_registry
from app.self_build.policy import digest
from app.tool_execution.filesystem import check_stat, open_file, windows_directory
from app.validation_runner.cleanup import private_acl, private_windows_acl

MAX_FILES = 100_000
MAX_BYTES = 8 * 1024**3
# The checkout independently verifies these three routine data paths. They are
# deployment-eligible data that may change while the startup measurement stays fixed.
RELEASE_DATA = {
    "docs/premium-ui-shell.md",
    "docs/product-spec.md",
    "apps/api/app/office/catalog.json",
}
LAUNCH_ENVIRONMENT = {
    "PATH",
    "SYSTEMROOT",
    "WINDIR",
    "PYTHONPATH",
    "PYTHONHOME",
    "PYTHONNOUSERSITE",
    "PYTHONDONTWRITEBYTECODE",
    "NODE_PATH",
    "NODE_OPTIONS",
    "JARVIS_SUPERVISOR_IMMUTABLE_STARTUP",
    "JARVIS_SUPERVISOR_PYTHON_EXECUTABLE",
    "JARVIS_SUPERVISOR_NODE_EXECUTABLE",
}


def _directory(path, owner_sid):
    if os.name == "nt":
        with windows_directory(path, internal=True) as handle:
            private_windows_acl(handle, owner_sid)


def _hash_file(path, owner_sid):
    from app.tool_execution.filesystem import open_directory

    with ExitStack() as stack:
        directory = open_directory(stack, path.parent, internal=True)
        fd = stack.enter_context(open_file(directory, path.name, os.O_RDONLY, internal=True))
        if os.name == "nt":
            private_acl(fd, owner_sid)
        with os.fdopen(os.dup(fd), "rb") as stream:
            return file_digest(stream, "sha256").hexdigest()


def verify_startup_wrapper(path, expected, owner_sid):
    _check(not _is_remote_windows_path(path), "ROUTINE_STARTUP_CHANGED")
    for parent in path.parents:
        check_stat(parent.lstat(), directory=True, internal=True)
    _directory(path.parent, owner_sid)
    _check(_hash_file(path, owner_sid) == expected, "ROUTINE_STARTUP_CHANGED")


def _layout(config, python_home):
    python = config.python_executable
    node = config.node_executable
    env = {key.upper(): value for key, value in config.environment.items()}
    _check(
        python.is_absolute()
        and node is not None
        and node.is_absolute()
        and config.environment.get("JARVIS_SUPERVISOR_IMMUTABLE_STARTUP") == "1"
        and env.get("PYTHONNOUSERSITE") == env.get("PYTHONDONTWRITEBYTECODE") == "1"
        and not any(
            env.get(key) for key in ("PYTHONPATH", "PYTHONHOME", "NODE_PATH", "NODE_OPTIONS")
        ),
        "ROUTINE_STARTUP_CHANGED",
    )
    roots = [config.repository, python_home, node.parent]
    if python.parent != python_home:
        venv = python.parent.parent
        _check(python.parent.name.casefold() == "scripts", "ROUTINE_STARTUP_CHANGED")
        metadata = venv / "pyvenv.cfg"
        info = metadata.lstat()
        check_stat(info, internal=True)
        _check(info.st_size <= 16_384, "ROUTINE_STARTUP_CHANGED")
        entries = [
            (key.strip().casefold(), value.strip())
            for key, delimiter, value in (
                line.partition("=") for line in metadata.read_text().splitlines()
            )
            if delimiter
        ]
        values = dict(entries)
        _check(
            len(entries) == len(values)
            and Path(values.get("home", "")) == python_home
            and values.get("include-system-site-packages", "").casefold() == "false",
            "ROUTINE_STARTUP_CHANGED",
        )
        roots.append(venv)
    _check(
        python.is_file()
        and node.is_file()
        and (config.web_directory / "node_modules" / "vite" / "bin" / "vite.js").is_file(),
        "ROUTINE_STARTUP_CHANGED",
    )
    roots = tuple(dict.fromkeys(roots))
    roots = tuple(root for root in roots if not any(other in root.parents for other in roots))
    for root in roots:
        _check(
            root.is_absolute()
            and root.parent != root
            and not _is_remote_windows_path(root)
            and not any(
                path.is_relative_to(root)
                for path in (config.database_path, config.runtime_home, config.coordination_home)
            ),
            "ROUTINE_STARTUP_CHANGED",
        )
        for parent in root.parents:
            check_stat(parent.lstat(), directory=True, internal=True)
    for parent in config.repository.parents:
        _check(not os.path.lexists(parent / "node_modules"), "ROUTINE_STARTUP_CHANGED")
    return roots


def startup_digest(config, python_home, owner_sid):
    """Read the full checkout, runtime and dependency trees, including ignored files."""
    roots = _layout(config, python_home)
    measured = {}
    total = 0
    for root in roots:
        pending = [root]
        while pending:
            path = pending.pop()
            info = path.lstat()
            if path == config.repository / ".git":
                # Git is separately pinned and never used as a module search path.
                continue
            if path.is_relative_to(config.repository):
                if path.relative_to(config.repository).as_posix() in RELEASE_DATA:
                    check_stat(info, internal=True)
                    continue
            key = path.as_posix().casefold()
            _check(key not in measured and len(measured) < MAX_FILES, "ROUTINE_STARTUP_CHANGED")
            if path.is_dir():
                check_stat(info, directory=True, internal=True)
                _directory(path, owner_sid)
                measured[key] = "directory"
                for child in path.iterdir():
                    _check(
                        len(measured) + len(pending) < MAX_FILES,
                        "ROUTINE_STARTUP_CHANGED",
                    )
                    pending.append(child)
            else:
                check_stat(info, internal=True)
                _check(
                    path.suffix.lower() != ".pth" and not path.name.lower().endswith("._pth"),
                    "ROUTINE_STARTUP_CHANGED",
                )
                total += info.st_size
                _check(total <= MAX_BYTES, "ROUTINE_STARTUP_CHANGED")
                measured[key] = _hash_file(path, owner_sid)
    return digest(
        {
            "files": measured,
            "environment": {
                key.upper(): value
                for key, value in config.environment.items()
                if key.upper() in LAUNCH_ENVIRONMENT
            },
            "children": [
                [process.name, process.argv, str(process.cwd), process.enabled]
                for process in build_process_registry(config)
            ],
        }
    )
