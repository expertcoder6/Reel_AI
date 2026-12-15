# Provider setup

Documentation was reviewed on **2026-12-15**. No endpoint has been called with real credentials.
The local `.env` selects Gemini for storyboards, Agnes Flash for video, Magic Hour for talking-photo
avatar, and ElevenLabs for narration. Image generation is explicitly disabled because both image
adapters use an unverified OpenAI-style payload. Agnes billing is declared as `trial`; other real
provider billing declarations remain unconfirmed, so paid providers stay disabled. Trial generation
is blocked until one eligible 4-second job is explicitly approved, and the database enforces one
approval and one submission across the deployment.
Never copy credentials into this document.

| Provider | Verified from docs | Still to confirm | Source |
|---|---|---|---|
| Agnes video | Current Flash model ID `agnes-video-2.5-flash`; `POST /v1/videos` with Bearer auth, `mode: text`, whole-second `seconds` from `"4"`–`"12"`, fixed `size: 720P`; poll `GET /agnesapi` with `video_id` and `model_name`; completed response has top-level `url`; Flash documents 16:9 output as 1280x704 | Real account access, rate limits, quota response shape, and downloaded output still require live verification | https://agnes-ai.com/en/docs/agnes-video-25-flash |
| BytePlus video | `POST` and `GET /contents/generations/tasks`; statuses; `content.video_url` | Model-specific limits and base64 first-frame input; image-to-video is disabled in the adapter pending verification | https://docs.byteplus.com/docs/en/modelark/video-generation-tutorial.md |
| Magic Hour video | `POST /v1/text-to-video` with fixed `model: ltx-2.5`, explicit `resolution: 480p`, `audio: true`, and Idempotency-Key; the matching estimate request also sets `audio=true`; poll `GET /v1/video-projects/{id}` | Account Free-plan entitlement, balance, and actual audio output remain unverified; estimates do not validate plan or balance | https://docs.magichour.ai/api-reference/video-projects/text-to-video and https://docs.magichour.ai/api-reference/video-projects/estimate-video-credits |
| Magic Hour Talking Photo | Upload URLs, `POST /v1/ai-talking-photo` with explicit `resolution: 480p`, `GET /v1/video-projects/{id}`, and Idempotency-Key | The documented video estimate endpoint does not include Talking Photo, so Reel AI displays estimated credits as unknown; account balance remains unverified | https://docs.magichour.ai/api-reference/video-projects/ai-talking-photo |
| ElevenLabs | `POST /v1/text-to-speech/{voice_id}`, default MP3 format | Voice check call `GET /v1/voices/{id}` | https://elevenlabs.io/docs/api-reference/text-to-speech/convert |
| Gemini | Adapter uses `:generateContent`, structured JSON output, and supports storyboard generation and scene rewrites. The current model catalog lists `gemini-3.8-flash` as stable and supports structured output. | Account-specific access and billing tier remain unverified; free-tier use has separate data-use terms | https://ai.google.dev/api/generate-content and https://aistudio.google.com/docs/models/gemini-3.8-flash |
| Images | Agnes and BytePlus registry entries both use `OpenAIStyleImage` | **Both request and response shapes are assumed, not verified. `IMAGE_PROVIDER=none` avoids fake or unverified images.** | https://github.com/AgnesAI-Labs/AgnesAI-Models |

## Notes
- The Gemini model page lists `gemini-3.8-flash` as stable and shows a free tier, but that does not
  verify this API key's account entitlement. The adapter does not probe the account because live
  provider requests require explicit approval. `GEMINI_BILLING` remains blank until the account tier
  is confirmed; the application's paid-provider gate therefore blocks calls.
- The Agnes Video 2.5 Flash documentation identifies the model as `agnes-video-2.5-flash`; it is
  720P-only and rejects non-empty video reference inputs. Confirm account access before generation.
- Agnes documents a 720P list price of `$0.025/second` and a temporary `$0` Angel User Trial price.
  Do not assume the promotion applies to your account: confirm plan, points, and billing before
  generation. At list price, a four-second scene is approximately `$0.10`.
- The Agnes adapter is text-to-video only. It does not send local reference images, and the composer
  does not retain cinematic clip audio as narration.
- Agnes image inputs must be public URLs, so local reference images are not sent.
- Magic Hour implements an AI Talking Photo workflow: a still portrait animated against an audio
  track. It does not provide full-body motion or hand gestures. A presenter portrait is required;
  since image generation is disabled, upload one before a presenter workflow. Talking Photo
  resolution is explicitly fixed at 480p. ElevenLabs creates the speech audio first, which is sent
  into Talking Photo and also retained for the final mix. Its credit estimate is unknown because
  the documented estimate endpoint does not list this operation.
- Magic Hour LTX 2.5 requests native audio. The matching estimate includes `audio=true`. The
  pipeline rejects a completed Magic Hour cinematic result without an audio stream and preserves
  that stream during FFmpeg composition, mixing narration rather than replacing it.
- Selecting `VIDEO_PROVIDER=magic_hour` uses the Free-eligible LTX 2.5 model at 480p only.
  Set `MAGIC_HOUR_BILLING=free` only after confirming the account is actually on the Free plan;
  billing classification is operator-supplied, not checked by Reel AI. The backend first requests
  a non-generating credit estimate, then waits for approval before submitting each scene. The
  estimate does not verify account balance or plan eligibility. The estimate and create requests
  both use the same integer output duration; fractional storyboard durations are rounded up.
- Every real video, Talking Photo, and speech operation waits for its own approval. Magic Hour
  text-to-video displays the provider estimate; ElevenLabs and Talking Photo show usage as unknown
  because this integration has no documented compatible credit estimate for those operations.
  Provider/API errors remain visible; ambiguous video, Talking Photo, or speech submissions are not
  automatically retried.
- ElevenLabs implements MP3 text-to-speech with `eleven_multilingual_v2`. `ELEVENLABS_BILLING`
  must reflect the account's verified plan; a blank value is unconfirmed and remains blocked while
  paid providers are disabled. The local `ELEVENLABS_VOICE_ID` is unset.
- BytePlus advertises text-to-video only to the workflow. Do not enable first-frame references
  until the request format (including adaptive ratio behavior) is verified against the real API.
- Quota detection is based on HTTP status and keywords. Capture a real quota error and refine
  `providers/http.py` if it is classified wrongly.

## Verification checklist (per provider)
1. Rotate any key exposed outside the local `.env`; never paste the replacement in chat or logs.
2. For the Magic Hour Free-plan route, select `VIDEO_PROVIDER=magic_hour`,
   `AVATAR_PROVIDER=magic_hour`, `MAGIC_HOUR_BILLING=free` (only after verifying the account),
   and `SPEECH_PROVIDER=elevenlabs`. Keep paid generation disabled; do not declare a provider free
   or trial without verifying the account. The video model is fixed in code to `ltx-2.5`, and both
   Magic Hour video operations request 480p explicitly.
3. Rebuild/recreate backend and worker; Compose gives both services the same root `.env` via the
   shared backend anchor. Confirm their effective settings and adapter modes without printing keys.
   The actual containers could not be inspected during this configuration change.
4. Create a 4-second 720P cinematic project, inspect and reduce the storyboard to exactly one
   4-second cinematic scene, then use **Approve one 4-second trial video**. This sends at most one
   Agnes generation request; a failed/ambiguous request cannot be retried through the application.
5. Check `provider_calls`, the saved asset's provider and probed dimensions, decoded final MP4, and
   the provider's own dashboard. Record the date and result in IMPLEMENTATION_STATUS.md.

The one-time grant is stored in the existing unique-key `app_settings` table, so this change does
not require a schema migration. Do not delete its `agnes_trial_generation_approval` row to reset
the limit; doing so could permit a second billable request.

The provider keys visible in the IDE/chat context must be rotated before any real-provider use.
This configuration update did not read or print their values and did not call any provider.

## Adding a provider
Implement the base class in `providers/base.py`, add a factory in `providers/registry.py`, add
settings and `missing_for`, and write tests with `httpx.MockTransport`.
