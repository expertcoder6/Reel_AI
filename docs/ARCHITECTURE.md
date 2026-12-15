# Architecture

```
API (FastAPI) ──┐
                ├─> services ─> Repository (PostgreSQL | in-memory)
Worker (Celery) ┘        └────> Pipeline ─> providers, media, storage
```

- `container.Context` wires settings, repository, storage, FFmpeg and the provider registry.
- Dependencies point inward: `services`, `agents/pipeline.py`, `providers` and `media` import no web,
  ORM or queue library. This is why they are testable without them.
- `Repository` is a small generic port: add, get, list, update, delete, compare-and-set job status,
  acquire/release lease. Each call is its own short transaction. Multi-row actions are not atomic
  across calls; state transitions use compare-and-set to reject concurrent changes.
- Providers are submit/poll so that a task id can be persisted and resumed.
- The registry builds exactly the configured adapter per function. There is no fallback chain.

## Concurrency and recovery
Lease (`generation_jobs.locked_until`) + dispatch token (`progress_metadata.task_token`) + status
compare-and-set. Recovery runs on worker start and assumes a single worker container.
If Redis is unreachable when the API queues a job, the job stays `QUEUED` in PostgreSQL and is picked
up when the worker next starts.
