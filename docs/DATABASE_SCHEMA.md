# Database

Source of truth: `backend/app/db/schema_0001.sql` (applied by Alembic revision `0001`).

```mermaid
erDiagram
    projects ||--o{ generation_jobs : has
    projects ||--o{ storyboards : versions
    projects ||--o{ assets : owns
    storyboards ||--o{ scenes : contains
    scenes |o--o{ assets : produces
    generation_jobs ||--o{ job_events : records
    generation_jobs ||--o{ provider_calls : makes
```

- `provider_usage`: quota, cooldown and charge observations only.
- `app_settings`: runtime limit overrides.
- Unique: `(project_id, version)`, `(storyboard_id, scene_number)`, `idempotency_key`, `storage_key`.
- Deleting a project cascades. Deleting a scene keeps its assets with `scene_id` null.
- IDs are UUID strings. `provider_calls.request_metadata` and `response_metadata` are reserved and
  currently empty.
