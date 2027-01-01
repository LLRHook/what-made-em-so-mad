import { useEffect, useRef, useState } from "react";
import { api } from "../api/client";
import type { ActivityEvent } from "../api/types";
import { highlightFiles } from "../highlights";

type Props = { videoId: string; event: ActivityEvent };

export function HighlightDownload({ videoId, event }: Props) {
  const request = useRef<AbortController | null>(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");

  useEffect(() => () => request.current?.abort(), []);

  async function download(format: "vtt" | "txt") {
    const controller = new AbortController();
    request.current = controller;
    setBusy(true);
    setMessage("Reading saved transcript…");
    try {
      const data = await api.selectedTranscript(videoId, event, controller.signal);
      if (controller.signal.aborted) return;
      const files = highlightFiles(data, videoId, event);
      if (!files.count) {
        setMessage("No saved transcript lines overlap this highlight.");
        return;
      }

      const link = document.createElement("a");
      link.download = `highlight-${event.id.replace(/[^a-zA-Z0-9_-]/g, "_")}.${format}`;
      const type = format === "vtt" ? "text/vtt" : "text/plain";
      const url = URL.createObjectURL(new Blob([files[format]], { type: type + ";charset=utf-8" }));
      try {
        link.href = url;
        link.click();
        setMessage(`${files.count} ${files.count === 1 ? "cue" : "cues"} · ${link.download}`);
      } finally {
        // Let the browser take ownership of the download before releasing it.
        window.setTimeout(() => URL.revokeObjectURL(url), 1000);
      }
    } catch (error) {
      if (!controller.signal.aborted) {
        setMessage(error instanceof Error ? error.message : "Could not download this highlight. Try again.");
      }
    } finally {
      if (!controller.signal.aborted) setBusy(false);
    }
  }

  return (
    <div className="highlight-download" role="group" aria-label="Selected highlight downloads">
      <strong>Selected highlight</strong>
      <button type="button" disabled={busy} onClick={() => download("vtt")}>Download subtitles (.vtt)</button>
      <button type="button" disabled={busy} onClick={() => download("txt")}>Download transcript (.txt)</button>
      <span role="status">{message || "Subtitles start at the cut. No pre-roll."}</span>
    </div>
  );
}
