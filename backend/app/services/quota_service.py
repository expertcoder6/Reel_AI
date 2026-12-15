"""Deterministic provider authorisation. The LLM has no influence on these rules."""
from __future__ import annotations

from datetime import timedelta

from app.container import Context
from app.core.exceptions import AppError
from app.providers.base import Provider
from app.schemas.records import Job, ProviderCall, ProviderUsage, utcnow


def cooldown_active(ctx: Context, provider: str) -> str | None:
    now = utcnow()
    for row in reversed(ctx.repo.list(ProviderUsage, provider=provider)):
        if row.observation == "cleared":
            return None
        if row.unavailable_until and row.unavailable_until > now:
            return row.observation
    return None


def provider_status(ctx: Context, provider: Provider) -> str:
    info = provider.info
    if info.name in ctx.runtime()["disabled_providers"]:
        return "disabled"
    if info.missing:
        return "not_configured"
    blocked = cooldown_active(ctx, info.name)
    if blocked == "quota_exhausted":
        return "quota_exhausted"
    if blocked:
        return "temporarily_unavailable"
    if info.billing in ("paid", "") and not ctx.settings.enable_paid_providers:
        return "disabled"
    if info.name == "agnes" and info.billing == "trial":
        approval = ctx.repo.get_agnes_trial_approval()
        if approval is None:
            return "trial_approval_required"
        if approval.get("state") == "approved":
            return "trial_reserved"
        if approval.get("state") == "consumed":
            return "trial_consumed"
        return "disabled"
    return "available"


def authorize(ctx: Context, job: Job, provider: Provider, *, count_call: bool = True,
              require_paid_approval: bool = True) -> None:
    info = provider.info
    if info.name in ctx.runtime()["disabled_providers"]:
        raise AppError("PROVIDER_DISABLED", f"{info.name} is disabled in settings.")
    if info.missing:
        raise AppError("PROVIDER_NOT_CONFIGURED", f"{info.name} needs: {', '.join(info.missing)}")
    blocked = cooldown_active(ctx, info.name)
    if blocked == "quota_exhausted":
        raise AppError("QUOTA_EXHAUSTED", f"{info.name} reported exhausted quota or credits.")
    if info.billing in ("paid", ""):
        if not ctx.settings.enable_paid_providers:
            raise AppError("PAID_PROVIDERS_DISABLED",
                           f"{info.name} billing is '{info.billing or 'unconfirmed'}'. Confirm a free or "
                           "trial tier in .env, or enable paid providers.")
        if (require_paid_approval and ctx.settings.require_paid_generation_approval
                and not job.paid_approved):
            raise AppError("PAID_APPROVAL_REQUIRED", f"Approve paid generation with {info.name}.")
    if count_call and not info.is_mock:
        used = len([c for c in ctx.repo.list(ProviderCall, job_id=job.id)
                    if not c.provider.startswith("mock")])
        if used >= ctx.runtime()["max_provider_calls_per_job"]:
            raise AppError("CALL_LIMIT_REACHED")
    if info.name == "agnes" and info.billing == "trial":
        approval = ctx.repo.get_agnes_trial_approval()
        if approval is None:
            raise AppError("TRIAL_APPROVAL_REQUIRED")
        if approval.get("job_id") != job.id or approval.get("state") != "approved":
            raise AppError("TRIAL_GENERATION_LIMIT_REACHED")
        if count_call and not ctx.repo.consume_agnes_trial_approval(job.id):
            raise AppError("TRIAL_GENERATION_LIMIT_REACHED")


def record_failure(ctx: Context, provider: str, error: AppError) -> None:
    if error.code in ("QUOTA_EXHAUSTED", "INSUFFICIENT_CREDITS"):
        ctx.repo.add(ProviderUsage(
            provider=provider, observation="quota_exhausted",
            unavailable_until=utcnow() + timedelta(seconds=ctx.settings.quota_cooldown_seconds)))


def clear_cooldowns(ctx: Context) -> None:
    """Called when the user explicitly retries after fixing quota or credits."""
    for provider in {row.provider for row in ctx.repo.list(ProviderUsage)}:
        if cooldown_active(ctx, provider):
            ctx.repo.add(ProviderUsage(provider=provider, observation="cleared"))


def estimate_cost(provider: Provider, seconds: float) -> float | None:
    """Only when the operator configured a price; otherwise unknown (None)."""
    if provider.info.billing == "free" or provider.info.cost_per_second is None:
        return None
    return round(provider.info.cost_per_second * seconds, 4)
