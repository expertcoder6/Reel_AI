"use client";

import { useQuery } from "@tanstack/react-query";
import { Button, Card, Field, Input, Loading, Notice } from "@/components/ui";
import { useAction } from "@/hooks/use-action";
import { api, patch } from "@/lib/api-client";

const LIMITS = [
  ["max_scenes_per_project", "Maximum scenes per project"],
  ["max_video_duration_seconds", "Maximum video duration (seconds)"],
  ["max_scene_duration_seconds", "Maximum scene duration (seconds)"],
  ["max_provider_calls_per_job", "Maximum provider calls per job"],
] as const;

type Values = Record<string, number | boolean | string[] | {
  enabled?: boolean; supported?: boolean; configured?: boolean; available?: boolean;
}>;

export default function Settings() {
  const { data, error } = useQuery({ queryKey: ["settings"], queryFn: () => api<Values>("/settings") });
  const save = useAction((values: Record<string, unknown>) => patch("/settings", values), "Settings saved");
  if (error) return <Notice kind="error">{error.message}</Notice>;
  if (!data) return <Loading />;
  const disabled = data.disabled_providers as string[];
  const lipSync = data.magic_hour_lip_sync as {
    enabled?: boolean; supported?: boolean; configured?: boolean; available?: boolean;
  } | undefined;
  return (
    <>
      <h1 className="text-2xl font-bold">Settings</h1>
      <Card>
        <form className="grid gap-4 sm:grid-cols-2" onSubmit={(e) => {
          e.preventDefault();
          const form = new FormData(e.currentTarget);
          save.mutate({
            ...Object.fromEntries(LIMITS.map(([key]) => [key, Number(form.get(key))])),
            disabled_providers: String(form.get("disabled") ?? "").split(",").map((s) => s.trim()).filter(Boolean),
          });
        }}>
          {LIMITS.map(([key, title]) => (
            <Field key={key} title={title}><Input name={key} type="number" required defaultValue={Number(data[key])} /></Field>
          ))}
          <Field title="Disabled providers (comma separated)"><Input name="disabled" defaultValue={disabled.join(", ")} /></Field>
          <div className="sm:col-span-2"><Button type="submit" disabled={save.isPending}>Save</Button></div>
        </form>
      </Card>
      <Notice>
        Paid providers: <strong>{data.enable_paid_providers ? "enabled" : "disabled"}</strong>. Approval required:
        {" "}<strong>{data.require_paid_generation_approval ? "yes" : "no"}</strong>. Automatic paid fallback: never.
        These are set only in <code>.env</code>.
      </Notice>
      <Notice kind={lipSync?.available ? "info" : "error"}>
        Magic Hour Lip Sync: <strong>{lipSync?.available ? "available" : "unavailable"}</strong>.
        {" "}Feature flag: {lipSync?.enabled ? "enabled" : "disabled"}; provider combination:
        {" "}{lipSync?.supported ? "supported" : "unsupported"}; credentials:
        {" "}{lipSync?.configured ? "configured" : "missing"}. Configuration is read from backend and worker environment.
      </Notice>
    </>
  );
}
