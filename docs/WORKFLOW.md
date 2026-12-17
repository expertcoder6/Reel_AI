# Workflow

| State | Work | Next |
|---|---|---|
| QUEUED | Decide: new script, or resume after approval | SCRIPT_GENERATING / REFERENCE_GENERATING |
| SCRIPT_GENERATING | LLM storyboard, validate, check limits, save version | AWAITING_STORYBOARD_APPROVAL |
| AWAITING_STORYBOARD_APPROVAL | User edits and approves (or `auto_approve`) | REFERENCE_GENERATING |
| REFERENCE_GENERATING | Check providers, prepare all planned operations and complete estimates; wait for one job-level approval before generation | SCENE_GENERATING |
| SCENE_GENERATING | Reserve the approved credit budget; submit and poll cinematic scenes one at a time | VOICE_GENERATING |
| VOICE_GENERATING | Synthesize planned narration; reuse saved audio | LIP_SYNC_GENERATING |
| LIP_SYNC_GENERATING | Submit and poll explicitly requested Lip Sync operations for visible speakers; bind each result to its source video and narration asset | AWAITING_LIP_SYNC_REVIEW / ASSET_VALIDATING |
| AWAITING_LIP_SYNC_REVIEW | User watches each requested Lip Sync output and approves continuing | LIP_SYNC_GENERATING |
| ASSET_VALIDATING | Check ordering, files, full decode, audio policy and scene duration | COMPOSING |
| COMPOSING | FFmpeg | FINAL_VALIDATING |
| FINAL_VALIDATING | Check one final audio stream, codecs, dimensions, frame rate, sample rate, channels, stream start times, duration and full decode; save storyboard and metadata JSON | COMPLETED |

- Every stage skips work that is already done, so retry and regeneration only redo what is missing.
- A failed scene does not stop other scenes; the job fails after they finish.
- A failed presenter scene is never replaced with a cinematic clip.
- Quota or credit errors: `PAUSED_QUOTA`. Paid provider without approval: `AWAITING_USER_APPROVAL`.
- A single job-level approval covers the prepared provider/model/scene operations and their estimated
  credit budget. Paid operations without a documented estimate fail closed. Free operations without
  estimates are listed explicitly as unknown. A higher estimate or operation outside the saved scope
  pauses for fresh approval; no automatic paid fallback is used.
- Scene statuses distinguish queued (`PENDING`/`SUBMITTED`), `SUBMITTING`, `PROCESSING`,
  `COMPLETED`, and `FAILED`. The worker submits eligible scenes automatically, one asynchronous
  scene at a time, and polls persisted task IDs after restart rather than resubmitting them. Do not
  retry an uncertain speech submission: the provider may have accepted it without returning audio.
- Approval keys identify the pending job plan. The job transition, budget, approval metadata,
  project status, and history event commit in one database transaction. Repeating an accepted key is
  idempotent and cannot authorize a later plan.
- Queue submission is recorded before Celery dispatch. If the broker does not accept a message, the
  API reports `QUEUE_UNAVAILABLE` and the job exposes a safe **Retry job dispatch** action. This
  retries orchestration from persisted state; it does not reset provider task IDs or resubmit
  uncertain provider requests.
- Magic Hour polling follows the documented `queued`, `rendering`, `complete`, `error`, and
  `canceled` statuses. Unexpected values fail explicitly instead of polling until timeout.
- Editing a completed scene marks it `PENDING`; choose Regenerate to rebuild the video. The previous
  final video stays visible until the new one passes validation.
- Lip-sync perceptual quality and face suitability are not measured automatically. Review the result
  before continuing; do not treat the provider's success response as proof of accurate mouth motion.
- Magic Hour LTX 2.5 does not appear in the provider's current reference-capable model list. Prompted
  character descriptions help, but cannot guarantee identity consistency with that model.
