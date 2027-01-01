import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { TimelineResponse, VideoSummary } from "../api/types";
import { TimelineShell } from "../components/TimelineShell";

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
  streamer_profile: {
    id: "sp1",
    video_id: "v1",
    confirmed_by: "auto",
    confirmed_time_seconds: 0,
    prompt: { label: "primary_streamer_candidate" },
    roi_bbox: null,
    face_crop_path: null,
    embedding_path: null,
    created_at: "2026-01-01T00:00:00Z",
  },
  lifecycle_segments: [
    {
      id: "t1",
      job_id: "j1",
      start_seconds: 0,
      end_seconds: 60,
      state: "present",
      confidence: 0.35,
      bbox: null,
      artifact_ref: null,
      evidence: { identity: { method: "auto_full_frame_fallback" } },
    },
  ],
  activity_events: [
    {
      id: "a1",
      job_id: "j1",
      start_seconds: 10,
      end_seconds: 20,
      label: "talking",
      confidence: 0.56,
      source: "fusion",
      evidence: { context: { summary: "Likely speech context." } },
    },
  ],
};

describe("TimelineShell", () => {
  it("renders metadata, automated segments, and a play cursor", () => {
    render(<TimelineShell video={baseVideo} timeline={baseTimeline} currentTime={15} onReanalyze={vi.fn()} />);
    expect(screen.getByRole("heading", { name: /timeline/i })).toBeInTheDocument();
    expect(screen.getByText("1280 x 720 - 30.00 fps - 1:00 total")).toBeInTheDocument();
    expect(screen.getByText(/0:15/)).toBeInTheDocument();
    expect(screen.getByText("present")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "0:10-0:20 - talking (56%)" })).toBeInTheDocument();
    expect(screen.getByLabelText("Activity segment list")).toBeInTheDocument();
  });

  it("clamps the fill width to 100% when currentTime exceeds duration", () => {
    render(<TimelineShell video={baseVideo} timeline={baseTimeline} currentTime={9999} onReanalyze={vi.fn()} />);
    const fill = screen.getByTestId("track-fill") as HTMLElement;
    expect(fill.style.width).toBe("100%");
  });
});

describe("Playback updates", () => {
  it("updates only the cursor, then removes its listeners", () => {
    const player = document.createElement("video");
    const remove = vi.spyOn(player, "removeEventListener");
    const read = vi.fn(() => "talking");
    const event = { ...baseTimeline.activity_events[0], get label() { return read(); } };
    const view = render(
      <TimelineShell video={baseVideo} timeline={{ ...baseTimeline, activity_events: [event] }}
        playerRef={{ current: player }} onReanalyze={vi.fn()} />,
    );
    expect(read).toHaveBeenCalled();
    read.mockClear();
    for (let i = 1; i <= 45; i++) {
      player.currentTime = i;
      fireEvent.timeUpdate(player);
    }
    expect(screen.getByTestId("track-fill")).toHaveStyle({ width: "75%" });
    expect(screen.getByText("0:45")).toBeInTheDocument();
    player.currentTime = 30;
    fireEvent.seeked(player);
    expect(screen.getByTestId("track-fill")).toHaveStyle({ width: "50%" });
    expect(read).not.toHaveBeenCalled();
    view.unmount();
    expect(remove).toHaveBeenCalledWith("timeupdate", expect.any(Function));
    expect(remove).toHaveBeenCalledWith("seeked", expect.any(Function));
  });

  it("hands off the selected range without starting playback", () => {
    const choose = vi.fn();
    const seek = vi.fn();
    render(<TimelineShell video={baseVideo} timeline={baseTimeline} onReanalyze={vi.fn()}
      onSeek={seek} onUseRange={choose} />);
    fireEvent.click(screen.getByRole("button", { name: "Use as clip" }));
    expect(choose).toHaveBeenCalledWith(10, 20);
    expect(seek).not.toHaveBeenCalled();
    fireEvent.click(screen.getByLabelText("talking"));
    expect(screen.getByText("No highlights match these filters.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Use as clip" })).toBeNull();
  });
});
