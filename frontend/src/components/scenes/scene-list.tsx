"use client";

import { useState } from "react";
import { Badge, Button, Card, Field, Notice, Textarea } from "@/components/ui";
import { useAction } from "@/hooks/use-action";
import { assetUrl, patch, post } from "@/lib/api-client";
import { isActive } from "@/lib/status";
import type { Asset, Job, Scene } from "@/types";

function SceneCard({ scene, job, assets }: { scene: Scene; job: Job; assets: Asset[] }) {
  const [editing, setEditing] = useState(false);
  const [prompt, setPrompt] = useState(scene.visual_prompt);
  const [narration, setNarration] = useState(scene.narration_text);
  const regenerate = useAction(() => post(`/scenes/${scene.id}/regenerate`), "Regenerating");
  const cancel = useAction(() => post(`/scenes/${scene.id}/cancel`));
  const save = useAction(async () => {
    await patch(`/scenes/${scene.id}`, { visual_prompt: prompt, voiceover_text: narration });
    setEditing(false);
  }, "Saved. Choose Regenerate to rebuild the video.");
  const clip = assets.filter((a) => a.scene_id === scene.id && a.asset_type === "scene_clip").at(-1);
  const lipSyncClip = assets.filter((a) => a.scene_id === scene.id && a.asset_type === "lip_sync_video").at(-1);
  const voice = assets.filter((a) => a.scene_id === scene.id && a.asset_type === "narration").at(-1);
  const approvalPending = job.status === "AWAITING_USER_APPROVAL";
  const unsafeToRegenerate = scene.error_code === "SUBMISSION_UNCERTAIN"
    || ["SUBMITTING", "SUBMITTED", "PROCESSING"].includes(scene.status);
  const stopped = !isActive(job.status) && job.status !== "CANCELLED"
    && !approvalPending && !unsafeToRegenerate;
  return (
    <Card className="space-y-2">
      <div className="flex items-center justify-between gap-2">
        <h3 className="font-semibold">Scene {scene.scene_number} · {scene.scene_type}</h3>
        <Badge status={scene.status} />
      </div>
      {clip && <video controls preload="metadata" className="max-h-56 w-full rounded-lg bg-black" src={assetUrl(clip.id, true)} />}
      {lipSyncClip && <div className="space-y-1">
        <p className="text-xs font-medium">Lip Sync output · review mouth timing and the final spoken word</p>
        <video controls preload="metadata" className="max-h-56 w-full rounded-lg bg-black"
          src={assetUrl(lipSyncClip.id, true)} />
      </div>}
      {clip && (
        <p className="text-xs text-slate-500">
          Video source: {clip.provider} · {clip.width && clip.height ? `${clip.width}x${clip.height}` : "dimensions unavailable"}
          {clip.duration !== null ? ` · ${clip.duration.toFixed(1)}s` : ""} · probe passed
        </p>
      )}
      {voice && <audio controls className="w-full" src={assetUrl(voice.id, true)} />}
      <p className="text-xs text-slate-500">
        {scene.speaker_visible ? "Visible speaker" : "Narration over scene"} ·
        {scene.lip_sync_required ? " Dedicated Lip Sync required" : " no dedicated Lip Sync operation"}
      </p>
      {editing ? (
        <>
          <Field title="Visual prompt"><Textarea value={prompt} onChange={(e) => setPrompt(e.target.value)} /></Field>
          <Field title="Narration"><Textarea value={narration} onChange={(e) => setNarration(e.target.value)} /></Field>
          <Button disabled={save.isPending} onClick={() => save.mutate()}>Save scene</Button>
        </>
      ) : (
        <><p className="text-sm">{scene.visual_prompt}</p><p className="text-sm italic text-slate-500">{scene.narration_text}</p></>
      )}
      {scene.error_message && <Notice kind="error">{scene.error_message}</Notice>}
      {approvalPending && <Notice>Approve the planned job generation or cancel before editing or regenerating scenes.</Notice>}
      {scene.error_code === "SUBMISSION_UNCERTAIN" &&
        <Notice kind="error">This provider submission may already be running. Check the provider task before retrying or regenerating.</Notice>}
      <div className="flex flex-wrap gap-2">
        {stopped && <Button variant="secondary" onClick={() => setEditing(!editing)}>{editing ? "Close" : "Edit"}</Button>}
        {stopped && <Button variant="secondary" disabled={regenerate.isPending} onClick={() => regenerate.mutate()}>Regenerate</Button>}
        {["SUBMITTING", "GENERATING", "SUBMITTED", "PROCESSING"].includes(scene.status) &&
          <Button variant="secondary" onClick={() => cancel.mutate()}>Stop tracking scene</Button>}
      </div>
    </Card>
  );
}

export function SceneList({ scenes, job, assets }: { scenes: Scene[]; job: Job; assets: Asset[] }) {
  return (
    <div className="grid gap-4 sm:grid-cols-2">
      {scenes.map((s) => <SceneCard key={s.id} scene={s} job={job} assets={assets} />)}
    </div>
  );
}
