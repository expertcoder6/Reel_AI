"use client";

import { useQuery } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { JobProgress } from "@/components/scenes/job-progress";
import { SceneList } from "@/components/scenes/scene-list";
import { StoryboardEditor } from "@/components/storyboard/storyboard-editor";
import { Button, ConfirmDialog, Loading, Notice } from "@/components/ui";
import { FinalVideo } from "@/components/video/final-video";
import { useAction } from "@/hooks/use-action";
import { api, post } from "@/lib/api-client";
import { isActive, isRetryable } from "@/lib/status";
import type { Asset, GenerationApproval, JobEvent, ProjectDetail, Scene, Storyboard } from "@/types";

function isGenerationApproval(value: unknown): value is GenerationApproval {
  if (!value || typeof value !== "object") return false;
  const approval = value as Record<string, unknown>;
  return typeof approval.key === "string" && approval.scope === "job"
    && Array.isArray(approval.provider_models) && Array.isArray(approval.operations)
    && typeof approval.total_duration_seconds === "number"
    && typeof approval.scene_count === "number"
    && (approval.resolution === null || typeof approval.resolution === "string")
    && (approval.estimated_credits === null || typeof approval.estimated_credits === "number")
    && typeof approval.estimated_credits_complete === "boolean"
    && Array.isArray(approval.unestimated_operations);
}

export function Workspace({ projectId }: { projectId: string }) {
  const router = useRouter();
  const [confirm, setConfirm] = useState<"cancel" | "delete" | "trial" | "generation" | "lip_sync" | null>(null);
  const detail = useQuery({
    queryKey: ["project", projectId],
    queryFn: () => api<ProjectDetail>(`/projects/${projectId}`),
    refetchInterval: (q) => (isActive(q.state.data?.job?.status) ? 2500 : false),
  });
  const settings = useQuery({
    queryKey: ["settings"],
    queryFn: () => api<{ magic_hour_lip_sync?: { available?: boolean } }>("/settings"),
  });
  const job = detail.data?.job;
  const pendingGeneration = job?.progress_metadata.pending_generation_approval;
  const generation = isGenerationApproval(pendingGeneration) ? pendingGeneration : null;
  const poll = isActive(job?.status) ? 2500 : (false as const);
  const events = useQuery({ queryKey: ["events", job?.id, job?.status], enabled: !!job, refetchInterval: poll,
    queryFn: () => api<JobEvent[]>(`/jobs/${job!.id}/events?limit=200`) });
  const scenes = useQuery({ queryKey: ["scenes", projectId, job?.status], refetchInterval: poll,
    queryFn: () => api<Scene[]>(`/projects/${projectId}/scenes`) });
  const assets = useQuery({ queryKey: ["assets", projectId, job?.status], refetchInterval: poll,
    queryFn: () => api<Asset[]>(`/projects/${projectId}/assets`) });
  const board = useQuery({ queryKey: ["storyboard", projectId], enabled: job?.status === "AWAITING_STORYBOARD_APPROVAL",
    queryFn: () => api<Storyboard>(`/projects/${projectId}/storyboard`) });

  const retry = useAction(() => post(`/jobs/${job!.id}/retry`), "Retrying");
  const approvePaid = useAction(() => post(`/jobs/${job!.id}/approve-paid`), "Paid generation approved");
  const approveGeneration = useAction(
    () => post(`/jobs/${job!.id}/approve-generation`, { key: generation!.key }),
    "Generation approval accepted");
  const approveTrial = useAction(() => post(`/jobs/${job!.id}/approve-trial`), "One-time trial approved");
  const approveLipSync = useAction(() => post(`/jobs/${job!.id}/approve-lip-sync`), "Lip Sync reviewed");
  const resumeDispatch = useAction(() => post(`/jobs/${job!.id}/resume`), "Job dispatch retried");
  const cancel = useAction(() => post(`/jobs/${job!.id}/cancel`), "Cancelled");
  const remove = useAction(async () => { await api(`/projects/${projectId}`, { method: "DELETE" }); router.push("/"); });

  if (detail.isLoading) return <Loading />;
  if (!detail.data) return <Notice kind="error">{detail.error?.message ?? "Project not found."}</Notice>;
  const { project, final_asset } = detail.data;
  const generationLength = generation
    ? `${generation.total_duration_seconds.toFixed(1)} seconds`
    : "";
  const generationCredits = !generation || generation.estimated_credits === null
    ? `Unknown${generation?.estimated_credits_known_subtotal != null
      ? ` (known subtotal: ${generation.estimated_credits_known_subtotal} credits)` : ""}`
    : `${generation.estimated_credits}${generation.estimated_credits_complete ? "" : "+ or more"} credits`;

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h1 className="text-2xl font-bold">{project.title}</h1>
        <div className="flex flex-wrap gap-2">
          {job?.status === "AWAITING_USER_APPROVAL" && job.error_code === "TRIAL_APPROVAL_REQUIRED" &&
            <Button onClick={() => setConfirm("trial")}>Approve one 4-second trial video</Button>}
          {job?.status === "AWAITING_USER_APPROVAL" && job.error_code === "GENERATION_APPROVAL_REQUIRED" &&
            generation &&
            <Button onClick={() => setConfirm("generation")}>Review job generation approval</Button>}
          {job?.status === "AWAITING_USER_APPROVAL" &&
            !["TRIAL_APPROVAL_REQUIRED", "GENERATION_APPROVAL_REQUIRED"].includes(job.error_code ?? "") &&
            <Button onClick={() => approvePaid.mutate()}>Approve paid generation</Button>}
          {job?.status === "AWAITING_LIP_SYNC_REVIEW" &&
            <Button disabled={approveLipSync.isPending} onClick={() => setConfirm("lip_sync")}>
              Review Lip Sync and continue
            </Button>}
          {isActive(job?.status) && job?.progress_metadata.queue_dispatch_pending === true &&
            <Button disabled={resumeDispatch.isPending} onClick={() => resumeDispatch.mutate()}>
              Retry job dispatch
            </Button>}
          {isRetryable(job?.status) && job?.status !== "AWAITING_USER_APPROVAL" &&
            <Button disabled={retry.isPending} onClick={() => retry.mutate()}>Retry failed steps</Button>}
          {job && !["COMPLETED", "CANCELLED"].includes(job.status) &&
            <Button variant="secondary" onClick={() => setConfirm("cancel")}>Cancel job</Button>}
          {!isActive(job?.status) && <Button variant="secondary" onClick={() => setConfirm("delete")}>Delete</Button>}
        </div>
      </div>
      {final_asset && <FinalVideo asset={final_asset} assets={assets.data ?? []} />}
      {job?.status === "AWAITING_USER_APPROVAL" &&
        job.error_code === "GENERATION_APPROVAL_REQUIRED" && generation && (
          <section className="space-y-2 rounded-xl border border-amber-300 bg-amber-50 p-4 text-sm">
            <h2 className="font-semibold">Approve generation for the complete job</h2>
            <p>Providers and models: {generation.provider_models
              .map((item) => `${item.provider} · ${item.model}`).join(", ")}</p>
            <p>Scenes: {generation.scene_count} · Total duration: {generationLength}</p>
            {generation.resolution && <p>Resolution: {generation.resolution}</p>}
            <p>Estimated total credits: {generationCredits}</p>
            {!generation.estimated_credits_complete && (
              <p>Credit estimates are unavailable for {generation.unestimated_operations.length} planned operation(s).</p>
            )}
            <ul className="list-inside list-disc">
              {generation.operations.map((operation) => (
                <li key={`${operation.provider}:${operation.operation}:${operation.scene_number}`}>
                  Scene {operation.scene_number}: {operation.provider} {operation.model} ·
                  {" "}{operation.operation.replaceAll("_", " ")}
                  {operation.estimated_credits !== null ? ` · ${operation.estimated_credits} credits` : " · estimate unknown"}
                </li>
              ))}
            </ul>
            <p>Approval covers these planned operations only. A changed estimate or additional operation pauses the job for fresh approval.</p>
          </section>
        )}
      {job && isActive(job.status) && job.progress_metadata.queue_dispatch_pending === true &&
        <Notice kind="error">
          The job is approved but the worker queue did not accept its task. Retry dispatch; provider work
          will resume from the saved job state.
        </Notice>}
      {job && <JobProgress job={job} events={events.data ?? []} />}
      {job?.status === "AWAITING_STORYBOARD_APPROVAL" && (board.data
        ? <StoryboardEditor projectId={projectId} videoType={project.video_type} storyboard={board.data}
            voiceId={project.voice_id}
            lipSyncAvailable={settings.data?.magic_hour_lip_sync?.available === true}
            references={(assets.data ?? []).filter((a) => a.asset_type.endsWith("_image"))} />
        : <Loading />)}
      {job && !!scenes.data?.length && <SceneList scenes={scenes.data} job={job} assets={assets.data ?? []} />}
      <ConfirmDialog open={confirm !== null} onClose={() => setConfirm(null)}
        title={confirm === "delete" ? "Delete this project?"
          : confirm === "trial" ? "Approve one Agnes trial generation?"
            : confirm === "lip_sync" ? "Approve reviewed Lip Sync scenes?"
            : confirm === "generation" ? "Approve generation for this job?" : "Cancel generation?"}
        body={confirm === "delete" ? "Its videos and files are removed permanently."
          : confirm === "trial" ? "This submits one 4-second Agnes video request. It may incur a charge, and this one-time approval cannot be reused or retried."
            : confirm === "lip_sync"
              ? "Review every Lip Sync preview against its exact dialogue. Check mouth timing, the complete final word, visible face suitability and the scene identity. The final MP4 will use the saved narration asset as its only dialogue track."
            : confirm === "generation"
              ? `${generation?.scene_count ?? 0} scenes · ${generationLength} · ${generationCredits}. This approves the planned operations for the complete job; new or higher-cost operations require fresh approval.`
              : "Tasks already sent to a provider may still run and be billed."}
        confirm={confirm === "delete" ? "Delete project"
          : confirm === "trial" ? "Approve one video"
            : confirm === "lip_sync" ? "Approve review"
            : confirm === "generation" ? "Approve job generation" : "Cancel job"}
        confirmDisabled={(confirm === "generation" && approveGeneration.isPending)
          || (confirm === "lip_sync" && approveLipSync.isPending)}
        onConfirm={() => {
          if (confirm === "trial") approveTrial.mutate();
          else if (confirm === "lip_sync") approveLipSync.mutate();
          else if (confirm === "generation") approveGeneration.mutate();
          else if (confirm === "delete") remove.mutate();
          else cancel.mutate();
        }} />
    </div>
  );
}
