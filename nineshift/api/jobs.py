"""In-process async job manager for workflow runs.

A ``POST /run`` returns a ``job_id`` immediately; a background thread executes
the workflow while ``GET /run/{job_id}`` reports status and a captured log. The
finished ``ExecutionResult`` is retained so ``GET /preview`` can stream a node's
output as Arrow.
"""

from __future__ import annotations

import logging
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from nineshift.engine.executor import (
    ExecutionResult,
    NodeRunError,
    Workflow,
    run_workflow,
)
from nineshift.engine.schema import SchemaError

__all__ = ["Job", "JobStore", "ListLogHandler", "job_store"]

logger = logging.getLogger(__name__)

# How long a finished job's result is retained for previewing.
JOB_TTL_SECONDS = 60 * 30


class ListLogHandler(logging.Handler):
    """A logging handler that appends formatted records to a list."""

    def __init__(self, sink: list[str]) -> None:
        super().__init__()
        self.sink = sink
        self.setFormatter(logging.Formatter("%(levelname)s %(name)s: %(message)s"))

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self.sink.append(self.format(record))
        except Exception:  # pragma: no cover - logging must never raise
            self.handleError(record)


@dataclass
class Job:
    """State of one workflow run."""

    id: str
    status: str = "pending"  # pending | running | success | error
    log: list[str] = field(default_factory=list)
    error: str | None = None
    error_hint: str | None = None
    result: ExecutionResult | None = None
    cache_dir: str | None = None
    created: float = field(default_factory=time.time)

    def to_status_json(self) -> dict[str, Any]:
        result = self.result
        return {
            "job_id": self.id,
            "status": self.status,
            "log": list(self.log),
            "error": self.error,
            "error_hint": self.error_hint,
            "nodes": [record.to_json() for record in result.records] if result else [],
            "summary": result.summary() if result else None,
        }


class JobStore:
    """Thread-safe in-memory store of jobs."""

    def __init__(self) -> None:
        self._jobs: dict[str, Job] = {}
        self._lock = threading.Lock()

    def create(self, *, cache_dir: str | None = None) -> Job:
        job = Job(id=uuid.uuid4().hex, cache_dir=cache_dir)
        with self._lock:
            self._jobs[job.id] = job
        return job

    def get(self, job_id: str) -> Job | None:
        with self._lock:
            return self._jobs.get(job_id)

    def start(self, job: Job, workflow: Workflow, variables: dict[str, Any]) -> None:
        """Launch the workflow in a background thread."""

        def _target() -> None:
            job.status = "running"
            handler = ListLogHandler(job.log)
            nineshift_logger = logging.getLogger("nineshift")
            nineshift_logger.addHandler(handler)
            old_level = nineshift_logger.level
            nineshift_logger.setLevel(logging.INFO)
            try:
                job.log.append("starting workflow")
                job.result = run_workflow(
                    workflow, variables=variables, cache_dir=job.cache_dir
                )
                job.status = "success"
                job.log.append(
                    f"done: {len(job.result.ran)} ran, {len(job.result.cached)} cached"
                )
            except SchemaError as exc:
                job.status = "error"
                job.error = exc.message
                job.error_hint = exc.hint
                # A node-level failure carries the partial result so the UI can
                # still show which nodes ran before the failing one.
                if isinstance(exc, NodeRunError):
                    job.result = exc.result
                job.log.append(f"error: {exc.message}")
            except Exception as exc:  # noqa: BLE001 - surface any failure to the client
                job.status = "error"
                job.error = str(exc)
                job.log.append(f"error: {exc}")
                logger.exception("workflow job %s failed", job.id)
            finally:
                nineshift_logger.removeHandler(handler)
                nineshift_logger.setLevel(old_level)

        thread = threading.Thread(target=_target, name=f"nineshift-run-{job.id}", daemon=True)
        thread.start()

    def purge_expired(self) -> None:
        cutoff = time.time() - JOB_TTL_SECONDS
        with self._lock:
            expired = [
                jid
                for jid, job in self._jobs.items()
                if job.status in ("success", "error") and job.created < cutoff
            ]
            for jid in expired:
                del self._jobs[jid]


job_store = JobStore()
