# Troubleshooting

## First startup (not yet verified)
| Problem | What to do |
|---|---|
| `pip install` conflict during build | Note the packages named, tighten their range in `requirements.txt` |
| `npm` or TypeScript build error | `cd frontend && npm install && npm run typecheck` to see it directly |
| Backend unhealthy | `docker compose logs backend`; check migration output and `/health/ready` |
| Worker unhealthy | `docker compose logs celery_worker` |
| Password authentication failed | The database volume keeps the first password. Restore it, or `docker compose down -v` (deletes data) |
| Port in use | Change the left side of the port mapping, and `NEXT_PUBLIC_API_URL` / `CORS_ORIGINS` to match |

## Runtime
- **FFMPEG_FAILED**: `details.stderr` is in the job event metadata.
- **MEDIA_INVALID**: regenerate the named scene.
- **Gemini `PROVIDER_TIMEOUT`**: job History records the HTTPX timeout subtype, per-attempt duration,
  internal correlation ID, and provider response IDs when a response was received. A missing HTTP
  status means no HTTP response reached the adapter. Inspect these diagnostics before changing
  `PROVIDER_TIMEOUT_SECONDS`, which controls each HTTP request.
- **Provider task times out while polling**: `PROVIDER_TASK_TIMEOUT_SECONDS` controls the maximum
  age of an asynchronous generation task; it is separate from the per-request HTTP timeout.
- **Gemini 500/502/503/504**: requests retry up to `MAX_PROVIDER_RETRIES` (default 2, hard-capped at 5)
  with exponential jitter. Gemini 429 responses use `Retry-After` when it falls within the automatic
  retry window. Inspect job History for the provider's sanitized error and retry attempts, then use
  **Retry failed steps** to resume the failed stage. Authentication and model/configuration 4xx
  errors are not automatically retried; verify the key and model access first.
- **Job looks stuck after a crash**: `docker compose restart celery_worker` releases leases and re-queues.
- **Whisper is slow or cannot download**: set `TRANSCRIPTION_PROVIDER=none`; subtitles are then timed from text.
- **Subtitles show boxes**: add a font for the language to `backend/Dockerfile`.
