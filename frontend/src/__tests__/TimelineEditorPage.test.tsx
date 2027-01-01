import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api, ApiCallError } from "../api/client";
import type { ClipResponse, TimelineResponse, VideoSummary } from "../api/types";
import { TimelineEditorPage } from "../routes/TimelineEditorPage";

const baseVideo: VideoSummary = {
  id: "v1",
  source_type: "local",
  source_uri: "demo.mp4",
  sha256: "x",
  local_path: "/data/v1/source.mp4",
  source_url: "/api/videos/v1/source",
  duration_seconds: 60,
  fps: 30,
  width: 1280,
  height: 720,
  created_at: "2026-01-01T00:00:00Z",
  thumbnails: [],
};

const baseTimeline: TimelineResponse = {
  job: {
    id: "j1",
    video_id: "v1",
    status: "complete",
    params: {},
    versions: {},
    progress: null,
    error_message: null,
    created_at: "2026-01-01T00:00:00Z",
    started_at: "2026-01-01T00:00:00Z",
    completed_at: "2026-01-01T00:00:01Z",
  },
  streamer_profile: null,
  lifecycle_segments: [],
  activity_events: [],
};

const draft: ClipResponse = {
  id: "cut",
  video_id: baseVideo.id,
  start_seconds: 0,
  end_seconds: 5,
  labels: [],
  title: "Bridge",
  suggestion_score: null,
  suggestion_reason: null,
  accepted: true,
  status: "draft",
  output_path: null,
  output_url: null,
  error_message: null,
  created_at: baseVideo.created_at,
};
const exported: ClipResponse = { ...draft, status: "exported", output_url: "/clips/bridge.mp4" };

async function renderEditor(error?: Error, timeline = baseTimeline) {
  vi.spyOn(api, "getVideo").mockResolvedValue(baseVideo);
  const read = vi.spyOn(api, "getVideoTimeline").mockResolvedValue(timeline);
  if (error) read.mockRejectedValueOnce(error);
  render(
    <MemoryRouter initialEntries={["/videos/v1"]}>
      <Routes>
        <Route path="/videos/:videoId" element={<TimelineEditorPage />} />
      </Routes>
    </MemoryRouter>,
  );
  await screen.findByRole("heading", { name: "demo.mp4" });
}

afterEach(() => vi.restoreAllMocks());

describe("TimelineEditorPage exports", () => {
  it("keeps the confirmed download if the next read fails and retries only the read", async () => {
    const list = vi.spyOn(api, "listVideoClips")
      .mockResolvedValueOnce([])
      .mockRejectedValueOnce(new Error("offline"))
      .mockResolvedValue([exported]);
    const create = vi.spyOn(api, "createClipDraft").mockResolvedValue(draft);
    const write = vi.spyOn(api, "exportClip").mockResolvedValue(exported);
    await renderEditor();
    fireEvent.click(screen.getByRole("button", { name: "Export clip" }));
    const refresh = await screen.findByRole("button", { name: "Refresh list" });
    expect(screen.getByRole("link", { name: "Download clip" })).toHaveAttribute("href", "/clips/bridge.mp4");
    expect(screen.getByRole("link", { name: "Download Bridge" })).toBeInTheDocument();
    expect(screen.queryByText(/export failed/i)).toBeNull();
    fireEvent.click(refresh);
    await waitFor(() => expect(refresh).not.toBeInTheDocument());
    expect(screen.getByRole("link", { name: "Download clip" })).toBeInTheDocument();
    expect(list).toHaveBeenCalledTimes(3);
    expect(create).toHaveBeenCalledTimes(1);
    expect(write).toHaveBeenCalledTimes(1);
  });

  it("merges the draft batch into the saved list and keeps earlier downloads", async () => {
    vi.spyOn(api, "listVideoClips").mockResolvedValue([
      { ...exported, id: "open", title: "Opening", output_url: "/clips/open.mp4" },
      draft,
    ]);
    const batch = vi.spyOn(api, "batchExportClips").mockResolvedValue({ clips: [exported], manifest_path: null });
    await renderEditor();
    const button = screen.getByRole("button", { name: "Export draft clips" });
    fireEvent.click(button);
    await screen.findByText(/Batch export processed 1 clip/);
    const list = within(screen.getByRole("list", { name: "Clip list" }));
    expect(list.getByRole("link", { name: "Download Opening" })).toHaveAttribute("href", "/clips/open.mp4");
    expect(list.getByRole("link", { name: "Download Bridge" })).toHaveAttribute("href", "/clips/bridge.mp4");
    expect(batch).toHaveBeenCalledWith(["cut"], {
      pre_roll_seconds: 2, post_roll_seconds: 3, mode: "stream_copy_when_possible",
    });
    fireEvent.click(button);
    expect(screen.getByText(/No draft clips/)).toBeInTheDocument();
    expect(batch).toHaveBeenCalledTimes(1);
  });

  it("allows retrying an initial list failure even when no clips were available", async () => {
    vi.spyOn(api, "listVideoClips").mockRejectedValueOnce(new Error("offline")).mockResolvedValue([exported]);
    await renderEditor();
    fireEvent.click(screen.getByRole("button", { name: "Refresh list" }));
    await screen.findByRole("link", { name: "Download Bridge" });
    expect(screen.queryByText(/may be out of date/)).toBeNull();
  });

  it("renames and accepts a clip, cancelling deletion first and deleting only after confirmation", async () => {
    vi.spyOn(api, "listVideoClips").mockResolvedValue([exported]);
    const update = vi.spyOn(api, "updateClip")
      .mockResolvedValueOnce({ ...exported, accepted: false, title: "Last light" })
      .mockResolvedValueOnce({ ...exported, accepted: true, title: "Last light" });
    const remove = vi.spyOn(api, "deleteClip").mockResolvedValue(undefined);
    const confirm = vi.spyOn(window, "confirm").mockReturnValueOnce(false).mockReturnValueOnce(true);
    await renderEditor();
    fireEvent.click(screen.getByRole("button", { name: "Manage Bridge" }));
    fireEvent.change(screen.getByLabelText("Clip title"), { target: { value: " Last light " } });
    fireEvent.click(screen.getByRole("button", { name: "Rename" }));
    fireEvent.click(await screen.findByRole("button", { name: "Manage Last light" }));
    expect(update).toHaveBeenCalledWith("cut", { title: "Last light" });
    fireEvent.click(screen.getByRole("button", { name: "Accept clip" }));
    await screen.findByRole("button", { name: "Undo acceptance" });
    expect(update).toHaveBeenCalledWith("cut", { accepted: true });
    const button = screen.getByRole("button", { name: "Delete clip" });
    fireEvent.click(button);
    expect(confirm).toHaveBeenCalledWith(expect.stringContaining("Last light"));
    expect(remove).not.toHaveBeenCalled();
    fireEvent.click(button);
    await waitFor(() => expect(screen.queryByRole("list", { name: "Clip list" })).toBeNull());
    expect(remove).toHaveBeenCalledExactlyOnceWith("cut");
  });

  it("shows a failed draft immediately and lets the user retry the same ID", async () => {
    const failed: ClipResponse = { ...draft, status: "failed", error_message: "Encoder timed out" };
    vi.spyOn(api, "listVideoClips").mockResolvedValueOnce([]).mockResolvedValueOnce([failed]).mockResolvedValue([exported]);
    const create = vi.spyOn(api, "createClipDraft").mockResolvedValue(draft);
    const write = vi.spyOn(api, "exportClip").mockRejectedValueOnce(new Error("timeout")).mockResolvedValue(exported);
    await renderEditor();
    fireEvent.click(screen.getByRole("button", { name: "Export clip" }));
    await screen.findByText("Encoder timed out");
    fireEvent.click(screen.getByRole("button", { name: "Manage Bridge" }));
    fireEvent.click(screen.getByLabelText("Precise trim"));
    fireEvent.click(screen.getByRole("button", { name: "Retry export" }));
    await screen.findByRole("link", { name: "Download clip" });
    expect(screen.queryByText("Encoder timed out")).toBeNull();
    expect(create).toHaveBeenCalledTimes(1);
    expect(write).toHaveBeenLastCalledWith("cut", { pre_roll_seconds: 0, post_roll_seconds: 0, mode: "re_encode" });
    expect(write).toHaveBeenCalledTimes(2);
  });

  it("checks padding before a batch and shares the precise trim mode", async () => {
    vi.spyOn(api, "listVideoClips").mockResolvedValue([draft]);
    const batch = vi.spyOn(api, "batchExportClips").mockResolvedValue({ clips: [exported], manifest_path: null });
    await renderEditor();
    fireEvent.change(screen.getByLabelText(/Pre-roll/), { target: { value: "" } });
    const button = screen.getByRole("button", { name: "Export draft clips" });
    fireEvent.click(button);
    expect(batch).not.toHaveBeenCalled();
    expect(screen.getByLabelText(/Pre-roll/)).toHaveFocus();
    fireEvent.click(screen.getByLabelText("Precise trim"));
    expect(screen.queryByText(/Enter a pre-roll/)).toBeNull();
    fireEvent.click(button);
    await screen.findByText(/Batch export processed/);
    expect(batch).toHaveBeenCalledWith(["cut"], { pre_roll_seconds: 0, post_roll_seconds: 0, mode: "re_encode" });
  });

  it("leaves thumbnails untouched on cancel and disables cleanup until the request settles", async () => {
    vi.spyOn(api, "listVideoClips").mockResolvedValue([]);
    vi.spyOn(window, "confirm").mockReturnValueOnce(false).mockReturnValueOnce(true);
    const cleanup = vi.spyOn(api, "cleanupVideo").mockRejectedValue(new Error("offline"));
    await renderEditor();
    const remove = screen.getByRole("button", { name: "Delete thumbnails" });
    fireEvent.click(remove);
    expect(cleanup).not.toHaveBeenCalled();
    fireEvent.click(remove);
    expect(remove).toBeDisabled();
    await screen.findByText("cleanup failed");
    expect(remove).toBeEnabled();
    expect(cleanup).toHaveBeenCalledExactlyOnceWith("v1", { thumbnails: true, clips: false });
  });

  it("retries a failed read without starting a new analysis", async () => {
    vi.spyOn(api, "listVideoClips").mockResolvedValue([]);
    const force = vi.spyOn(api, "analyzeVideo").mockResolvedValue(baseTimeline);
    await renderEditor(new Error("offline"));
    expect(screen.getByRole("alert")).toHaveTextContent("Could not load timeline");
    expect(screen.queryByText(/Analyzing timeline/)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Refresh timeline" }));
    await screen.findByText(/Job complete/);
    expect(screen.queryByRole("alert")).toBeNull();
    expect(force).not.toHaveBeenCalled();
  });

  it("distinguishes no saved analysis from a failed timeline request", async () => {
    vi.spyOn(api, "listVideoClips").mockResolvedValue([]);
    await renderEditor(new ApiCallError({ status: 404, code: "not_found", message: "No job" }));
    expect(screen.getByText(/No analysis yet/)).toBeInTheDocument();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it.each(["queued", "running", "failed", "blocked", "cancelled"] as const)("identifies a %s analysis", async (status) => {
    vi.spyOn(api, "listVideoClips").mockResolvedValue([]);
    await renderEditor(undefined, { ...baseTimeline, job: { ...baseTimeline.job, status } });
    const pending = status === "running" || status === "queued";
    expect(screen.getByRole(pending ? "status" : "alert")).toHaveTextContent(`Analysis ${status}`);
  });
});
