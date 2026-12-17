export const STAGES = [
  ["SCRIPT_GENERATING", "Script and storyboard"],
  ["AWAITING_STORYBOARD_APPROVAL", "Your approval"],
  ["REFERENCE_GENERATING", "References"],
  ["SCENE_GENERATING", "Cinematic scenes"],
  ["VOICE_GENERATING", "Narration"],
  ["LIP_SYNC_GENERATING", "Presenter and lip-sync"],
  ["AWAITING_LIP_SYNC_REVIEW", "Review lip-sync scenes"],
  ["ASSET_VALIDATING", "Asset checks"],
  ["COMPOSING", "Composition"],
  ["FINAL_VALIDATING", "Final checks"],
] as const;

const IDLE = ["DRAFT", "AWAITING_STORYBOARD_APPROVAL", "COMPLETED", "PAUSED_QUOTA",
  "AWAITING_USER_APPROVAL", "AWAITING_LIP_SYNC_REVIEW", "FAILED", "CANCELLED"];

export const isActive = (status?: string) => !!status && !IDLE.includes(status);
export const isRetryable = (status?: string) =>
  status === "FAILED" || status === "PAUSED_QUOTA" || status === "AWAITING_USER_APPROVAL";
const LABELS: Record<string, string> = {
  AWAITING_USER_APPROVAL: "Awaiting Approval",
  AWAITING_APPROVAL: "Awaiting Approval",
  PENDING: "Queued",
  QUEUED: "Queued",
  SUBMITTING: "Submitting",
  GENERATING: "Submitting",
  SUBMITTED: "Queued",
  PROCESSING: "Processing",
  COMPLETED: "Completed",
  FAILED: "Failed",
};
export const label = (status: string) => LABELS[status] ?? status.toLowerCase().replaceAll("_", " ");
export const tone = (status: string) =>
  status === "COMPLETED" || status === "available" ? "bg-emerald-100 text-emerald-800"
  : status === "FAILED" ? "bg-red-100 text-red-800"
  : status.startsWith("PAUSED") || status.startsWith("AWAITING") || status.includes("quota")
    ? "bg-amber-100 text-amber-900"
  : status === "SUBMITTING" || status === "GENERATING" || status === "SUBMITTED"
    || status === "PROCESSING" || status === "QUEUED"
    ? "bg-blue-100 text-blue-800"
  : "bg-slate-100 text-slate-700";
