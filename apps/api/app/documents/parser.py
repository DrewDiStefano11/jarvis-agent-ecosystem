"""A short-lived parser process. The API owns persistence and retries."""

import json
import os
import subprocess
import sys
from contextlib import suppress

from app.documents.formats import MAX_UPLOAD
from app.models.documents import ExtractedSegment
from app.runtime_supervisor.windows_job import WindowsJob, resume_initial_thread

PARSER_SECONDS = 20
PARSER_MEMORY = 384 * 1024 * 1024
_WINDOWS_SUSPENDED_NO_WINDOW = 0x08000004


def parse(data, format):
    env = {
        key: os.environ[key]
        for key in ("SYSTEMROOT", "WINDIR", "PYTHONPATH", "PYTHONUTF8")
        if key in os.environ
    }
    job = None
    process = None
    try:
        if os.name == "nt":
            job = WindowsJob(memory_bytes=PARSER_MEMORY)
        process = subprocess.Popen(
            [sys.executable, "-m", "app.documents.parser", format],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=env,
            creationflags=_WINDOWS_SUSPENDED_NO_WINDOW if job else 0,
        )
        if job:
            job.assign(int(process._handle))
            resume_initial_thread(process)
        output, _ = process.communicate(data, timeout=PARSER_SECONDS)
        if process.returncode:
            raise ValueError("The parser exited unsuccessfully.")
        payload = json.loads(output)
        return [
            ExtractedSegment.model_validate(segment) for segment in payload["segments"]
        ], payload["issue"]
    except subprocess.TimeoutExpired:
        return [], "The parser reached its time limit. Try a smaller document."
    except (OSError, ValueError, KeyError, TypeError):
        return [], "The parser could not complete. Check the installation and try again."
    finally:
        if job:
            job.close()
        if process is not None:
            with suppress(ProcessLookupError):
                if process.poll() is None:
                    process.kill()
            process.communicate()


def main():
    # The parser executes fixed library code and reads the file only from stdin.
    if sys.platform == "linux":
        import resource

        with suppress(OSError, ValueError):
            resource.setrlimit(resource.RLIMIT_AS, (PARSER_MEMORY, PARSER_MEMORY))
    from app.documents.extraction import ExtractionError, extract

    try:
        extraction = extract(sys.stdin.buffer.read(MAX_UPLOAD + 1), sys.argv[1])
        payload = {
            "segments": [segment.model_dump() for segment in extraction.segments],
            "issue": " ".join(sorted(extraction.notes)) or None,
        }
    except ExtractionError as error:
        payload = {"segments": [], "issue": str(error)}
    except MemoryError:
        payload = {"segments": [], "issue": "The parser reached its memory limit."}
    except Exception:
        payload = {
            "segments": [],
            "issue": "The document is malformed or contains unsupported data.",
        }
    sys.stdout.write(json.dumps(payload, ensure_ascii=True))


if __name__ == "__main__":
    main()
