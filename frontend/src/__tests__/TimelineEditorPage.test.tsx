import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api } from "../api/client";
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

async function renderEditor() {
  vi.spyOn(api, "getVideo").mockResolvedValue(baseVideo);
  vi.spyOn(api, "getVideoTimeline").mockResolvedValue(baseTimeline);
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
    expect(batch).toHaveBeenCalledWith(["cut"], expect.anything());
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
});
