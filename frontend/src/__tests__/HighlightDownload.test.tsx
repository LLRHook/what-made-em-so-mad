import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import fixture from "../../../fixtures/highlight.json";
import type { DiagnosticsResponse } from "../api/types";
import { TimelineShell } from "../components/TimelineShell";
import { highlightFiles } from "../highlights";

const data = fixture as Pick<DiagnosticsResponse, "video" | "timeline" | "transcripts">;
const [event, quiet] = data.timeline.activity_events;
const selection = { video_id: data.video.id, event, transcripts: data.transcripts };
const renderTimeline = () => render(
  <TimelineShell video={data.video} timeline={data.timeline} currentTime={0} onReanalyze={vi.fn()} />,
);
const download = () => screen.getByRole("button", { name: /Download subtitles/ });

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("highlight download contract", () => {
  it("matches the CLI fixture including exact edges, duplicate lines, escaping and Unicode", () => {
    expect(highlightFiles(selection, data.video.id, event)).toEqual({ ...fixture.expected, count: 4 });
  });

  it("bounds positive slivers to a millisecond and carries the clock past one hour", () => {
    const long = { ...event, end_seconds: 3610.1259 };
    const sample = {
      ...selection, event: long,
      transcripts: [
        { ...data.transcripts[0], start_seconds: 10, end_seconds: 10.1231 },
        { ...data.transcripts[0], start_seconds: 70.1225, end_seconds: 3610.1225 },
        { ...data.transcripts[0], start_seconds: 3610.1258, end_seconds: 4000 },
      ],
    };
    const { vtt } = highlightFiles(sample, data.video.id, long);
    expect(vtt).toContain("00:00:00.000 --> 00:00:00.001");
    expect(vtt).toContain("00:01:00.000 --> 01:00:00.000");
    expect(vtt).toContain("01:00:00.001 --> 01:00:00.002");
  });

  it("rejects stale ranges, jobs and foreign cues", () => {
    expect(() => highlightFiles(selection, data.video.id, { ...event, end_seconds: 12 })).toThrow(/changed/);
    expect(() => highlightFiles(selection, data.video.id, { ...event, job_id: "old" })).toThrow(/changed/);
    expect(() => highlightFiles({ ...selection, video_id: "other" }, data.video.id, event)).toThrow(/changed/);
    expect(() => highlightFiles({ ...selection, event: quiet }, data.video.id, event)).toThrow(/changed/);
    const transcripts = [{ ...data.transcripts[0], video_id: "foreign" }];
    expect(() => highlightFiles({ ...selection, transcripts }, data.video.id, event)).toThrow(/invalid/);
  });

  it("distinguishes a decimal just below a half-millisecond from an exact tie", () => {
    const transcripts = [10.123499999999998, 10.1235].map((start_seconds) => ({
      ...data.transcripts[1], start_seconds,
    }));
    const { vtt } = highlightFiles({ ...selection, transcripts }, data.video.id, event);
    expect(vtt).toContain("00:00:00.000 --> 00:00:01.500");
    expect(vtt).toContain("00:00:00.001 --> 00:00:01.500");
  });

  it("requests just the selected range and offers a real download for each format", async () => {
    const fetch = vi.fn(async () => Response.json(selection));
    vi.stubGlobal("fetch", fetch);
    const createObjectURL = vi.fn(() => "blob:fictional");
    const revokeObjectURL = vi.fn();
    vi.stubGlobal("URL", { createObjectURL, revokeObjectURL });
    const downloads: string[] = [];
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (this: HTMLAnchorElement) {
      downloads.push(this.download);
    });
    renderTimeline();
    expect(fetch).not.toHaveBeenCalled();
    fireEvent.click(download());
    expect(download()).toBeDisabled();
    await screen.findByText(/4 cues .*highlight-first.vtt/);
    expect(fetch).toHaveBeenCalledWith("/api/videos/orchard/transcript/selection", expect.objectContaining({
      method: "POST",
      body: JSON.stringify({ id: "first", job_id: "job-light", start_seconds: 10.123, end_seconds: 14.123 }),
      signal: expect.any(AbortSignal),
    }));
    fireEvent.click(screen.getByRole("button", { name: /Download transcript/ }));
    await screen.findByText(/4 cues .*highlight-first.txt/);
    expect(downloads).toEqual(["highlight-first.vtt", "highlight-first.txt"]);
    expect(createObjectURL).toHaveBeenCalledTimes(2);
    await waitFor(() => expect(revokeObjectURL).toHaveBeenCalledTimes(2), { timeout: 2500 });
  });

  it("keeps errors retryable and reports a silent selection without an empty download", async () => {
    const fetch = vi.fn().mockRejectedValueOnce(new Error("Unavailable")).mockResolvedValue(Response.json({ ...selection, event: quiet, transcripts: [] }));
    vi.stubGlobal("fetch", fetch);
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click");
    renderTimeline();
    fireEvent.click(download());
    await screen.findByText("Unavailable");
    fireEvent.click(screen.getByRole("button", { name: /0:16-0:19 - focused/ }));
    fireEvent.click(download());
    await screen.findByText(/No saved transcript lines/);
    expect(highlightFiles({ ...selection, event: quiet }, data.video.id, quiet).count).toBe(0);
    expect(click).not.toHaveBeenCalled();
  });

  it("will not save a stale selection even if a response arrives with transcript data", async () => {
    const fetch = vi.fn(async () => Response.json({ ...selection, event: quiet }));
    vi.stubGlobal("fetch", fetch);
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click");
    renderTimeline();
    fireEvent.click(download());
    await screen.findByText(/Refresh it before downloading/);
    expect(download()).toBeEnabled();
    expect(click).not.toHaveBeenCalled();
  });

  it("cancels an in-flight export when the selected event changes", async () => {
    let resolve!: (value: Response) => void;
    const pending = new Promise<Response>((done) => { resolve = done; });
    const fetch = vi.fn((_url: string, _options: RequestInit) => pending);
    vi.stubGlobal("fetch", fetch);
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click");
    renderTimeline();
    fireEvent.click(download());
    fireEvent.click(screen.getByRole("button", { name: /0:16-0:19 - focused/ }));
    expect(fetch.mock.calls[0][1].signal?.aborted).toBe(true);
    await act(async () => resolve(Response.json(selection)));
    expect(click).not.toHaveBeenCalled();
    expect(download()).toBeEnabled();
  });
});
