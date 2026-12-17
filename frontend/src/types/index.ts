export type VideoType = "cinematic" | "presenter" | "mixed";

export interface Job {
  id: string; project_id: string; status: string; current_step: string;
  progress_metadata: Record<string, unknown>; error_code: string | null; error_message: string | null;
  error_retryable: boolean; created_at: string;
}
export interface GenerationApproval {
  key: string;
  scope: "job";
  provider_models: { provider: string; model: string }[];
  total_duration_seconds: number;
  scene_count: number;
  resolution: string | null;
  estimated_credits: number | null;
  estimated_credits_known_subtotal?: number | null;
  estimated_credits_complete: boolean;
  unestimated_operations: { provider: string; operation: string; scene_number: number }[];
  operations: {
    provider: string; model: string; operation: string; scene_number: number;
    duration_seconds: number | null; resolution: string | null;
    input_characters: number | null; estimated_credits: number | null;
  }[];
}
export interface Project {
  id: string; title: string; prompt: string; video_type: VideoType; status: string;
  target_duration: number; aspect_ratio: string; resolution: string; language: string; style: string;
  voice_id?: string;
  created_at: string;
}
export interface Asset {
  id: string; scene_id: string | null; asset_type: string; file_name: string; mime_type: string;
  file_size: number; duration: number | null; width: number | null; height: number | null;
  provider: string; created_at: string;
}
export interface ProjectDetail { project: Project; job: Job | null; final_asset: Asset | null }
export interface ProjectPage { items: ProjectDetail[]; total: number }
export interface StoryboardScene {
  scene_id?: string; scene_number: number; scene_type: "cinematic" | "presenter"; duration_seconds: number;
  visual_prompt: string; voiceover_text: string; spoken_dialogue_text?: string;
  camera_movement?: string; camera_framing?: string;
  character_id?: string; character_action?: string; facial_expression?: string;
  speaker_visible?: boolean; lip_sync_required?: boolean; [key: string]: unknown;
}
export interface Storyboard {
  version: number;
  content_json: {
    title: string; concept: string; character_sheet?: string; scenes: StoryboardScene[];
    [key: string]: unknown;
  };
}
export interface Scene {
  id: string; scene_number: number; scene_type: "cinematic" | "presenter"; duration: number;
  visual_prompt: string; narration_text: string; status: string; provider_name: string | null;
  camera_framing?: string; character_id?: string; character_action?: string; facial_expression?: string;
  speaker_visible?: boolean; lip_sync_required?: boolean;
  error_code: string | null; error_message: string | null;
}
export interface JobEvent {
  id: string; to_status: string; message: string; created_at: string;
  metadata_json: Record<string, unknown>;
}
export interface Capabilities {
  aspect_ratios: string[]; resolutions: Record<VideoType, string[]>; max_duration: number;
  max_upload_mb: number; reference_images: boolean; languages: string[]; styles: string[];
}
export interface ProviderRow {
  kind: string; name: string; model: string; billing: string; status: string; missing: string[];
  verification: string; capabilities: { operations: string[]; resolutions: string[]; notes: string } | null;
}
