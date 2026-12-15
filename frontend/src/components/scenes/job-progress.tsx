import { Check, Circle, Loader2 } from "lucide-react";
import { Badge, Card, Notice } from "@/components/ui";
import { STAGES, isActive } from "@/lib/status";
import type { Job, JobEvent } from "@/types";

/** Shows only what the backend reported; there are no estimated percentages. */
export function JobProgress({ job, events }: { job: Job; events: JobEvent[] }) {
  const reached = new Set(events.map((e) => e.to_status));
  const counts = job.progress_metadata;
  const detail: Record<string, string | undefined> = {
    SCENE_GENERATING: counts.cinematic_total ? `${counts.cinematic_done}/${counts.cinematic_total}` : undefined,
    VOICE_GENERATING: counts.voice_total ? `${counts.voice_done}/${counts.voice_total}` : undefined,
    LIP_SYNC_GENERATING: counts.presenter_total ? `${counts.presenter_done}/${counts.presenter_total}` : undefined,
  };
  return (
    <Card className="space-y-3">
      <div className="flex items-center justify-between gap-2">
        <h2 className="font-semibold">Generation</h2><Badge status={job.status} />
      </div>
      <p className="text-sm text-slate-600">{job.current_step}</p>
      {job.error_message && (
        <Notice kind="error"><strong>{job.error_code}</strong>: {job.error_message}</Notice>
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
            const retryAttempts = metadata.retry_attempts;
            const retryLimit = metadata.retry_limit;
            const retryStatus = metadata.retry_status;
            return (
              <li key={e.id}>
                {new Date(e.created_at).toLocaleTimeString()} · {e.message}
                {typeof retryAttempts === "number" && typeof retryLimit === "number" &&
                  ` · ${retryStatus === "exhausted" ? "Retries exhausted" : "Retries"} ${retryAttempts}/${retryLimit}`}
              </li>
            );
          })}
        </ul>
      </details>
    </Card>
  );
}
