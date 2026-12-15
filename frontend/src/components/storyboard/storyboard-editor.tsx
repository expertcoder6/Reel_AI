"use client";

import { ArrowDown, ArrowUp, RefreshCw } from "lucide-react";
import { useEffect, useState } from "react";
import { Button, Card, Field, Input, Select, Textarea } from "@/components/ui";
import { useAction } from "@/hooks/use-action";
import { assetUrl, patch, post } from "@/lib/api-client";
import type { Asset, Storyboard, StoryboardScene, VideoType } from "@/types";

export function StoryboardEditor({ projectId, videoType, storyboard, references = [] }:
  { projectId: string; videoType: VideoType; storyboard: Storyboard; references?: Asset[] }) {
  const [scenes, setScenes] = useState<StoryboardScene[]>(storyboard.content_json.scenes);
  const [dirty, setDirty] = useState(false);
  useEffect(() => { setScenes(storyboard.content_json.scenes); setDirty(false); },
    [storyboard.version]); // eslint-disable-line react-hooks/exhaustive-deps

  const base = `/projects/${projectId}/storyboard`;
  const persist = () => patch<Storyboard>(base, { content: { ...storyboard.content_json, scenes } });
  const save = useAction(persist, "Storyboard saved");
  const approve = useAction(async () => {
    const version = dirty ? (await persist()).version : storyboard.version;
    await post(`${base}/approve`, { version });
  }, "Approved. Generation has started.");
  const rewrite = useAction((n: number) => post(`${base}/scenes/${n}/rewrite`, { instruction: "A fresh visual take" }));
  const busy = save.isPending || approve.isPending || rewrite.isPending;

  const change = (index: number, values: Partial<StoryboardScene>) => {
    setScenes((all) => all.map((s, i) => (i === index ? { ...s, ...values } : s)));
    setDirty(true);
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
                onChange={(e) => change(i, { scene_type: e.target.value as StoryboardScene["scene_type"] })}>
                <option value="cinematic">cinematic</option><option value="presenter">presenter</option>
              </Select>
            </Field>
            <Field title="Duration (seconds)">
              <Input type="number" min={2} max={30} value={scene.duration_seconds}
                onChange={(e) => change(i, { duration_seconds: Number(e.target.value) })} />
            </Field>
          </div>
          <Field title="Visual prompt"><Textarea value={scene.visual_prompt} onChange={(e) => change(i, { visual_prompt: e.target.value })} /></Field>
          <Field title="Narration"><Textarea value={scene.voiceover_text} onChange={(e) => change(i, { voiceover_text: e.target.value })} /></Field>
        </Card>
      ))}
      <div className="flex flex-wrap gap-2">
        <Button variant="secondary" disabled={!dirty || busy} onClick={() => save.mutate()}>Save changes</Button>
        <Button disabled={busy} onClick={() => approve.mutate()}>Approve storyboard</Button>
      </div>
    </div>
  );
}
