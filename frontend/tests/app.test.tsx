import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { CreateForm } from "@/components/projects/create-form";
import { ProjectList } from "@/components/projects/project-list";
import { JobProgress } from "@/components/scenes/job-progress";
import { SceneList } from "@/components/scenes/scene-list";
import { StoryboardEditor } from "@/components/storyboard/storyboard-editor";
import { ToastProvider } from "@/components/ui/toast";
import { FinalVideo } from "@/components/video/final-video";
import { Workspace } from "@/components/projects/workspace";
import { projectDefaults, projectSchema } from "@/lib/validations";
import type { Asset, Job, ProviderRow } from "@/types";

beforeEach(() => vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true));
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });
const wrap = (node: ReactNode) => render(
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>{node}</QueryClientProvider>);
const mockVideoProvider: ProviderRow = {
  kind: "video", name: "mock_video", model: "mock", billing: "free", status: "available", missing: [],
  verification: "mock", capabilities: null,
};
const respond = (body: unknown, status = 200, providerBody: ProviderRow[] = [mockVideoProvider]) =>
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
    const isProviders = String(input).endsWith("/providers");
    return new Response(JSON.stringify(isProviders ? providerBody : body), { status: isProviders ? 200 : status });
  }));

const job: Job = { id: "j", project_id: "p", status: "FAILED", current_step: "Stopped", progress_metadata: {},
  error_code: "QUOTA", error_message: "Out of quota", error_retryable: true, created_at: "2026-01-01" };

describe("validation", () => {
  it("requires a prompt or script", () => {
    expect(projectSchema.safeParse({ ...projectDefaults, title: "x" }).success).toBe(false);
    expect(projectSchema.safeParse({ ...projectDefaults, title: "x", prompt: "y" }).success).toBe(true);
  });
});

describe("dashboard", () => {
  it("shows the empty state", async () => {
    respond({ items: [], total: 0 });
    wrap(<ProjectList />);
    expect(await screen.findByText(/No videos yet/)).toBeTruthy();
  });
  it("shows backend errors", async () => {
    respond({ error: { code: "X", message: "Database is down" } }, 500);
    wrap(<ProjectList />);
    expect(await screen.findByText("Database is down")).toBeTruthy();
  });
});

describe("project creation", () => {
  it("shows validation errors and does not submit", async () => {
    vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }) }));
    respond({ aspect_ratios: ["16:9"], resolutions: { cinematic: ["720p"], presenter: ["720p"], mixed: ["720p"] },
      max_duration: 60, max_upload_mb: 50, reference_images: false, languages: ["English"], styles: ["cinematic"] });
    wrap(<CreateForm />);
    fireEvent.click(await screen.findByRole("button", { name: "Generate storyboard" }));
    expect(await screen.findByText("Give your video a title")).toBeTruthy();
    expect(fetch).toHaveBeenCalledTimes(2);
  });

  it("fills a presenter preset and explains its motion limitation", async () => {
    respond({ aspect_ratios: ["16:9"], resolutions: { cinematic: ["720p"], presenter: ["720p"], mixed: ["720p"] },
      max_duration: 60, max_upload_mb: 50, reference_images: false, languages: ["English"], styles: ["cinematic"] });
    wrap(<CreateForm />);
    fireEvent.click(await screen.findByRole("button", { name: "Explainer with presenter" }));
    expect((screen.getByPlaceholderText(/A 20 second advert/) as HTMLTextAreaElement).value)
      .toContain("solar panels");
    expect(screen.getByText(/does not create full-body motion/)).toBeTruthy();
  });

  it("warns before generation when the active video provider is mock", async () => {
    respond({ aspect_ratios: ["16:9"], resolutions: { cinematic: ["720p"], presenter: ["720p"], mixed: ["720p"] },
      max_duration: 60, max_upload_mb: 50, reference_images: false, languages: ["English"], styles: ["cinematic"] });
    wrap(<CreateForm />);
    expect(await screen.findByText(/synthetic placeholder footage, not realistic human video/)).toBeTruthy();
  });
});

describe("workspace", () => {
  it("displays the real job error", () => {
    wrap(<JobProgress job={job} events={[]} />);
    expect(screen.getByRole("alert").textContent).toContain("Out of quota");
  });
  it("labels job approval and queued scene states without offering unsafe regeneration", () => {
    const approvalJob: Job = {
      ...job,
      status: "AWAITING_USER_APPROVAL",
      current_step: "Awaiting generation approval",
      error_code: "GENERATION_APPROVAL_REQUIRED",
      error_message: "Review this operation.",
      progress_metadata: {},
    };
    const scene = {
      id: "scene-1", scene_number: 1, scene_type: "cinematic", duration: 5,
      visual_prompt: "A moving scene", narration_text: "", status: "SUBMITTED",
      provider_name: "magic_hour", error_code: null, error_message: null,
    } as const;
    wrap(<>
      <JobProgress job={approvalJob} events={[]} />
      <SceneList scenes={[scene]} job={approvalJob} assets={[]} />
    </>);
    expect(screen.getByText("Awaiting Approval")).toBeTruthy();
    expect(screen.getByText("Queued")).toBeTruthy();
    expect(screen.getByText(/Approve the planned job generation/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Regenerate" })).toBeNull();
  });
  it("lets the user edit a storyboard", () => {
    wrap(<StoryboardEditor projectId="p" videoType="mixed" storyboard={{ version: 1, content_json: { title: "T", concept: "",
      character_sheet: "Barista in a green apron",
      scenes: [{ scene_number: 1, scene_type: "cinematic", duration_seconds: 5, visual_prompt: "a cup", voiceover_text: "" }] } }} />);
    expect(screen.getByText(/Barista in a green apron/)).toBeTruthy();
    const save = screen.getByRole("button", { name: "Save changes" }) as HTMLButtonElement;
    expect(save.disabled).toBe(true);
    fireEvent.change(screen.getByLabelText("Visual prompt"), { target: { value: "two cups" } });
    expect(save.disabled).toBe(false);
  });
  it("shows a lip-sync dialogue error inline and de-duplicates repeated save/approval toasts", async () => {
    const scene = { scene_id: "scene-five", scene_number: 5, scene_type: "cinematic" as const,
      duration_seconds: 5, visual_prompt: "A person speaking", voiceover_text: "",
      spoken_dialogue_text: "", speaker_visible: true, lip_sync_required: true };
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ error: {
      code: "VALIDATION_ERROR", message: "Scene 5: Value error, Scene 5: lip_sync_required needs spoken dialogue.",
    } }), { status: 422 })));
    wrap(<ToastProvider><StoryboardEditor projectId="p" videoType="cinematic" storyboard={{ version: 1,
      content_json: { title: "T", concept: "", video_type: "cinematic", language: "English",
        target_duration_seconds: 5, scenes: [scene] } }} /></ToastProvider>);

    fireEvent.change(screen.getByLabelText("Visual prompt"), { target: { value: "A person speaks" } });
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
      await screen.findByText("Lip-sync requires non-empty spoken dialogue for this visible character.");
    });
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Approve storyboard" }));
      await vi.waitFor(() => expect(fetch).toHaveBeenCalledTimes(2));
      await vi.waitFor(() => expect((screen.getByRole("button", { name: "Approve storyboard" }) as HTMLButtonElement).disabled).toBe(false));
    });
    await vi.waitFor(() => expect(document.querySelectorAll(".bg-red-600")).toHaveLength(1));
    expect(screen.getAllByRole("alert")).toHaveLength(2); // one inline message and one toast
  });
  it("validates empty dialogue on blur and clears the inline error after a successful save", async () => {
    let fail = true;
    vi.stubGlobal("fetch", vi.fn(async () => fail
      ? new Response(JSON.stringify({ error: { code: "VALIDATION_ERROR",
        message: "Scene 1: lip_sync_required needs spoken dialogue." } }), { status: 422 })
      : new Response(JSON.stringify({ version: 2 }), { status: 200 })));
    const scene = { scene_number: 1, scene_type: "cinematic" as const, duration_seconds: 5,
      visual_prompt: "A person speaking", voiceover_text: "", spoken_dialogue_text: "",
      speaker_visible: true, lip_sync_required: true };
    wrap(<ToastProvider><StoryboardEditor projectId="p" videoType="cinematic" storyboard={{ version: 1,
      content_json: { title: "T", concept: "", video_type: "cinematic", language: "English",
        target_duration_seconds: 5, scenes: [scene] } }} /></ToastProvider>);

    const dialogue = screen.getByLabelText("Visible character dialogue");
    fireEvent.blur(dialogue);
    expect(await screen.findByText("Lip-sync requires non-empty spoken dialogue for this visible character.")).toBeTruthy();
    fireEvent.change(dialogue, { target: { value: "Hello there." } });
    fireEvent.change(screen.getByLabelText("Visual prompt"), { target: { value: "Updated visual" } });
    fail = false;
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
      await screen.findByText("Storyboard saved");
    });
    expect(screen.queryByText("Lip-sync requires non-empty spoken dialogue for this visible character.")).toBeNull();
  });
  it("renders the video preview", () => {
    const asset = { id: "a1", width: 1280, height: 720, duration: 5, file_size: 1000, provider: "ffmpeg" } as Asset;
    wrap(<FinalVideo asset={asset} assets={[]} />);
    expect(screen.getByTestId("final-video").getAttribute("src")).toContain("/assets/a1/download");
  });
  it("shows one job-level provider estimate and approval", async () => {
    const approvalJob: Job = {
      ...({ ...job } as Job),
      status: "AWAITING_USER_APPROVAL",
      error_code: "GENERATION_APPROVAL_REQUIRED",
      error_message: "Review the usage before generation.",
      progress_metadata: {
        pending_generation_approval: {
          key: "approval-1", scope: "job",
          provider_models: [{ provider: "magic_hour", model: "ltx-2.5" }],
          total_duration_seconds: 5, scene_count: 1, resolution: "480p",
          estimated_credits: 120, estimated_credits_complete: true, unestimated_operations: [],
          operations: [{
            provider: "magic_hour", model: "ltx-2.5", operation: "video", scene_number: 1,
            duration_seconds: 5, resolution: "480p", input_characters: null, estimated_credits: 120,
          }],
          new_operations: [],
        },
      },
    };
    const detail = {
      project: {
        id: "p", title: "Test", prompt: "A scene", video_type: "cinematic", status: approvalJob.status,
        target_duration: 5, aspect_ratio: "16:9", resolution: "480p", language: "English",
        style: "cinematic", created_at: "2026-01-01",
      },
      job: approvalJob,
      final_asset: null,
    };
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/projects/p")) return new Response(JSON.stringify(detail), { status: 200 });
      if (url.includes("/events")) return new Response("[]", { status: 200 });
      if (url.endsWith("/scenes") || url.endsWith("/assets")) return new Response("[]", { status: 200 });
      if (url.endsWith("/approve-generation")) return new Response(JSON.stringify(approvalJob), { status: 202 });
      return new Response("{}", { status: 200 });
    });
    vi.stubGlobal("fetch", fetchMock);
    wrap(<Workspace projectId="p" />);

    expect(await screen.findByText("Estimated total credits: 120 credits")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Review job generation approval" }));
    await vi.waitFor(() => {
      expect(document.querySelector("dialog button:last-child")?.textContent).toBe("Approve job generation");
    });
    await act(async () => {
      fireEvent.click(document.querySelector("dialog button:last-child")!);
      await vi.waitFor(() => {
        expect(fetchMock).toHaveBeenCalledWith(
          expect.stringContaining("/jobs/j/approve-generation"),
          expect.objectContaining({ method: "POST", body: JSON.stringify({ key: "approval-1" }) }),
        );
      });
    });
  });

  it("offers a safe queue-dispatch retry for an approved active job", async () => {
    const activeJob: Job = { ...job, status: "SCENE_GENERATING", error_code: null, error_message: null,
      progress_metadata: { queue_dispatch_pending: true } };
    const detail = {
      project: {
        id: "p", title: "Test", prompt: "A scene", video_type: "cinematic", status: activeJob.status,
        target_duration: 5, aspect_ratio: "16:9", resolution: "480p", language: "English",
        style: "cinematic", created_at: "2026-01-01",
      },
      job: activeJob,
      final_asset: null,
    };
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/projects/p")) return new Response(JSON.stringify(detail), { status: 200 });
      if (url.includes("/events") || url.endsWith("/scenes") || url.endsWith("/assets")) {
        return new Response("[]", { status: 200 });
      }
      if (url.endsWith("/resume")) return new Response(JSON.stringify(activeJob), { status: 202 });
      return new Response("{}", { status: 200 });
    });
    vi.stubGlobal("fetch", fetchMock);
    wrap(<Workspace projectId="p" />);

    const retryDispatch = await screen.findByRole("button", { name: "Retry job dispatch" });
    await act(async () => {
      fireEvent.click(retryDispatch);
      await vi.waitFor(() => {
        expect(fetchMock.mock.calls.some(([input]) =>
          String(input).includes("/jobs/j/resume"))).toBe(true);
      });
    });
  });
});
