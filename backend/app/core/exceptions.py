"""Stable error codes shared by the pipeline, providers and API."""
from __future__ import annotations

# code -> (default message, retryable by the user or the system, HTTP status)
ERRORS: dict[str, tuple[str, bool, int]] = {
    "VALIDATION_ERROR": ("The request is not valid.", False, 422),
    "NOT_FOUND": ("The requested item does not exist.", False, 404),
    "CONFLICT": ("That action is not allowed in the current state.", False, 409),
    "RATE_LIMITED_LOCAL": ("Too many requests. Try again shortly.", True, 429),
    "UPLOAD_REJECTED": ("The uploaded file was rejected.", False, 400),
    "INVALID_API_KEY": ("The provider rejected the API key.", False, 502),
    "PROVIDER_NOT_CONFIGURED": ("The provider is not configured.", False, 409),
    "PROVIDER_DISABLED": ("The provider is disabled.", False, 409),
    "PAID_PROVIDERS_DISABLED": ("This provider is not marked free and paid usage is disabled.", False, 402),
    "PAID_APPROVAL_REQUIRED": ("Paid generation needs your approval.", False, 402),
    "GENERATION_APPROVAL_REQUIRED": ("Review the job's provider plan and estimated credits, then approve generation.",
                                     False, 402),
    "GENERATION_COST_UNKNOWN": ("A paid generation operation has no reliable cost estimate and cannot be approved.",
                                False, 409),
    "QUEUE_UNAVAILABLE": ("Generation is approved, but the worker queue did not accept the task. Retry dispatch.",
                          True, 503),
    "TRIAL_APPROVAL_REQUIRED": ("Agnes trial generation needs explicit one-time approval.", False, 402),
    "TRIAL_GENERATION_LIMIT_REACHED": ("The one-time Agnes trial generation is reserved or already used.",
                                       False, 409),
    "TRIAL_GENERATION_DISABLED": ("The one-time Agnes trial gate is only available for an Agnes trial account.",
                                 False, 409),
    "CALL_LIMIT_REACHED": ("The per-job provider call limit was reached.", False, 429),
    "PROVIDER_UNAVAILABLE": ("The provider is temporarily unavailable.", True, 503),
    "PROVIDER_TIMEOUT": ("The provider did not respond in time.", True, 504),
    "RATE_LIMITED": ("The provider rate limit was exceeded.", True, 429),
    "QUOTA_EXHAUSTED": ("The provider quota is exhausted.", True, 429),
    "INSUFFICIENT_CREDITS": ("The provider account has insufficient credits.", True, 402),
    "UNSUPPORTED_CAPABILITY": ("The provider does not support this request.", False, 422),
    "PROVIDER_REQUEST_REJECTED": ("The provider rejected the request.", False, 502),
    "PROVIDER_BAD_RESPONSE": ("The provider returned an unexpected response.", True, 502),
    "GENERATION_FAILED": ("The provider reported that generation failed.", True, 502),
    "SUBMISSION_UNCERTAIN": ("A provider task may already exist. Check the provider dashboard and "
                             "reconcile the task before retrying.", False, 409),
    "PRESENTER_IMAGE_REQUIRED": ("A presenter image is required.", False, 422),
    "DOWNLOAD_FAILED": ("Downloading the generated file failed.", True, 502),
    "MEDIA_INVALID": ("A media file is missing or corrupted.", True, 422),
    "FFMPEG_FAILED": ("Video processing failed.", True, 500),
    "INTERNAL_ERROR": ("An unexpected error occurred.", True, 500),
}

QUOTA_CODES = {"QUOTA_EXHAUSTED", "INSUFFICIENT_CREDITS"}


class AppError(Exception):
    def __init__(self, code: str, message: str | None = None, *, retryable: bool | None = None,
                 safe_to_resubmit: bool = False, details: dict | None = None):
        default_message, default_retryable, status = ERRORS[code]
        self.code = code
        self.message = message or default_message
        self.retryable = default_retryable if retryable is None else retryable
        # True only when the provider certainly did not accept (and bill) the request.
        self.safe_to_resubmit = safe_to_resubmit
        self.details = details or {}
        self.http_status = status
        super().__init__(f"{code}: {self.message}")

    def as_dict(self) -> dict:
        return {"error": {"code": self.code, "message": self.message,
                          "retryable": self.retryable, "details": self.details}}
