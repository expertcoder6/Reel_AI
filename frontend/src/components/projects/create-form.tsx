"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useQuery } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { useForm } from "react-hook-form";
import { Button, Card, Field, Input, Loading, Notice, Select, Textarea } from "@/components/ui";
import { useAction } from "@/hooks/use-action";
import { api, post } from "@/lib/api-client";
import { projectDefaults, projectSchema, type ProjectForm } from "@/lib/validations";
import type { Capabilities, ProviderRow } from "@/types";

const UPLOADS = [
  ["presenter_image", "Presenter portrait", "image/png,image/jpeg,image/webp"],
  ["reference_image", "Reference image", "image/png,image/jpeg,image/webp"],
  ["music", "Background music", "audio/mpeg,audio/wav,audio/mp4"],
] as const;

const PROMPT_PRESETS = [
  {
    label: "Coffee shop",
    title: "Coffee shop advert",
    video_type: "cinematic",
    target_duration: 20,
    prompt: "A cinematic 20-second coffee-shop advert: espresso pours in close-up, a barista hands a cup to a smiling customer, then the barista speaks to camera. Use natural gestures, warm window light and a lived-in neighborhood cafe.",
  },
  {
    label: "Product ad",
    title: "Product advert",
    video_type: "cinematic",
    target_duration: 15,
    prompt: "A cinematic 15-second product advert showing a reusable water bottle on a hiking trip: close-up details, a hiker takes a drink beside a scenic trail, then packs it away. Use natural daylight, realistic materials and smooth camera movement.",
  },
  {
    label: "Explainer with presenter",
    title: "Presenter explainer",
    video_type: "mixed",
    target_duration: 20,
    prompt: "A 20-second explainer about how home solar panels work: show panels on a real house in daylight, then cut to a friendly presenter explaining the benefit directly to camera.",
  },
] as const;

export function CreateForm() {
  const router = useRouter();
  const caps = useQuery({ queryKey: ["capabilities"], queryFn: () => api<Capabilities>("/providers/capabilities") });
  const providers = useQuery({ queryKey: ["providers"], queryFn: () => api<ProviderRow[]>("/providers") });
  const { register, handleSubmit, watch, setValue, formState: { errors } } =
    useForm<ProjectForm>({ resolver: zodResolver(projectSchema), defaultValues: projectDefaults });
  const [files, setFiles] = useState<Record<string, File | undefined>>({});
  const [rights, setRights] = useState(false);
  const created = useRef<string | null>(null);

  const type = watch("video_type");
  const resolution = watch("resolution");
  const resolutions = caps.data?.resolutions[type] ?? [];
  const videoProvider = providers.data?.find((provider) => provider.kind === "video");
  useEffect(() => {
    if (resolutions.length && !resolutions.includes(resolution))
      setValue("resolution", resolutions[resolutions.length - 1] as ProjectForm["resolution"]);
  }, [resolutions, resolution, setValue]);

  const hasFiles = Object.values(files).some(Boolean);
  const submit = useAction(async (values: ProjectForm) => {
    // Files are uploaded before the job starts so the worker can see them.
    if (!created.current) {
      const result = await post<{ project_id: string }>("/projects", { ...values, start: !hasFiles },
        { "Idempotency-Key": crypto.randomUUID() });
      created.current = result.project_id;
    }
    const id = created.current;
    if (hasFiles) {
      for (const [role, file] of Object.entries(files)) {
        if (!file) continue;
        const body = new FormData();
        body.set("role", role);
        body.set("rights_confirmed", String(rights));
        body.set("file", file);
        await api(`/projects/${id}/uploads`, { method: "POST", body });
        setFiles((all) => ({ ...all, [role]: undefined }));
      }
      await post(`/projects/${id}/generate-script`);
    }
    router.push(`/projects/${id}`);
  });

  if (caps.isLoading) return <Loading />;
  if (!caps.data) return <Notice kind="error">{caps.error?.message ?? "Capabilities unavailable."}</Notice>;
  const select = (name: keyof ProjectForm, title: string, options: string[]) => (
    <Field title={title} error={errors[name]?.message}>
      <Select {...register(name)}>{options.map((o) => <option key={o}>{o}</option>)}</Select>
    </Field>
  );

  return (
    <form noValidate onSubmit={handleSubmit((v) => submit.mutate(v))} className="space-y-4">
      <Card className="space-y-4">
        <Field title="Project title" error={errors.title?.message}><Input {...register("title")} /></Field>
        <Field title="Prompt" error={errors.prompt?.message}>
          <Textarea {...register("prompt")} placeholder="A 20 second advert for a neighbourhood coffee shop…" />
        </Field>
        <div className="flex flex-wrap gap-2" aria-label="Example prompts">
          {PROMPT_PRESETS.map((preset) => (
            <Button key={preset.label} type="button" variant="secondary" onClick={() => {
              setValue("title", preset.title);
              setValue("video_type", preset.video_type);
              setValue("target_duration", preset.target_duration);
              setValue("prompt", preset.prompt);
            }}>{preset.label}</Button>
          ))}
        </div>
        <Field title="Existing script (optional)"><Textarea {...register("script")} /></Field>
      </Card>
      <Card className="grid gap-4 sm:grid-cols-3">
        {select("video_type", "Video type", ["cinematic", "presenter", "mixed"])}
        <Field title={`Duration (seconds, max ${caps.data.max_duration})`} error={errors.target_duration?.message}>
          <Input type="number" min={4} max={caps.data.max_duration} {...register("target_duration")} />
        </Field>
        {select("aspect_ratio", "Aspect ratio", caps.data.aspect_ratios)}
        {select("resolution", "Resolution", resolutions)}
        {select("language", "Language", caps.data.languages)}
        {select("style", "Visual style", caps.data.styles)}
        {select("transition", "Transitions", ["fade", "cut"])}
        <Field title="Voice ID (blank = default)" error={errors.voice_id?.message}><Input {...register("voice_id")} /></Field>
        <Field title="Music volume (0 to 1)" error={errors.music_volume?.message}>
          <Input type="number" step="0.05" min={0} max={1} {...register("music_volume")} />
        </Field>
        <label className="flex items-center gap-2 text-sm"><input type="checkbox" {...register("subtitles")} /> Subtitles</label>
        <label className="flex items-center gap-2 text-sm sm:col-span-2">
          <input type="checkbox" {...register("auto_approve")} /> Skip storyboard review (generate automatically)
        </label>
      </Card>
      {providers.isLoading && <Notice>Checking the active video provider…</Notice>}
      {providers.error && (
        <Notice kind="error">Could not verify the active video provider. Check the Providers page before generating.</Notice>
      )}
      {videoProvider && (
        <Notice kind={videoProvider.name.startsWith("mock") ? "error" : "info"}>
          Active video provider: {videoProvider.name} · Model: {videoProvider.model || "not set"} ·
          Mode: {videoProvider.name.startsWith("mock") ? "mock" : "real"} · Status: {videoProvider.status}.
          {videoProvider.name.startsWith("mock")
            ? " This selection produces synthetic placeholder footage, not realistic human video."
            : videoProvider.missing.length > 0
              ? ` Missing configuration: ${videoProvider.missing.join(", ")}.`
              : ""}
        </Notice>
      )}
      {type !== "cinematic" && (
        <Notice>Presenter scenes animate a portrait for lip-sync. Talking-photo generation does not create full-body motion.</Notice>
      )}
      <Card className="space-y-3">
        <h2 className="font-semibold">Uploads (optional, max {caps.data.max_upload_mb} MB each)</h2>
        {UPLOADS.filter(([role]) => role !== "reference_image" || caps.data.reference_images)
          .filter(([role]) => role !== "presenter_image" || type !== "cinematic")
          .map(([role, title, accept]) => (
            <Field key={role} title={title}>
              <input type="file" accept={accept} onChange={(e) => setFiles((all) => ({ ...all, [role]: e.target.files?.[0] }))} />
            </Field>
          ))}
        <label className="flex items-start gap-2 text-sm">
          <input type="checkbox" checked={rights} onChange={(e) => setRights(e.target.checked)} />
          I have permission to use these files, including any real person's likeness or voice.
        </label>
      </Card>
      <Button type="submit" disabled={submit.isPending || (hasFiles && !rights)}>
        {submit.isPending ? "Creating…" : "Generate storyboard"}
      </Button>
    </form>
  );
}
