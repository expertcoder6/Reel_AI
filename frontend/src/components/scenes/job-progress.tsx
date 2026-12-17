import { Check, Circle, Loader2 } from "lucide-react";
import { Badge, Card, Notice } from "@/components/ui";
import { STAGES, isActive } from "@/lib/status";
import type { Job, JobEvent } from "@/types";

/** Shows only what the backend reported; there are no estimated percentages. */
function isRecord(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

export function JobProgress({ job, events }: { job: Job; events: JobEvent[] }) {
  const reached = new Set(events.map((e) => e.to_status));
  const counts = job.progress_metadata;
  const detail: Record<string, string | undefined> = {
    SCENE_GENERATING: counts.cinematic_total ? `${counts.cinematic_done}/${counts.cinematic_total}` : undefined,
    VOICE_GENERATING: counts.voice_total ? `${counts.voice_done}/${counts.voice_total}` : undefined,
    LIP_SYNC_GENERATING: counts.lip_sync_total
      ? `Lip Sync ${counts.lip_sync_done ?? 0}/${counts.lip_sync_total}`
      : counts.presenter_total ? `Presenter ${counts.presenter_done ?? 0}/${counts.presenter_total}` : undefined,
  };
  return (
    <Card className="space-y-3">
      <div className="flex items-center justify-between gap-2">
        <h2 className="font-semibold">Generation</h2><Badge status={job.status} />
      </div>
      <p className="text-sm text-slate-600">{job.current_step}</p>
      {job.error_message && (
        <Notice kind="error"><strong>{job.error_code}</strong>: {job.error_message}
          <span className="ml-1">({job.error_retryable ? "retryable" : "not retryable"})</span>
        </Notice>
      )}
      <ol className="space-y-1 text-sm">
        {STAGES.map(([status, name]) => {
          const current = job.status === status;
          const done = !current && reached.has(status);
          const Icon = current && isActive(status) ? Loader2 : done ? Check : Circle;
          return (
            <li key={status} aria-current={current ? "step" : undefined}
              className={`flex items-center gap-2 ${current ? "font-semibold text-brand" : done ? "" : "text-slate-400"}`}>
              <Icon size={16} aria-hidden className={current && isActive(status) ? "animate-spin" : ""} />
              {name}{detail[status] && <span className="text-xs">({detail[status]})</span>}
            </li>
          );
        })}
      </ol>
      <details className="text-sm">
        <summary className="cursor-pointer">History ({events.length})</summary>
        <ul className="mt-2 max-h-64 space-y-1 overflow-auto text-xs text-slate-600">
          {events.map((e) => {
            const metadata = e.metadata_json ?? {};
            const singleAttempt = metadata.http_attempt;
            const attemptDiagnostics = Array.isArray(metadata.attempt_diagnostics)
              ? metadata.attempt_diagnostics.filter(isRecord)
              : isRecord(singleAttempt) ? [singleAttempt] : [];
            const retryAttempts = metadata.retry_attempts;
            const retryLimit = metadata.retry_limit;
            const retryStatus = metadata.retry_status;
            const retryLabel = typeof retryAttempts === "number" && typeof retryLimit === "number"
              ? retryStatus === "exhausted" ? `Retries exhausted ${retryAttempts}/${retryLimit}`
                : retryStatus === "not_retried_retry_after_too_long"
                  ? "Retry-After exceeds the automatic retry window"
                  : retryStatus === "not_retried" ? "No automatic retries"
                    : `Retries ${retryAttempts}/${retryLimit}`
              : null;
            return (
              <li key={e.id}>
                {new Date(e.created_at).toLocaleTimeString()} · {e.message}
                {retryLabel && ` · ${retryLabel}`}
                {attemptDiagnostics.length > 0 && (
                  <details className="ml-4 mt-1">
                    <summary className="cursor-pointer">Request diagnostics ({attemptDiagnostics.length})</summary>
                    <ul className="ml-4 list-disc">
                      {attemptDiagnostics.map((attempt, index) => {
                        const response = attempt.response_metadata;
                        const headers = isRecord(response) && isRecord(response.headers)
                          ? response.headers : null;
                        const attemptNumber = typeof attempt.attempt === "number"
                          ? attempt.attempt : index + 1;
                        const cause = typeof attempt.timeout_type === "string"
                          ? `${attempt.timeout_type} timeout`
                          : typeof attempt.http_status === "number"
                            ? `HTTP ${attempt.http_status}`
                            : typeof attempt.error_code === "string" ? attempt.error_code : "No response";
                        const duration = typeof attempt.duration_ms === "number"
                          ? `${attempt.duration_ms} ms` : "duration unavailable";
                        const correlationId = typeof attempt.correlation_id === "string"
                          ? attempt.correlation_id : null;
                        const providerRequestId = typeof headers?.["x-goog-request-id"] === "string"
                          ? headers["x-goog-request-id"]
                          : typeof headers?.["x-request-id"] === "string" ? headers["x-request-id"] : null;
                        return (
                          <li key={`${e.id}:${attemptNumber}:${index}`}>
                            Attempt {attemptNumber}: {cause}, {duration}
                            {correlationId && ` · correlation ${correlationId}`}
                            {providerRequestId && ` · provider request ${providerRequestId}`}
                          </li>
                        );
                      })}
                    </ul>
                  </details>
                )}
              </li>
            );
          })}
        </ul>
      </details>
    </Card>
  );
}
