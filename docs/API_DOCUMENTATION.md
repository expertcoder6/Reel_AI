# API

Base: `http://localhost:8000/api/v1`. Interactive schema: `/docs`.
**These endpoints have not yet been exercised over HTTP** (see IMPLEMENTATION_STATUS.md).

Errors: `{"error": {"code": "...", "message": "...", "retryable": false, "details": {}}}`

| Method and path | Purpose |
|---|---|
| GET `/health`, `/health/ready` (no prefix) | Liveness; database, Redis, FFmpeg |
| POST `/projects` | Create and queue. Optional `Idempotency-Key` header. `start:false` to upload first |
| GET `/projects?limit=&offset=` | List with latest job and final video |
| GET / PATCH / DELETE `/projects/{id}` | Detail; title, volumes, subtitles, transition; delete |
| POST `/projects/{id}/uploads` | Multipart `role` (reference_image, presenter_image, music), `rights_confirmed`, `file` |
| POST `/projects/{id}/generate-script` | Start or restart script generation (before approval) |
| GET / PATCH `/projects/{id}/storyboard` | Latest version; save `{"content": {...}}` as a new version |
| POST `/projects/{id}/storyboard/scenes/{n}/rewrite` | New visual prompt `{"instruction": ""}` (one synchronous LLM call) |
| POST `/projects/{id}/storyboard/approve` | `{"version": 2}` optional |
| GET `/projects/{id}/scenes` | Scenes of the approved storyboard |
| PATCH `/scenes/{id}` | visual_prompt, voiceover_text, scene_type, duration_seconds |
| POST `/scenes/{id}/regenerate`, `/scenes/{id}/cancel` | Redo; stop tracking |
| GET `/jobs/{id}`, `/jobs/{id}/events` | State and history |
| POST `/jobs/{id}/cancel`, `/retry`, `/approve-paid` | Control |
| GET `/projects/{id}/assets` | Asset metadata |
| GET `/assets/{id}/download?inline=true` | File (preview when inline) |
| GET `/providers`, `/providers/capabilities`, `/providers/status` | Registry, form options, observations |
| POST `/providers/{kind}/test` | llm, image, video, avatar, speech |
| GET / PATCH `/settings` | Limits and disabled providers. Paid usage and keys are env-only |

Example:

```bash
curl -s -X POST http://localhost:8000/api/v1/projects -H 'Content-Type: application/json' \
  -d '{"title":"Coffee","prompt":"A short coffee advert","video_type":"mixed","target_duration":15}'
```
