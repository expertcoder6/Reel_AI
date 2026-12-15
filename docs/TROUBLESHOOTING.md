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
- **PROVIDER_TIMEOUT** on polling: raise `PROVIDER_TASK_TIMEOUT_SECONDS`.
- **Job looks stuck after a crash**: `docker compose restart celery_worker` releases leases and re-queues.
- **Whisper is slow or cannot download**: set `TRANSCRIPTION_PROVIDER=none`; subtitles are then timed from text.
- **Subtitles show boxes**: add a font for the language to `backend/Dockerfile`.
