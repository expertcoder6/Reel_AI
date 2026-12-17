# Reel AI architecture audit — 2026-12-16

## Scope

This audit covers the checked-out source, its current Compose runtime, the persistent job and asset
pipeline, provider approval, and local media validation. Provider credentials were not read into the
report. No provider APIs were called, no provider credits were spent, and no project data was deleted
or reset.

## Architecture and execution path

```mermaid
flowchart TD
    UI[Next.js project workflow] --> API[FastAPI]
    API --> DB[(PostgreSQL: jobs, scenes, assets, events)]
    API --> Q[(Redis queues)]
    Q --> CW[Single Celery worker]
    CW --> LG[LangGraph coordinator]
    LG --> G[Gemini: storyboard and rewrite]
    G --> SB[Validated, user-approved storyboard]
    SB --> AP[Complete provider cost plan and explicit approval]
    AP --> V[Magic Hour: visual clips, audio=false with ElevenLabs]
    AP --> T[ElevenLabs: canonical narration assets]
    V --> LS[Optional Magic Hour Lip Sync with exact narration asset]
    T --> LS
    LS --> RV[Human review when Lip Sync was requested]
    RV --> C[FFmpeg: one dialogue source, optional separate music]
    C --> P[FFprobe and full decode validation]
    P --> DB
    DB --> UI
```

The API persists a project and job, then dispatches only the job ID. The worker routes from persisted
job status, asks Gemini for a storyboard, validates it, and waits for storyboard approval. Preflight
then estimates the complete planned set of provider operations and waits for one job-level approval.
After approval, the pipeline creates visuals and speech, optionally lip-syncs scenes explicitly
marked as visible speaking characters, validates assets, composes the MP4, probes and decodes the
result, and only then marks the job complete. Saved provider task IDs and operation IDs support safe
resume; uncertain submissions remain blocked from automatic resubmission.

PostgreSQL contains jobs, scenes, provider calls, usage, assets, and job events. Redis carries Celery
dispatches. Media files use the persistent Compose volume. The frontend polls persisted state and
provides storyboard, cost, scene review, failure, and final playback actions.

## Confirmed defects and repairs

- Gemini schema sanitization removed every key named `title`, including the storyboard's actual
  `properties.title`, while retaining `title` in `required`. The schema now traverses JSON Schema
  positions so property names remain intact, checks every `required` list, and omits locally generated
  scene IDs from Gemini's response schema. HTTP 400 schema errors remain permanent failures.
- Pydantic root validation errors have an empty location; the former formatter emitted
  `fields: [""]`. Diagnostics now report `$`, issue types and messages, response finish/safety/token
  metadata, and JSON error positions without logging prompt or response text.
- Storyboard scenes were silently renumbered. Scene numbers must now be sequential and explicit;
  scene IDs are generated and validated as unique UUIDs, survive editor reorder/save, and become the
  persisted scene IDs. Storyboard target duration and scene-duration sum must match the project
  request within 0.5 seconds before approval.
- The README described native Magic Hour audio mixed with separate narration. The current policy is
  explicit: with ElevenLabs selected, Magic Hour receives `audio=false`; narration assets own scene
  dialogue; optional music is mixed independently. Presenter clips fit the approved speech duration.
- Final validation previously checked dimensions and duration but not stream start alignment or
  detailed output format. FFprobe now records video/audio durations and start times, frame rate,
  sample rate and channels. Final MP4 validation requires one audio stream, H.264/AAC, 30 fps,
  48 kHz stereo, aligned starts, expected durations, and a full successful decode.
- Provider HTTP timeouts were all represented by one scalar. Connect/read/write/pool timeouts can
  now be set independently; blank read/write values inherit `PROVIDER_TIMEOUT_SECONDS`. Retries
  remain bounded, jittered, honor safe `Retry-After` values, and apply only to transient and safe
  submissions. Gemini read timeouts are treated as ambiguous outcomes and are never automatically
  resubmitted.
- Speech and Lip Sync operation identities now remain stable on resume and receive fresh identities
  after an explicit scene regeneration. Stale Lip Sync task metadata is archived and cleared when a
  scene is reset. Unknown paid estimates block generation; ElevenLabs estimates follow its
  configured model rate, and custom rates require explicit configuration.

## Provider and product limitations

- Magic Hour documents expose a toggleable audio field for LTX-2.5; the adapter sends the explicit
  false value for the ElevenLabs workflow. LTX-2.5 is absent from Magic Hour's current
  reference-capable model list. Character sheets and prompts help describe recurring people but do
  not guarantee the same face across generated shots.
- Lip Sync requires a visible suitable face and exact audio/video pairing. This app validates asset
  identity, video presence, duration, decoding and final stream policy, then requires user review.
  It does not run an automatic face detector or perceptual mouth-sync score; provider success and
  media validation alone do not prove natural lip movement.
- Talking Photo is a portrait animation workflow, not full-body generation. Provider visual quality,
  voice naturalness and identity continuity require human review of a real output.
- No alternative Gemini model or paid provider fallback is silently selected. Unknown provider
  pricing stops paid generation until the rate is known.

## Gemini planning latency follow-up

The reported 120-second timeout happens before video-provider work. The code path is one synchronous
`generateContent` request in `SCRIPT_GENERATING`; video duration does not change the HTTP timeout,
but it increases requested storyboard output. Previously the model received the global scene ceiling
(up to 20 scenes), rich per-scene fields, no output-token cap, and the model-default reasoning level.
This made 30/60-second plans substantially larger than a short plan. The 120-second `ReadTimeout`
was also retried twice because the Gemini POST was marked idempotent, yielding up to three long,
potentially billable requests after the provider may already have processed the first.

The request now targets one concise scene per roughly six seconds, bounded by provider minimum and
maximum clip durations and the configured scene ceiling. For 5, 15, 30 and 60 seconds this yields
1, 3, 5 and 10 scenes under the normal 2–12 second provider range. A duration-scaled
`maxOutputTokens` limit (2,048 / 2,560 / 3,584 / 6,144 for those cases, capped at 8,192) prevents
unbounded responses. Gemini 3+ uses `thinkingLevel=LOW`; older configured model families omit that
field. The writing instructions still require continuity, exact supplied dialogue, character
identity, visible actions/body language, facial expression, framing, lighting, lens and movement.
The final video duration remains the validated sum of scene durations and is independent of model
latency.

Gemini still returns one complete storyboard response. A successful response is validated and saved
as a versioned `StoryboardRecord` before moving to storyboard approval; redelivery in that later
state does not call Gemini again. This update does not introduce a second billable planning call.
Provider call records include target duration, planned scene count, prompt/schema character counts,
output token cap, model/response IDs, finish reason and token usage; prompt and generated text are
not persisted in these diagnostics.
503 and 429 responses retain bounded backoff with jitter and `Retry-After`. A Gemini `ReadTimeout`
or `WriteTimeout` is returned as non-retryable `PROVIDER_TIMEOUT` with `outcome_uncertain=true`; the
user must not blindly retry the same request, because a synchronous API offers no reliable result
lookup after the response is lost. Connect/pool timeouts and explicit transient HTTP responses
retain their existing separate handling. Invalid or token-truncated output is not blindly retried.

Mocked duration coverage validates planning budgets for 5/15/30/60 seconds, content continuity and
direction fields, no read-timeout resubmission, transient 503 recovery, and storyboard persistence.
No real-provider latency or billing behavior was measured.

## Magic Hour Lip Sync capability repair

The observed `UNSUPPORTED_CAPABILITY` error was accurate: the active `.env` had
`ENABLE_MAGIC_HOUR_LIP_SYNC=false`. The API and Celery worker both read the same Compose
`env_file`; the flag did not activate provider support by itself. Magic Hour documents a separate
`POST /v1/lip-sync` file workflow that accepts a video asset and an audio asset, then returns a
video-project ID for polling. The selected LTX-2.5 text-to-video endpoint supports silent video via
`audio=false`, so LTX-2.5 plus ElevenLabs MP3 is a supported input combination.

Approval now checks the selected video, speech and Lip Sync providers, required credentials,
resolution, aspect ratio and scene duration before it changes storyboard/job state. Disabled or
missing capabilities return a clear unsupported-capability response. Startup rejects an enabled
flag with mismatched providers or missing keys/configuration. `/settings` reports safe status
booleans; the storyboard editor disables new Lip Sync selections when unavailable while still
allowing an existing selection to be unchecked. The worker repeats the check for configuration
drift and fails clearly instead of silently skipping a required operation.

When enabled, the approved plan contains LTX-2.5 video, ElevenLabs narration and one Magic Hour
Lip Sync operation for each explicitly marked cinematic speaker scene. Video requests use
`audio=false`; the adapter uploads the generated clip and narration MP3, submits the documented
file fields with a stable idempotency key, polls the project and downloads to a separate asset.
The original clip and narration remain intact. The compositor uses the reviewed synchronized
video for visuals and the original narration asset as the single dialogue source, discarding audio
from the video or Lip Sync render. Optional music remains separate. Lip Sync output requires
manual review before final composition.

Magic Hour documents Lip Sync Lite at one credit per output frame. The approval estimate
conservatively uses the requested 12 fps cap and scene duration (`ceil(seconds × 12)`); actual
charged credits are recorded from the provider. `MAGIC_HOUR_LIP_SYNC_CREDITS_PER_FRAME` is only an
override for account-specific pricing. The active `.env` now enables the feature after checking
that the selected providers and required credential fields are present. This does not approve or
run any job; the existing job-level approval remains required.

Lip Sync changes mouth motion from supplied audio; it does not create scene acting or body movement.
Those remain instructions to LTX-2.5 and require human review. The API accepts files independent of
a specific video model, but quality depends on a clearly visible, suitably framed speaking face
and compatible audio/video durations. The mocked end-to-end workflow validates integration and
asset ownership, not real provider quality or credits.

## Compatibility and data

Migration `0002` is additive: it adds scene direction and speaking-intent columns and allows the
Lip Sync review state. The inspected live database was already at `0002 (head)`. No migration
rollback, table reset, record deletion, job approval, or provider request was performed during this
audit. Existing API routes and approval flow remain; the review route and state are additive.

## Verification

- Full backend test tree in an isolated Docker image with `--network none` and real-provider tests
  explicitly disabled: **171 passed, 3 skipped** after the Gemini latency follow-up.
- Ruff in the same image: passed.
- Frontend Vitest: **12 passed**.
- TypeScript: passed with `npm run typecheck -- --incremental false` (the normal script tries to
  write a read-only `tsconfig.tsbuildinfo` in this workspace).
- The backend image includes FFmpeg and FFprobe; both were also found inside the running backend and
  worker containers. Full workflow tests generated, probed and decoded local mock MP4s.
- Live Compose inspection before the final source rebuild found backend, worker, frontend,
  PostgreSQL and Redis healthy; one Celery worker; no active, reserved or scheduled tasks; and no
  jobs in an executing status. The six jobs awaiting user approval and all existing jobs/assets were
  left untouched.
- After rebuilding the backend, worker and frontend images, all five Compose services reported
  healthy. Backend readiness returned database, Redis and FFmpeg as healthy; FFmpeg/FFprobe 7.1.6
  were accessible inside the worker. Backend and worker source hashes matched the checked-out
  Gemini, pipeline, FFmpeg and composer files. The database remained at migration `0002 (head)`.
- A read-only post-rollout count showed one more failed job than the earlier snapshot. Its latest
  failure timestamp was 2026-12-16 07:05:20 UTC, before the rollout check at approximately
  07:06:45 UTC. There were zero provider-call records since that rollout timestamp. This indicates
  the count changed before the image rollout; its individual provider failure remains an existing
  job record and was not retried or modified.
- Before the Gemini timeout rollout, active/reserved/scheduled Celery queues and persisted executing
  job states were empty. The backend and worker were then rebuilt; both report healthy, and backend
  readiness is healthy for database, Redis and FFmpeg. The deployed Gemini, HTTP wrapper and
  pipeline file hashes match source. Queues remained empty. No database migration was added for
  this follow-up.
- These tests do not verify real-provider generation or perceptual output quality.

## Controlled provider test

1. Confirm `ENABLE_MAGIC_HOUR_LIP_SYNC=true`, Magic Hour video/avatar, ElevenLabs speech, the
   intended voice and configured credentials. Leave paid generation approval enabled. The estimate
   uses Magic Hour's published Lite rate unless an account-specific override is configured.
2. Create one short vertical scene with a clear, front-facing speaker and finalize the dialogue.
   Mark the speaker visible and request Lip Sync explicitly. Leave background music off for the
   initial audio ownership check.
3. Review the storyboard and complete job cost plan. Confirm every operation and estimate is
   present, Magic Hour video audio is disabled, and no unexpected scene operation appears. Approve
   the job manually once.
4. Inspect the generated narration and Lip Sync preview against the exact dialogue, including the
   first and final words, visible face, mouth timing and scene identity. Approve the review gate only
   after that inspection.
5. Listen to the final MP4 and run `ffprobe -v error -show_entries
   stream=index,codec_type,codec_name,start_time,duration,avg_frame_rate,sample_rate,channels
   -show_entries format=duration -of json <file.mp4>`. Confirm one final AAC audio stream and the
   expected duration and alignment. A 402 response must pause the job; do not resubmit an uncertain
   operation automatically.
