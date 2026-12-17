"use client";

import { ArrowDown, ArrowUp, RefreshCw } from "lucide-react";
import { useEffect, useState } from "react";
import { Button, Card, Field, Input, Select, Textarea } from "@/components/ui";
import { useAction } from "@/hooks/use-action";
import { ApiError, assetUrl, patch, post } from "@/lib/api-client";
import type { Asset, Storyboard, StoryboardScene, VideoType } from "@/types";

function editableScenes(scenes: StoryboardScene[]): StoryboardScene[] {
  return scenes.map((scene) => scene.lip_sync_required && scene.spoken_dialogue_text === undefined
    ? { ...scene, spoken_dialogue_text: scene.voiceover_text, voiceover_text: "" }
    : scene);
}

export function StoryboardEditor({ projectId, videoType, storyboard, voiceId, references = [],
  lipSyncAvailable = false }:
  { projectId: string; videoType: VideoType; storyboard: Storyboard; voiceId?: string; references?: Asset[];
    lipSyncAvailable?: boolean }) {
  const [scenes, setScenes] = useState<StoryboardScene[]>(() => editableScenes(storyboard.content_json.scenes));
  const [dirty, setDirty] = useState(false);
  const [dialogueErrors, setDialogueErrors] = useState<Record<string, string>>({});
  useEffect(() => { setScenes(editableScenes(storyboard.content_json.scenes)); setDirty(false); },
    [storyboard.version]); // eslint-disable-line react-hooks/exhaustive-deps

  const base = `/projects/${projectId}/storyboard`;
  const sceneKey = (scene: StoryboardScene) => scene.scene_id ?? String(scene.scene_number);
  const recordDialogueError = (error: unknown) => {
    if (!(error instanceof ApiError) || error.code !== "VALIDATION_ERROR") return;
    const match = error.message.match(/Scene\s+(\d+):.*(?:spoken dialogue|voice-over.*not both)/i);
    if (!match) return;
    const scene = scenes.find((item) => item.scene_number === Number(match[1]));
    if (!scene) return;
    const message = /either spoken dialogue or voice-over/i.test(error.message)
      ? "Use either spoken dialogue or voice-over for a lip-sync scene, not both."
      : "Lip-sync requires non-empty spoken dialogue for this visible character.";
    setDialogueErrors((current) => ({ ...current, [sceneKey(scene)]: message }));
  };
  const persist = async () => {
    try {
      const saved = await patch<Storyboard>(base, { content: { ...storyboard.content_json, scenes } });
      setDialogueErrors({});
      return saved;
    } catch (error) {
      recordDialogueError(error);
      throw error;
    }
  };
  const save = useAction(persist, "Storyboard saved");
  const approve = useAction(async () => {
    try {
      const version = dirty ? (await persist()).version : storyboard.version;
      const result = await post(`${base}/approve`, { version });
      setDialogueErrors({});
      return result;
    } catch (error) {
      recordDialogueError(error);
      throw error;
    }
  }, "Approved. Generation has started.");
  const rewrite = useAction((n: number) => post(`${base}/scenes/${n}/rewrite`, { instruction: "A fresh visual take" }));
  const busy = save.isPending || approve.isPending || rewrite.isPending;

  const change = (index: number, values: Partial<StoryboardScene>) => {
    const scene = scenes[index];
    if (Object.hasOwn(values, "spoken_dialogue_text") && values.spoken_dialogue_text?.trim()) {
      setDialogueErrors((current) => {
        const next = { ...current };
        delete next[sceneKey(scene)];
        return next;
      });
    }
    if (values.lip_sync_required === false || values.speaker_visible === false) {
      setDialogueErrors((current) => {
        const next = { ...current };
        delete next[sceneKey(scene)];
        return next;
      });
    }
    setScenes((all) => all.map((s, i) => (i === index ? { ...s, ...values } : s)));
    setDirty(true);
  };
  const validateDialogue = (index: number) => {
    const scene = scenes[index];
    const key = sceneKey(scene);
    if (scene.lip_sync_required && !scene.spoken_dialogue_text?.trim()) {
      setDialogueErrors((current) => ({
        ...current, [key]: "Lip-sync requires non-empty spoken dialogue for this visible character.",
      }));
    } else {
      setDialogueErrors((current) => {
        const next = { ...current };
        delete next[key];
        return next;
      });
    }
  };
  const move = (index: number, by: number) => {
    const next = [...scenes];
    [next[index], next[index + by]] = [next[index + by], next[index]];
    setScenes(next.map((s, i) => ({ ...s, scene_number: i + 1 })));
    setDirty(true);
  };

  return (
    <div className="space-y-4">
      <div>
        <h2 className="text-lg font-semibold">{storyboard.content_json.title}</h2>
        <p className="text-sm text-slate-600">{storyboard.content_json.concept}</p>
        <p className="mt-1 text-sm text-slate-600">Narration voice: {voiceId || "provider default"}</p>
        {storyboard.content_json.character_sheet && (
          <p className="mt-2 text-sm"><strong>Character continuity:</strong> {storyboard.content_json.character_sheet}</p>
        )}
      </div>
      {references.length > 0 && (
        <ul className="flex flex-wrap gap-2" aria-label="Reference images">
          {references.map((a) => (
            // eslint-disable-next-line @next/next/no-img-element
            <li key={a.id}><img src={assetUrl(a.id, true)} alt={a.asset_type.replace("_", " ")} className="h-24 rounded-lg border" /></li>
          ))}
        </ul>
      )}
      {scenes.map((scene, i) => (
        <Card key={scene.scene_number} className="space-y-3">
          <div className="flex items-center justify-between">
            <h3 className="font-semibold">Scene {i + 1}</h3>
            <div className="flex gap-1">
              <Button variant="secondary" aria-label={`Move scene ${i + 1} up`} disabled={i === 0} onClick={() => move(i, -1)}><ArrowUp size={16} /></Button>
              <Button variant="secondary" aria-label={`Move scene ${i + 1} down`} disabled={i === scenes.length - 1} onClick={() => move(i, 1)}><ArrowDown size={16} /></Button>
              <Button variant="secondary" disabled={busy || dirty} title={dirty ? "Save your edits first" : undefined}
                onClick={() => rewrite.mutate(i + 1)}><RefreshCw size={16} /> New prompt</Button>
            </div>
          </div>
          <div className="grid gap-3 sm:grid-cols-2">
            <Field title="Type">
              <Select value={scene.scene_type} disabled={videoType !== "mixed"}
                onChange={(e) => {
                  const sceneType = e.target.value as StoryboardScene["scene_type"];
                  change(i, { scene_type: sceneType,
                    ...(sceneType === "presenter" ? { lip_sync_required: false, speaker_visible: true } : {}) });
                }}>
                <option value="cinematic">cinematic</option><option value="presenter">presenter</option>
              </Select>
            </Field>
            <Field title="Duration (seconds)">
              <Input type="number" min={2} max={30} value={scene.duration_seconds}
                onChange={(e) => change(i, { duration_seconds: Number(e.target.value) })} />
            </Field>
          </div>
          <Field title="Visual prompt"><Textarea value={scene.visual_prompt} onChange={(e) => change(i, { visual_prompt: e.target.value })} /></Field>
          <div className="grid gap-3 sm:grid-cols-2">
            <Field title="Character ID"><Input value={scene.character_id ?? ""}
              onChange={(e) => change(i, { character_id: e.target.value })} /></Field>
            <Field title="Camera framing"><Input value={scene.camera_framing ?? ""}
              onChange={(e) => change(i, { camera_framing: e.target.value })} /></Field>
            <Field title="Character action"><Textarea value={scene.character_action ?? ""}
              onChange={(e) => change(i, { character_action: e.target.value })} /></Field>
            <Field title="Facial expression"><Textarea value={scene.facial_expression ?? ""}
              onChange={(e) => change(i, { facial_expression: e.target.value })} /></Field>
          </div>
          <Field title="Voice-over narration"><Textarea value={scene.voiceover_text ?? ""}
            onChange={(e) => change(i, { voiceover_text: e.target.value })} /></Field>
          {scene.scene_type === "cinematic" && scene.speaker_visible && (
            <Field title="Visible character dialogue" error={dialogueErrors[sceneKey(scene)]}>
              <Textarea value={scene.spoken_dialogue_text ?? ""}
                onChange={(e) => change(i, { spoken_dialogue_text: e.target.value })}
                onBlur={() => validateDialogue(i)}
                aria-invalid={Boolean(dialogueErrors[sceneKey(scene)])}
                placeholder="Exact words spoken by the visible character" />
            </Field>
          )}
          <div className="flex flex-wrap gap-4 text-sm">
            <label className="flex items-center gap-2">
              <input type="checkbox" checked={scene.speaker_visible ?? false}
                onChange={(e) => change(i, { speaker_visible: e.target.checked,
                  ...(e.target.checked ? {} : { lip_sync_required: false }) })} />
              Visible speaking character
            </label>
            <label className="flex items-center gap-2">
              <input type="checkbox" checked={scene.lip_sync_required ?? false}
                disabled={scene.scene_type !== "cinematic" || !scene.speaker_visible
                  || (!lipSyncAvailable && !scene.lip_sync_required)}
                onChange={(e) => change(i, { lip_sync_required: e.target.checked })} />
              Require dedicated Lip Sync
            </label>
          </div>
          {!lipSyncAvailable && <p className="text-xs text-amber-700">
            Dedicated Lip Sync is unavailable until enabled with Magic Hour LTX-2.5, Magic Hour Lip Sync,
            ElevenLabs MP3 narration, and configured credentials. Existing selections can be unchecked.
          </p>}
          {scene.scene_type === "presenter" && <p className="text-xs text-slate-500">
            Presenter scenes use the selected voice through Talking Photo; no extra Lip Sync operation is planned.
          </p>}
          {scene.scene_type === "cinematic" && scene.speaker_visible && !scene.lip_sync_required &&
            <p className="text-xs text-amber-700">This visible character will not be lip-synced unless you select Require dedicated Lip Sync.</p>}
        </Card>
      ))}
      <div className="flex flex-wrap gap-2">
        <Button variant="secondary" disabled={!dirty || busy} onClick={() => save.mutate()}>Save changes</Button>
        <Button disabled={busy} onClick={() => approve.mutate()}>Approve storyboard</Button>
      </div>
    </div>
  );
}
