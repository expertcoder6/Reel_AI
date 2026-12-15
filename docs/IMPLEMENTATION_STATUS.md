# Implementation status — updated 2026-12-10

## Latest verification (2026-12-10)

| Check | Result |
|---|---|
| Backend tests on workspace source, with real-provider opt-in disabled | 86 passed, 3 skipped |
| Backend Ruff | Passed |
| Frontend typecheck and unit tests | Passed; 9 tests |
| Frontend production build | Passed; Next.js warned about multiple lockfiles |
| Compose runtime | Backend, PostgreSQL, Redis, worker and frontend healthy; readiness and frontend returned HTTP 200 |
| Gemini prompt-to-storyboard | Succeeded; one valid 4-second cinematic scene matched the paper-boat prompt |
| Agnes real video submission | `PROVIDER_UNAVAILABLE`; job ended `SUBMISSION_UNCERTAIN`; no final MP4 |

The Agnes request may have been accepted despite the missing task ID. Its one-time trial approval is
consumed; do not clear the approval row or retry. Check the provider dashboard before taking further
action. This test did not call BytePlus, Magic Hour, ElevenLabs, or an image provider. No video
quality assessment is possible because no final video was produced.

## Safe full-project audit (current session)

No provider request, paid API call, retry, approval reset, persistent project-database mutation, or
deletion of project data was performed during this audit. The public Agnes site showed a login page; authenticated dashboard
access was unavailable. The local failed job has no provider task ID, so whether Agnes accepted the
uncertain request is **unknown**. Its job ID is
`48909b24-ca47-4c50-a6f0-b77ec2679e47`.

The full backend run completed with 86 passed and 3 real-provider tests skipped before the
provider-status fix; the focused integration file passed afterward with 8 tests. Ruff passed before
and after the change. Frontend tests (9), TypeScript check, Compose health, readiness and the
production build result from the prior verification are recorded above.

| Feature | Status | Test performed | Evidence | Remaining issue |
|---|---|---|---|---|
| Prompt validation and project creation | PASS | Backend schema/API tests; frontend validation test | Empty prompt/script is rejected; valid prompt or script is accepted. | No authentication; local app is intended for single-user development. |
| Gemini prompt understanding and storyboard | PASS | One previously authorized real prompt-to-storyboard request | Gemini returned a valid, matching one-scene, 4-second paper-boat storyboard. The current provider status endpoint reports the adapter available. | This verifies storyboard generation only, not video generation or other prompts. |
| Scene ordering and duration constraints | PARTIAL | Backend schema, workflow and provider-capability tests | Pipeline checks sequential scene numbering and selected-provider duration limits; Agnes requires whole-second 4–12-second clips. | No real scene clips were produced to validate the full storyboard-to-video path. |
| Character descriptions and continuity | NOT VERIFIED | Source trace only | The character sheet is included in each cinematic prompt. Agnes has no reference-image input; BytePlus first-frame input is disabled. | Text prompts do not prove visual identity consistency; no real frames exist to compare. |
| Image generation | BLOCKED | Read active configuration and provider registry | `IMAGE_PROVIDER=none`; current provider status is unsupported. The optional Agnes/BytePlus image adapter assumes an OpenAI-style request/response contract. | No image provider is enabled, and that contract has not been verified. Presenter flow needs an uploaded portrait or an enabled image provider. |
| Agnes video generation | FAIL | One authorized real submission; no retry | The request returned `PROVIDER_UNAVAILABLE`; job became `FAILED` / `SUBMISSION_UNCERTAIN`, with no stored provider task ID or final MP4. | Dashboard existence is unknown; one-time trial approval is consumed. Do not retry or reset. |
| BytePlus video generation | BLOCKED | Read active configuration and adapter | Adapter implements asynchronous text-to-video submit/poll. API key is present, but `BYTEPLUS_VIDEO_MODEL` is unset and BytePlus is not selected. | Model/account access and request contract are unverified. First-frame support is intentionally disabled. |
| Magic Hour presenter generation | NOT TESTED | Adapter/source inspection; no provider request | Configured adapter uploads a portrait and audio for `ai-talking-photo`; provider status is available. | Not full-body motion; no live output or lip-sync quality was checked. |
| ElevenLabs narration | NOT TESTED | Adapter/source inspection; no provider request | TTS adapter is selected and key/model/voice-ID fields are present. | No TTS call; voice ID acceptance, audio quality and account billing terms are unverified. |
| Optional transcription | NOT TESTED | Pipeline/source trace | Faster Whisper is invoked for subtitle timing only when enabled and subtitles are requested. | `TRANSCRIPTION_PROVIDER=none`; model/dependency execution was not tested. |
| Narration and lip-sync | PARTIAL | Code path and backend tests | Cinematic narration is composed separately; presenter validation compares audio/video duration within 0.75 seconds. | Duration matching is not lip-sync validation. No real presenter output was generated. |
| FFmpeg composition and MP4 validation | PARTIAL | Mock workflow tests; FFprobe/full decode of existing files | Four existing outputs are H.264, 1280x720, 8.033 / 8.033 / 15.033 / 20.021 seconds; all decoded successfully. | Database provenance identifies all scene clips as `mock_video` and narration as `mock_speech`; these are not evidence of real-video quality. No real final MP4 exists. |
| Job status, progress and persistence | PASS | Backend API/integration tests; read-only inspection of the failed job | PostgreSQL contains the failed job and its status/error; job/event and project list routes are implemented. | No user authentication or multi-user ownership boundary. |
| Celery recovery and ambiguous submissions | PARTIAL | Backend reliability tests; current worker health/ping | Tests verify recovery polls a stored task rather than resubmitting and that ambiguous submissions are not automatically repeated. One worker is currently healthy and responds to ping. | No live worker interruption/recovery exercise was performed during this audit. A manual retry remains an explicit action and must not be used for this uncertain trial job. |
| History, preview and download | PARTIAL | Frontend preview test; GET of an existing mock asset | Existing mock final download returned HTTP 200, `video/mp4`, 196,852 bytes; UI builds a download/preview URL. | Tested only with mock-derived media, not a real provider output. |
| Failure handling, provider fallback and billing safeguards | PASS | Backend reliability/provider tests; configuration/status inspection | 86 backend tests pass, including approval gates, no automatic fallback, trial consumption, and no automatic repeat of uncertain submissions. Automatic paid fallback is false; paid/unconfirmed calls require approval. | Current paid setting is enabled, and blank billing declarations are treated as paid. Do not approve further generation without confirming account terms. |

### Provider and credential status

Credential values are intentionally omitted. All five provider API-key variables are non-empty in
the local `.env`, which has mode `0600` and is ignored by `.gitignore`; `.env.example` contains
blank keys and mock defaults. Presence does not establish that a key is valid.

| Provider | Adapter and output | Configuration / call evidence | Limitation |
|---|---|---|---|
| Gemini | Storyboard JSON and scene-prompt rewriting | Selected; key/model configured; one real storyboard call succeeded. The provider page now shows the latest recorded call. | Historical success does not validate current credentials; no evidence for video output. |
| Agnes | Text-to-video task and polling; adapter supports 720p and 4–12 whole-second clips | Selected; trial declared; one real submit failed with uncertain outcome. | No task ID/output; dashboard unavailable; trial approval consumed. |
| BytePlus | Async text-to-video task and polling | Key present; model unset; not selected/called. | Account/model and request formats not verified; first-frame image input disabled. |
| Magic Hour | Portrait-plus-audio talking-photo task | Selected; key present; not called. | Not full-body motion; no live result or sync quality evidence. |
| ElevenLabs | Text-to-speech MP3 | Selected; key/model/voice-ID fields present; not called. | Voice ID and TTS output not validated; does not itself provide video/lip-sync. |
| Image adapter | OpenAI-compatible image generation | Disabled (`IMAGE_PROVIDER=none`); no call. | Request/response shape is assumed, not provider-verified. |
| Faster Whisper | Local transcription for subtitle timing | Disabled (`TRANSCRIPTION_PROVIDER=none`); no call. | Dependency/model runtime and transcription accuracy unverified. |

### Video-quality assessment

**NOT VERIFIED.** No real generated MP4 is present. The four existing MP4s were inspected only for
container/codec/dimensions/duration and successful decode; their database provenance is mock video
and mock speech. No claim is made about prompt adherence, motion, scene sequence, identity
consistency, facial expression, gestures, narration quality, lip-sync, artifacts, or real playback
quality. FFprobe and frozen/black-frame checks cannot establish those human-perception qualities.

### Security and billing safety

- The local `.env` contains configured keys but values were not printed. File mode is `0600`, and
  `.gitignore` excludes `.env` while allowing `.env.example`.
- Compose binds the frontend and backend to loopback. The API has no user authentication; do not
  expose it to a network or deploy it as a multi-user service without adding access control.
- Paid providers are enabled in the current local configuration, but one job-level approval is
  required for the planned operations; fresh approval is required for added operations or higher
  estimates. Paid operations without reliable estimates fail closed, and automatic paid fallback is
  false. Empty billing classifications are treated as paid.
- No provider “test connection” endpoint was invoked during this audit.
- **Confirmed reporting defect fixed:** the provider page always showed the static “not tested”
  label, even after a successful real Gemini call. It now reports the latest persisted provider
  call and explicitly warns that this historical result does not validate current credentials.
  The focused integration file passed (8 tests), and Ruff passed on both modified Python files.
  The live status endpoint now reports Gemini's storyboard success and Agnes's failed submission
  with timestamps. No provider request was made for this change.
- No other code defect requiring a safe, evidence-backed patch was confirmed; the documented
  generation blockers and unverified provider contracts remain open.

### Exact next steps

1. Manually check the authenticated Agnes dashboard or contact Agnes support about the uncertain
   submission. Do not retry it, reset its approval, or submit another request.
2. Keep the current trial record and job history intact. Treat provider-side acceptance and any
   resulting charge as unknown until Agnes confirms.
3. If BytePlus is to be used later, first confirm the account/model and billing classification, then
   configure its model ID. Do not use this audit as authorization to make a provider request.
4. Validate the configured ElevenLabs voice ID and Magic Hour/image request contracts only in a
   separately approved, controlled test. No such test was run here.
5. Real video quality remains unverified until a real MP4 is safely produced and manually reviewed.

## Build and runtime verification
Run against the local Docker Compose stack on 2026-12-08. The host has Node 18, so the Playwright
test was run in the Playwright Node 22 image matching the installed package version.

| Check | Result |
|---|---|
| `docker compose up --build -d` | Passed; backend, PostgreSQL, Redis, worker and frontend healthy |
| Frontend image using `npm ci` and `npm run build` | Passed |
| Backend `pytest` in container | 67 passed, 3 opt-in real-provider tests skipped |
| Backend `ruff check .` | Passed with the default cache location |
| Frontend `npm run typecheck` | Passed |
| Frontend `npm test` | 7 passed |
| Playwright `mock-workflow.spec.ts` | Passed twice; created a project, generated and downloaded an MP4 |
| FFprobe on latest mock export | H.264 1280x720 + AAC, 8.03 seconds, 196,852 bytes |
| `/health/ready` and frontend HTTP | Passed; backend reported database, Redis and FFmpeg healthy |
| Alembic current/head | `0001` / `0001`; schema tables present in the running PostgreSQL database |
| Celery inspect ping | Two workers responded; no active tasks at check time |
| Python dependency lock / clean install | Not completed; `requirements.txt` still uses version ranges and the backend install layer was cached |
| Frontend lockfile | `frontend/package-lock.json` generated; `npm ci` passed in the Docker build and Playwright runner |

The end-to-end mock workflow traversed the API and persisted job pipeline using the running
PostgreSQL/Redis services, Celery and LangGraph. This verifies ordinary mock execution, not recovery
after a worker interruption. Compose also reports an orphan `reel-ai-worker-1` in addition to the
declared `celery_worker`; both answered Celery ping. Do not treat worker-restart recovery as verified
until the duplicate worker is resolved and an interruption test is run.

## Local changes validated outside Docker (2026-12-09)

The latest source tree was tested in the isolated Python environment with temporary FFmpeg binaries:

| Check | Result |
|---|---|
| Backend `pytest` | 72 passed, 3 opt-in real-provider tests skipped |
| Backend `ruff check .` | Passed |
| Frontend `npm run typecheck` | Passed |
| Frontend `npm test` | 8 passed |

These runs did not call real providers or re-run the Docker/Playwright stack.

The source now asks for cinematic shot details and one recurring-character sheet, includes that sheet
in every scene prompt, and constrains storyboard clip lengths to the selected video provider's
capabilities. It also checks real-provider scene/final footage for near-total blackness or frozen
frames; mock fixtures retain their synthetic behavior and skip those visual checks. BytePlus
first-frame references remain disabled until their request format is verified. The Create page now
has three example prompts and discloses that talking-photo output is not full-body motion.
Provider selection and scene status now log the selected provider, adapter class, mock/real mode, and
whether a scene clip came from a local path or a downloaded provider URL. Logs omit credentials,
prompts, and provider URLs. These source changes were rebuilt into the current Compose backend and
worker on 2026-12-10.

## Pending real-provider verification
The Gemini storyboard call succeeded, but the Agnes submission outcome is uncertain and no final
video was produced. Check the Agnes account dashboard before any further request. BytePlus, Magic
Hour, ElevenLabs, and image-provider calls remain untested. Invalid-key handling, quota behavior,
audio duration, actual cost, and image request/response shapes remain unverified.

## Historical runtime placeholder-video diagnosis (2026-12-09)

At that time, the local `.env` contained no provider-selection entries. Inside the then-running
backend and Celery containers, `VIDEO_PROVIDER` (and the other provider-selection variables) was
unset. `Settings` therefore applied its `mock` defaults. `ProviderRegistry` selected `MockVideo`,
and the latest `provider_calls` rows for that project recorded `mock_video` submissions for every
scene; the corresponding stored scene clips also identified `mock_video`.

`MockVideo.poll()` calls `mock_media.render_clip()`, which creates a solid FFmpeg `color` source and
draws a white rectangle over it. That is the direct source of the colored background and moving
square. This is expected mock output, not a real-provider response being replaced downstream.

Those Compose services used built images without source-code bind mounts. The backend and worker
started before the host `pipeline.py` modification, and their loaded file hash differed from the host
file. The current backend and worker have since been rebuilt from the workspace source.

No real-provider result URL was involved in this generation. The mock adapter returns a local
`result_path`; for real adapters, the pipeline uses `result_url`, downloads it, stores the clip as a
scene asset, and then passes that stored path to FFmpeg. Provider errors flow to failed scene/job
states; the registry has no mock fallback chain.

## Acceptance criteria
| Area | State |
|---|---|
| Mock workflow creates and downloads an MP4 | Verified by Playwright |
| Real 15–20 second coffee-shop video | Pending; the 4-second test produced no MP4 after an uncertain Agnes submission |
| Invalid-key and quota errors pause the job and appear in UI | Pending real-provider verification |
| Worker restart during generation resumes without duplicate paid submission | Not verified; one worker is currently running |
| Mock mode without keys | Verified by backend and Playwright tests |

## Still not verified or implemented
- Agnes video generation and its response shape; the submission outcome was uncertain. BytePlus,
  Magic Hour, ElevenLabs, and image-provider live behavior are also unverified.
- Human presence, visual realism, identity consistency, natural gestures, and lip-sync are not
  machine-validated. The black/frozen checks are technical safeguards only.
- Worker restart/recovery against Redis/PostgreSQL, and SQL repository concurrency/failure cases.
- faster-whisper transcription, S3 storage, authentication, sound effects, speaking style, music
  library, crossfades, webhooks, Magic Hour video lip-sync, remote task cancellation, mock transcriber.

## Remaining tasks
1. Test interruption and recovery with a mock job using the single current worker.
2. Generate and verify a pinned Python dependency lock from a clean install.
3. Check the Agnes dashboard for the uncertain submission; do not retry unless the provider confirms
   no task was accepted. The one-time app trial grant is consumed.
4. Confirm remaining account model IDs and billing individually before testing those providers.
5. Verify provider request contracts and first-frame support with account-confirmed settings before
   enabling reference images or making paid generation calls.
