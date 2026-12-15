# Reel AI

Turn a text prompt or script into a finished MP4: AI storyboard, your approval, cinematic and
talking-photo scenes, narration, music, subtitles, and FFmpeg composition.

> **Latest safe audit. Read this first.**
> The backend suite passed (86 passed, 3 real-provider tests skipped); after a small provider-status
> fix, its focused integration tests passed (8 tests). Ruff, frontend typecheck and 9 UI tests passed.
> The previous production build passed. Compose services are healthy; readiness and the
> frontend return HTTP 200. One live prompt test produced a matching Gemini storyboard, but the
> Agnes submission returned `PROVIDER_UNAVAILABLE`; the job ended `SUBMISSION_UNCERTAIN` without a
> task ID or final MP4. The Agnes dashboard was not accessible, so provider-side task existence is
> unknown. Its one-time trial approval is consumed: **do not retry or reset it**. Four existing MP4s
> decode; the download route returned HTTP 200 for one. Database provenance identifies them as
> mock-generated, so they do not prove real video quality. No provider calls were made during this
> audit. Details:
> [docs/IMPLEMENTATION_STATUS.md](docs/IMPLEMENTATION_STATUS.md).

## Contents

1. [Purpose](#1-purpose) · 2. [Features](#2-features) · 3. [Screenshots](#3-screenshots) ·
4. [Stack](#4-technology-stack) · 5. [Architecture](#5-architecture) · 6. [Workflow](#6-end-to-end-workflow) ·
7. [Components](#7-components) · 8. [Orchestration](#8-langgraph-super-agent) · 9. [Redis and Celery](#9-redis-and-celery) ·
10. [Providers](#10-provider-integrations) · 11. [Free and trial use](#11-free-and-trial-use) ·
12. [Prerequisites](#12-prerequisites) · 13. [Install](#13-installation) · 14. [Configuration](#14-environment-variables) ·
15. [API keys](#15-getting-api-keys) · 16. [Docker](#16-docker-compose) · 17. [Migrations](#17-database-migrations) ·
18. [URLs and API](#18-urls-and-api) · 19. [Folders](#19-folder-structure) · 20. [Database](#20-database) ·
21. [Storage](#21-media-storage) · 22. [Composition](#22-ffmpeg-composition) · 23. [Tests](#23-tests) ·
24. [Mock mode](#24-mock-mode) · 25. [Real providers](#25-enabling-real-providers) ·
26. [Troubleshooting](#26-troubleshooting) · 27. [Security](#27-security) · 28. [Cost and quota](#28-cost-and-quota) ·
29. [Limitations](#29-known-limitations) · 30. [Roadmap](#30-roadmap) · 31. [Production](#31-production-considerations) ·
32. [Contributing](#32-contributing)

## 1. Purpose

One interface for making short videos, with the AI providers hidden behind replaceable adapters and
strict rules so that nothing is spent without your say-so.

## 2. Features

- Cinematic, presenter (talking photo) and mixed videos; 16:9, 9:16 and 1:1.
- Structured storyboard validated with Pydantic; edit, reorder, change type, rewrite a prompt, approve.
- Storyboard versions, per-scene regeneration, retry of failed steps, cancellation.
- Persisted job state machine with history; recovery after worker restart.
- Narration, uploaded background music with fades, burned-in subtitles, fade or cut transitions.
- Paid usage disabled by default. No fallback to another provider, ever.
- Per-operation approval before each real video, Talking Photo or speech generation. Magic Hour
  text-to-video estimates credits first; integrations without a documented estimate show "unknown".
- Presenter generation uses ElevenLabs speech followed by Magic Hour Talking Photo at 480p.
  Cinematic LTX 2.5 requests native audio at 480p; the pipeline validates and preserves that audio
  while mixing any separate narration during FFmpeg composition.
- Full mock mode: no keys, no cost.

## 3. Screenshots

_No screenshots are included yet._

| Dashboard | Storyboard editor | Final video |
|---|---|---|
| `[screenshot: dashboard]` | `[screenshot: storyboard]` | `[screenshot: final video]` |

## 4. Technology stack

| Layer | Used |
|---|---|
| Frontend | Next.js App Router, React, TypeScript, Tailwind CSS, TanStack Query, React Hook Form, Zod, Lucide |
| Backend | Python 3.12, FastAPI, Pydantic v2, SQLAlchemy 2, Alembic, psycopg 3, HTTPX, Celery, Redis, LangGraph |
| Data | PostgreSQL 16, local file storage |
| Media | FFmpeg / FFprobe, optional faster-whisper |
| Testing | Pytest, Ruff, MyPy, Vitest, React Testing Library, Playwright |

Choices that differ from the original brief:

- **psycopg 3 and synchronous code** instead of asyncpg. Celery tasks are synchronous, and one
  database path for API and worker is simpler. FastAPI runs these handlers in a thread pool.
- **No Gemini SDK or LangChain**: every provider is called with HTTPX.
- **No shadcn/ui package**: `components/ui` holds a few small hand-written components in the same style.
- **No Zustand**: no shared client state was needed.
- **Settings are a Pydantic model** read from the environment (no `pydantic-settings`).

## 5. Architecture

```mermaid
flowchart TD
    A[Browser: Next.js] -->|REST| B[FastAPI]
    B --> D[(PostgreSQL)]
    B -->|job id| E[(Redis queues)]
    E --> F[Celery worker]
    F --> G[LangGraph coordinator]
    G --> P[Pipeline stages]
    P <--> D
    P --> H[LLM adapter]
    P --> I[Image and video adapters]
    P --> J[Speech and talking-photo adapters]
    P --> K[FFmpeg / FFprobe]
    I --> S[(Media storage)]
    J --> S
    K --> S
    B -->|preview and download| S
```

The API and worker share the same service layer. Stage logic depends only on a small `Repository`
interface, so it runs in tests with an in-memory store.

## 6. End-to-end workflow

```mermaid
flowchart TD
    A[Prompt or script] --> B[Create project and job]
    B --> C[Script and storyboard]
    C --> D{Approved?}
    D -->|edit| C
    D -->|yes| E[Preflight providers, presenter image]
    E --> F[Cinematic scene clips]
    F --> G[Narration audio]
    G --> H[Talking-photo scenes]
    H --> I[Validate assets]
    I --> J[Compose with FFmpeg]
    J --> K[Validate final MP4]
    K --> L[Preview and download]
```

Job states: `DRAFT → VALIDATING → QUEUED → SCRIPT_GENERATING → AWAITING_STORYBOARD_APPROVAL →
REFERENCE_GENERATING → SCENE_GENERATING → VOICE_GENERATING → LIP_SYNC_GENERATING → ASSET_VALIDATING →
COMPOSING → FINAL_VALIDATING → COMPLETED`, plus `PAUSED_QUOTA`, `AWAITING_USER_APPROVAL`, `FAILED`
and `CANCELLED`. See [docs/WORKFLOW.md](docs/WORKFLOW.md).

## 7. Components

| Path | Responsibility |
|---|---|
| `app/schemas` | Records, request and response models, storyboard schema, state machine |
| `app/services` | User actions, state transitions, quota and paid policy, uploads, storage |
| `app/agents` | `pipeline.py` (one method per stage), `graph.py` (LangGraph routing) |
| `app/providers` | Adapters, HTTP error classification and retries, registry, mocks |
| `app/media` | Safe FFmpeg runner, composition, subtitles |
| `app/db` | Repository interface, in-memory and PostgreSQL implementations, schema |
| `app/tasks` | Celery app and the resumable job task |
| `app/api` | Thin HTTP endpoints |

## 8. LangGraph Super Agent

There is one coordinator and no user-facing agents. Each graph node runs one pipeline stage. The next
node is chosen from the **persisted job status**, in plain code. The LLM only writes content; it has
no say in routing, providers, budgets, limits or security. A graph run ends when the job stops, must
wait for a provider, or the next stage belongs to another queue.

## 9. Redis and Celery

- FastAPI writes the job to PostgreSQL and sends only the job id to Redis. Requests return at once.
- Queues: `script`, `image`, `video`, `voice`, `media`. One worker consumes all of them
  (`WORKER_CONCURRENCY`, default 2).
- Waiting on a provider is a delayed re-queue, not a sleeping process.
- A database lease stops two processes working on one job; a per-dispatch token discards stale messages.
- On worker start, every active job is re-queued. Saved task ids are polled, not resubmitted.
- If the worker died **during** a cinematic submission, the scene fails with `SUBMISSION_UNCERTAIN`
  so you can check the provider dashboard first. Magic Hour submissions carry an idempotency key.
- Run **one** worker container: startup recovery assumes it. Celery beat is not needed.

## 10. Provider integrations

| Function | `.env` value | Integration | Status |
|---|---|---|---|
| Script/storyboard | `gemini` | `generateContent`, JSON output | One real prompt produced a matching storyboard; no video resulted |
| Cinematic video | `agnes` | `agnes-video-2.5-flash`, text-to-video, 720p, 4–12 s | One submission returned `PROVIDER_UNAVAILABLE`; outcome is uncertain; do not retry |
| Cinematic video | `magic_hour` | LTX 2.5 text-to-video, fixed 480p, idempotent project submission and polling | Offline adapter tests only; each scene displays a credit estimate and waits for approval; no live request made |
| Cinematic video | `byteplus` | ModelArk task API (Seedance), text-to-video | Not called; `BYTEPLUS_VIDEO_MODEL` is unset; first-frame image input is disabled pending verification |
| Images | `none` currently | Agnes/BytePlus OpenAI-style `images/generations` adapter | Disabled; request/response shape is assumed, not verified |
| Talking photo | `magic_hour` | upload URLs, `ai-talking-photo`, project polling | Not called; talking-photo only, not full-body motion |
| Narration | `elevenlabs` | `text-to-speech/{voice_id}`, MP3 44.1 kHz 128 kbps | Not called; configured voice ID has not been validated |
| Subtitle timing | `faster_whisper` | local model | Not enabled or run |

Magic Hour's talking photo animates a portrait at explicit 480p. It is **not** a full-body avatar
generator. The documented estimate API does not cover Talking Photo, so its pre-generation credit
estimate is shown as unknown. For Free-plan cinematic video, use `VIDEO_PROVIDER=magic_hour` and
confirm the account's plan before declaring `MAGIC_HOUR_BILLING=free`.
Sources and open questions: [docs/PROVIDER_SETUP.md](docs/PROVIDER_SETUP.md).

## 11. Free and trial use

Offers change; check your own account before relying on any of this.

- **Gemini** has a free tier for some models. Google states free-tier content is used to improve its products.
- **Agnes Video 2.5 Flash** documents a temporary trial promotion and a list price of $0.025 per
  second at 720p (checked 2026-12-09). Confirm that the promotion and billing terms apply to your
  account before generating.
- **BytePlus, Magic Hour, ElevenLabs**: what you get without paying depends on your account and plan.
  Check commercial-use terms before publishing anything.

## 12. Prerequisites

- Docker Engine or Docker Desktop with Compose v2.
- About 5 GB of free disk and 4 GB of RAM for the containers (estimate, not measured).
- Internet access for the first build.
- Only for the Docker-free demo: Python 3.12+, `pydantic`, `httpx`, FFmpeg.

## 13. Installation

```bash
git clone <repository-url>      # or unzip reel-ai.zip
cd reel-ai
cp .env.example .env            # the defaults are mock mode
docker compose up --build
```

Open <http://localhost:3000>, create a video, approve the storyboard, download the MP4.

## 14. Environment variables

All are listed in [`.env.example`](.env.example). The important ones:

| Variable | Meaning |
|---|---|
| `LLM_PROVIDER`, `IMAGE_PROVIDER`, `VIDEO_PROVIDER`, `AVATAR_PROVIDER`, `SPEECH_PROVIDER` | Which adapter to use (`mock` by default) |
| `<NAME>_API_KEY`, `<NAME>_MODEL`, `<NAME>_BASE_URL` | Server-side only |
| `<NAME>_BILLING` | `free`, `trial`, `paid`; **empty is treated as paid** |
| `ENABLE_PAID_PROVIDERS` | Default `false` |
| `REQUIRE_PAID_GENERATION_APPROVAL` | Default `true` |
| `MAX_VIDEO_DURATION_SECONDS`, `MAX_SCENES_PER_PROJECT`, `MAX_SCENE_DURATION_SECONDS` | Limits |
| `MAX_PROVIDER_CALLS_PER_JOB`, `RATE_LIMIT_PER_MINUTE` | Spend and abuse limits |
| `PROVIDER_TIMEOUT_SECONDS`, `MAX_PROVIDER_RETRIES`, `PROVIDER_TASK_TIMEOUT_SECONDS` | Reliability |
| `DATABASE_URL` | Must use `postgresql+psycopg://` |
| `NEXT_PUBLIC_API_URL` | Browser-visible API URL; rebuild the frontend after changing it |

Restart after edits: `docker compose up -d --force-recreate backend celery_worker`.

## 15. Getting API keys

Sign in, find the API key section of your account, and paste the key into `.env`.

| Provider | Where | Also set |
|---|---|---|
| Gemini | Google AI Studio, `aistudio.google.com` | `GEMINI_MODEL` (a model your account offers on the free tier) |
| Agnes AI | `agnes-ai.com` | `AGNES_VIDEO_MODEL=agnes-video-2.5-flash` |
| BytePlus | ModelArk in the BytePlus console, `console.byteplus.com`; activate the model | `BYTEPLUS_VIDEO_MODEL` (docs example: `dreamina-seedance-2-0-260128`) |
| Magic Hour | `magichour.ai` developer settings | — |
| ElevenLabs | `elevenlabs.io` | `ELEVENLABS_VOICE_ID` from your voice library |

## 16. Docker Compose

Services: `frontend`, `backend`, `celery_worker`, `postgres`, `redis`.

```bash
docker compose up --build        # start everything
docker compose up --build -d     # in the background
docker compose ps                # status and health
docker compose logs -f           # all logs
docker compose logs -f celery_worker
docker compose restart backend celery_worker
docker compose down              # stop, keep data
docker compose down -v           # WARNING: deletes volumes: database, queue and all videos
```

## 17. Database migrations

The backend runs `alembic upgrade head` on every start. Manually:

```bash
docker compose exec backend alembic upgrade head
docker compose exec backend alembic current
docker compose exec backend alembic revision -m "describe the change"
```

A schema change needs three edits: a new migration, `app/schemas/records.py` and `app/db/models.py`.

## 18. URLs and API

| What | URL |
|---|---|
| Web app | <http://localhost:3000> |
| API | <http://localhost:8000/api/v1> |
| OpenAPI UI | <http://localhost:8000/docs> |
| Liveness / readiness | <http://localhost:8000/health>, <http://localhost:8000/health/ready> |

Both ports bind to `127.0.0.1` only. Endpoint reference: [docs/API_DOCUMENTATION.md](docs/API_DOCUMENTATION.md).

## 19. Folder structure

```
reel-ai/
├── backend/{app,alembic,tests}   Dockerfile, requirements.txt
├── frontend/{src,tests}          Dockerfile, package.json
├── scripts/                      setup, health_check, cleanup, mock_demo
├── docs/
├── storage/                      placeholder; containers use the "media" volume
└── docker-compose.yml, .env.example, Makefile, LICENSE
```

The layout is flatter than the brief's: stage nodes live in one `pipeline.py` and polling, download
and composition are stages of one resumable task instead of separate task modules.

## 20. Database

`projects`, `generation_jobs`, `storyboards`, `scenes`, `assets`, `provider_calls`,
`provider_usage`, `job_events`, `app_settings`. Video files are never stored in the database and no
secrets are stored. See [docs/DATABASE_SCHEMA.md](docs/DATABASE_SCHEMA.md).

## 21. Media storage

`STORAGE_ROOT/{references,images,uploads,scenes,audio,subtitles,exports}/<project>/<asset-id>.<ext>`
plus `temp/`. Provider result URLs are downloaded immediately (HTTPS only, private addresses
rejected, size capped). Old clips and final videos are kept as history until the project is deleted.
An S3 backend can implement the `Storage` protocol; **it is not implemented**.

Copy a file out: `docker compose cp backend:/app/storage/exports ./exports`.
Remove temporary files older than a day: `./scripts/cleanup.sh`.

## 22. FFmpeg composition

1. Each scene is re-encoded to the target size (letterboxed), 30 fps, `yuv420p`, H.264, AAC 48 kHz stereo.
2. A cinematic scene lasts at least its planned duration and long enough for its narration; the last
   frame is held if the clip is short. A presenter scene lasts as long as its lip-synced clip.
3. Scene clips and final output are probed, fully decoded, and real-provider footage is rejected
   when it is almost entirely black or frozen. This is a technical check, not a measure of realism,
   human presence, or lip-sync accuracy. Synthetic mock fixtures skip the visual-quality check.
4. Optional fade through black per scene (not a crossfade).
5. Scenes are concatenated in storyboard order.
6. Music is looped, trimmed, set to its volume, faded in and out, then mixed and limited.
7. Subtitles are burned in; if FFmpeg lacks libass, a selectable track is embedded.
8. The result must pass FFprobe checks (streams, size, duration) and a full decode.

## 23. Tests

```bash
docker compose exec backend pytest            # backend
docker compose exec backend ruff check .

cd frontend && npm ci && npm run typecheck && npm test      # Node 22 recommended
cd frontend && npx playwright install chromium && npm run e2e    # Node 20+; stack in mock mode
```

Normal tests never call a paid or real API. Opt-in real checks (may use credits). The backend
container loads `.env`:

```bash
docker compose exec -e RUN_REAL_PROVIDER_TESTS=1 backend pytest -m real_provider
```

## 24. Mock mode

The default. The mock LLM writes a templated storyboard, "video" is coloured frames with a moving
box, narration is a tone, and a presenter is a still image with audio (**no lip-sync**).

Without Docker, database or keys:

```bash
pip install pydantic httpx           # FFmpeg must be on PATH
python scripts/mock_demo.py demo.mp4
```

## 25. Enabling real providers

Docker Compose reads the root `.env` directly for the backend and worker. Keep real provider
settings and credentials in `.env`; `.gitignore` excludes it. The tracked `.env.example` is a
safe, mock-only template with blank API keys and a placeholder database password. Edit your
existing `.env` rather than copying the template over it.

To use real providers, select the desired providers in `.env` (for example Gemini for
prompt/storyboard generation and Agnes for text-to-video), add rotated API keys there, and set
`ELEVENLABS_VOICE_ID` if using narration. Image generation is disabled by default because its
provider request format is unverified. BytePlus is an alternative video provider; only one video
provider can be selected at a time. Never reuse keys exposed in a chat transcript. Set each
`<NAME>_BILLING` only after checking your account's tier; blank billing is treated as paid.
`ENABLE_PAID_PROVIDERS=true` allows paid or unconfirmed providers, but
`REQUIRE_PAID_GENERATION_APPROVAL=true` keeps every such generation behind **Approve paid
generation**. Agnes trial generation instead requires its one-time 4-second approval.

Restart, open **Providers** in the app, and check the status. "Test connection" makes a real,
non-generating request for Gemini and ElevenLabs; the others only check configuration. To use
BytePlus instead of Agnes, set `VIDEO_PROVIDER=byteplus` and provide its model ID.

## 26. Troubleshooting

| Symptom or code | Fix |
|---|---|
| `PROVIDER_NOT_CONFIGURED` | Set the variables named in the message, restart |
| `PAID_PROVIDERS_DISABLED` | Declare `<NAME>_BILLING=free` or `trial` if true, or enable paid usage |
| `INVALID_API_KEY` | Check key, account and model access |
| `QUOTA_EXHAUSTED`, `INSUFFICIENT_CREDITS` | Job is paused. Top up or wait, then **Retry** |
| `SUBMISSION_UNCERTAIN` | Check the provider dashboard, then Retry |
| `UNSUPPORTED_CAPABILITY` | Pick a resolution or duration the provider supports |
| Job stays `QUEUED` | `docker compose logs celery_worker`; restart it |
| "Cannot reach the backend" | Check `docker compose ps`, `NEXT_PUBLIC_API_URL`, `CORS_ORIGINS` |

More: [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md).

## 27. Security

- Keys live in `.env` on the server; the API returns variable names, never values; logs are redacted.
- Rotate any key exposed in a chat transcript, issue, or log before using it for live requests.
- **There is no user authentication.** Do not expose the ports to a network.
- Uploads are identified by content, fully decoded, size-limited and stored under generated names.
- FFmpeg is run with argument lists, never a shell.
- Change `POSTGRES_PASSWORD` for anything beyond local use.
- You must have permission to upload and generate content using any real person's likeness or voice,
  and the right to use any music.

## 28. Cost and quota

- Billing is declared by you per provider; unknown counts as paid and is blocked.
- Quota or credit errors pause the job and block that provider for `QUOTA_COOLDOWN_SECONDS`
  (an explicit Retry clears the block).
- Submissions are retried automatically only when the provider certainly did not accept them
  (rate limit, connection refused) or an idempotency key protects them.
- `provider_calls` records each call. A cost estimate is stored only if you set `*_COST_PER_SECOND`.
- Remaining balances are not queried or guessed. Magic Hour's reported charge is recorded.
- Cancelling stops local tracking; a task already sent to a provider may still run and be billed.

## 29. Known limitations

- No authentication, no multi-user support, single worker, in-process rate limiting.
- Agnes is text-to-video only here. Agnes image inputs require public URLs, which local storage does not provide.
- BytePlus first-frame image input is disabled until the real request contract is verified.
- A fixed character sheet is included in scene prompts, but character consistency across generated
  scenes is not guaranteed by the providers.
- Final length can differ from the target: presenter scenes follow their speech.
- No sound effects, speaking-style control, music library, crossfades or webhooks.
- Magic Hour's video lip-sync endpoint is not implemented, only talking photo.
- Language support depends on your TTS voice and model.
- Only project creation accepts an `Idempotency-Key`; other actions rely on state checks.
- Project pagination is done in the application, fine for hundreds of projects.

## 30. Roadmap

1. Resolve the duplicate Celery worker and verify interruption recovery; create a pinned Python
   dependency lock from a clean install.
2. Verify each provider with account-confirmed settings and record observed results.
3. Authentication and per-user projects.
4. Presigned URLs for image-to-video, S3 storage.
5. Webhooks, crossfades, sound effects.

## 31. Production considerations

Not production-ready as is. Before deploying: add authentication and TLS, a secrets manager, object
storage, database backups, shared rate limiting, per-job leases that support several workers,
monitoring, retention rules, dependency lock files, content moderation, and a legal review of
provider terms.

## 32. Contributing

Branch from main; add tests with every change; run `pytest`, `ruff check .`, `npm run typecheck` and
`npm test`; never commit `.env`, keys or media; update this README and
`docs/IMPLEMENTATION_STATUS.md` when behaviour changes. Developer notes:
[docs/DEVELOPMENT.md](docs/DEVELOPMENT.md). Licence: MIT (add the copyright holder in `LICENSE`).
