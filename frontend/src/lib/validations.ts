import { z } from "zod";

export const projectSchema = z
  .object({
    title: z.string().trim().min(1, "Give your video a title").max(200),
    prompt: z.string().trim().max(4000),
    script: z.string().trim().max(10000),
    video_type: z.enum(["cinematic", "presenter", "mixed"]),
    target_duration: z.coerce.number().int().min(4, "At least 4 seconds").max(600),
    aspect_ratio: z.enum(["16:9", "9:16", "1:1"]),
    resolution: z.enum(["480p", "720p", "1080p"]),
    language: z.string().min(2),
    voice_id: z.string().max(100).regex(/^[A-Za-z0-9_-]*$/, "Letters, numbers, - and _ only"),
    style: z.string().max(200),
    transition: z.enum(["cut", "fade"]),
    subtitles: z.boolean(),
    music_volume: z.coerce.number().min(0).max(1),
    auto_approve: z.boolean(),
  })
  .refine((v) => v.prompt || v.script, { message: "Enter a prompt or a script", path: ["prompt"] });

export type ProjectForm = z.infer<typeof projectSchema>;

export const projectDefaults: ProjectForm = {
  title: "", prompt: "", script: "", video_type: "cinematic", target_duration: 20, aspect_ratio: "16:9",
  resolution: "720p", language: "English", voice_id: "", style: "cinematic", transition: "fade",
  subtitles: true, music_volume: 0.15, auto_approve: false,
};
