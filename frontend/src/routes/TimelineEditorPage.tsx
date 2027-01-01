import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useParams } from "react-router";
import { ApiCallError, api } from "../api/client";
import type { ClipResponse, TimelineResponse, VideoSummary } from "../api/types";
import { ClipRangeForm, type ClipFormValues, type ClipRangeHandle } from "../components/ClipRangeForm";
import { SavedClips } from "../components/SavedClips";
import { Player } from "../components/Player";
import { TimelineShell } from "../components/TimelineShell";

export function TimelineEditorPage() {
  const { videoId } = useParams<{ videoId: string }>();
  return <VideoEditor key={videoId} videoId={videoId} />;
}

function VideoEditor({ videoId }: { videoId?: string }) {
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const [video, setVideo] = useState<VideoSummary | null>(null);
  const [timeline, setTimeline] = useState<TimelineResponse | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [timelineError, setTimelineError] = useState<string | null>(null);
  const [analyzing, setAnalyzing] = useState(false);
  const range = useRef<ClipRangeHandle>(null);
  const [clip, setClip] = useState<ClipResponse | null>(null);
  const [clips, setClips] = useState<ClipResponse[]>([]);
  const [clipError, setClipError] = useState<string | null>(null);
  const [listError, setListError] = useState(false);
  const [clipHint, setClipHint] = useState<string | null>(null);
  const [clipStatus, setClipStatus] = useState<string | null>(null);
  const [analysisProfile, setAnalysisProfile] = useState<"fast" | "balanced" | "best">("balanced");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!videoId) return;
    let alive = true;
    Promise.allSettled([api.getVideo(videoId), api.getVideoTimeline(videoId), api.listVideoClips(videoId)]).then(([videoResult, timelineResult, clipsResult]) => {
      if (!alive) return;
      if (videoResult.status === "fulfilled") {
        setVideo(videoResult.value);
      } else {
        const e = videoResult.reason;
        setLoadError(e instanceof ApiCallError ? `${e.code}: ${e.message}` : "could not load video");
      }
      if (timelineResult.status === "fulfilled") {
        setTimeline(timelineResult.value);
        setTimelineError(null);
      } else {
        const e = timelineResult.reason;
        if (!(e instanceof ApiCallError && e.status === 404)) {
          setTimelineError(e instanceof ApiCallError ? e.message : "Could not load timeline. Try Refresh timeline.");
        }
      }
      if (clipsResult.status === "fulfilled") {
        setClips(clipsResult.value);
      } else {
        setListError(true);
      }
    });
    return () => {
      alive = false;
    };
  }, [videoId]);

  async function loadTimeline(force: boolean) {
    if (!videoId || analyzing) return;
    setAnalyzing(true);
    setTimelineError(null);
    try {
      setTimeline(await (force
        ? api.analyzeVideo(videoId, true, analysisProfile)
        : api.getVideoTimeline(videoId)));
    } catch (e) {
      if (!force && e instanceof ApiCallError && e.status === 404) {
        setTimeline(null);
      } else {
        setTimelineError(e instanceof ApiCallError ? e.message : "Could not load timeline. Try Refresh timeline.");
      }
    } finally {
      setAnalyzing(false);
    }
  }

  const handleSeek = useCallback((seconds: number) => {
    if (!videoRef.current) return;
    videoRef.current.currentTime = seconds;
    videoRef.current.play().catch(() => undefined);
  }, []);

  function jumpToMarker(seconds: number) {
    const player = videoRef.current;
    if (!player) return;
    player.pause();
    player.currentTime = seconds;
  }

  async function refreshClips() {
    if (!videoId) return;
    try {
      setClips(await api.listVideoClips(videoId));
      setListError(false);
    } catch {
      // The write has already succeeded. Retrying a read must not export again.
      setListError(true);
    }
  }

  function clearNotices() {
    setClipError(null);
    setClipHint(null);
    setClipStatus(null);
  }

  function showError(error: unknown, fallback: string) {
    if (error instanceof ApiCallError) {
      setClipError(`${error.code}: ${error.message}`);
      if (error.setupHint) setClipHint(error.setupHint);
    } else {
      setClipError(fallback);
    }
  }

  function replaceClip(item: ClipResponse) {
    setClips((rows) => rows.map((row) => row.id === item.id ? item : row));
    setClip((previous) => previous?.id === item.id ? item : previous);
  }

  async function handleUpdate(id: string, changes: { title?: string; accepted?: boolean }) {
    if (busy) return false;
    setBusy(true);
    clearNotices();
    try {
      replaceClip(await api.updateClip(id, changes));
      setClipStatus("Clip updated.");
      return true;
    } catch (e) {
      showError(e, "Could not update the clip.");
      return false;
    } finally {
      setBusy(false);
    }
  }

  async function handleDelete(id: string) {
    if (busy) return;
    setBusy(true);
    clearNotices();
    try {
      await api.deleteClip(id);
      setClips((rows) => rows.filter((row) => row.id !== id));
      setClip((previous) => previous?.id === id ? null : previous);
      setClipStatus("Clip deleted. The source video is unchanged.");
    } catch (e) {
      showError(e, "Could not delete the clip.");
    } finally {
      setBusy(false);
    }
  }

  async function exportCut(input: ClipFormValues | string) {
    if (!videoId || busy) return;
    const settings = typeof input === "string" ? range.current?.getSettings() : input;
    if (!settings) return;
    setBusy(true);
    setClip(null);
    clearNotices();
    try {
      let id: string;
      if (typeof input === "string") {
        id = input;
      } else {
        const draft = await api.createClipDraft({
          video_id: videoId,
          start_seconds: input.start_seconds,
          end_seconds: input.end_seconds,
          labels: input.labels,
          title: input.title || null,
        });
        id = draft.id;
        setClips((rows) => [draft, ...rows]);
      }
      const exported = await api.exportClip(id, {
        pre_roll_seconds: settings.pre_roll_seconds,
        post_roll_seconds: settings.post_roll_seconds,
        mode: settings.mode,
      });
      setClip(exported);
      replaceClip(exported);
    } catch (e) {
      showError(e, "Export failed. Review the clip list before trying again.");
    } finally {
      await refreshClips();
      setBusy(false);
    }
  }

  async function handleSuggestClips() {
    if (!videoId) return;
    setBusy(true);
    clearNotices();
    try {
      const created = await api.suggestClips(videoId);
      await refreshClips();
      setClipStatus(`Created ${created.length} suggested clip draft${created.length === 1 ? "" : "s"}.`);
    } catch (e) {
      setClipError(e instanceof ApiCallError ? `${e.code}: ${e.message}` : "suggested clip generation failed");
    } finally {
      setBusy(false);
    }
  }

  async function handleBatchExport() {
    clearNotices();
    const draftIds = clips.filter((item) => item.status === "draft").map((item) => item.id);
    if (draftIds.length === 0) {
      setClipStatus("No draft clips to export.");
      return;
    }
    const settings = range.current?.getSettings();
    if (!settings || busy) return;
    setBusy(true);
    try {
      const result = await api.batchExportClips(draftIds, settings);
      const exported = new Map(result.clips.map((row) => [row.id, row]));
      setClips((rows) => rows.map((row) => exported.get(row.id) ?? row));
      const count = result.clips.length;
      const failed = result.clips.filter((row) => row.status === "failed").length;
      setClipStatus(`Batch export processed ${count} clip${count === 1 ? "" : "s"}.` +
        (failed ? ` ${failed} failed. Use Manage to retry.` : ""));
    } catch (e) {
      showError(e, "Batch export failed.");
      await refreshClips();
    } finally {
      setBusy(false);
    }
  }

  async function handleCleanup() {
    if (!videoId || busy || !window.confirm("Delete the generated thumbnails? Your source and clips will stay.")) return;
    setBusy(true);
    clearNotices();
    try {
      await api.cleanupVideo(videoId, { thumbnails: true, clips: false });
      setClipStatus("Deleted generated thumbnails for this video.");
      try {
        setVideo(await api.getVideo(videoId));
      } catch {
        setClipError("Reload the page to refresh the video details.");
      }
    } catch (e) {
      setClipError(e instanceof ApiCallError ? `${e.code}: ${e.message}` : "cleanup failed");
    } finally {
      setBusy(false);
    }
  }

  if (loadError) {
    return (
      <section>
        <p role="alert">Failed to load video: {loadError}</p>
        <Link to="/">Back to projects</Link>
      </section>
    );
  }
  if (!video) return <p>Loading video...</p>;

  return (
    <section aria-labelledby="editor-heading" className="editor">
      <div className="editor-head">
        <div>
          <h1 id="editor-heading">{video.title ?? video.source_uri}</h1>
          <details className="path">
            <summary>Local file</summary>
            <code>{video.local_path}</code>
          </details>
        </div>
        <label className="profile">
          Analysis profile
          <select value={analysisProfile} onChange={(event) => setAnalysisProfile(event.currentTarget.value as typeof analysisProfile)}>
            <option value="fast">Fast</option>
            <option value="balanced">Balanced</option>
            <option value="best">Best</option>
          </select>
        </label>
      </div>
      <div className="cut-workspace">
        <Player ref={videoRef} src={video.source_url} />
        <ClipRangeForm
          ref={range}
          readPosition={() => videoRef.current?.readyState ? videoRef.current.currentTime : undefined}
          onJump={jumpToMarker}
          initialEnd={Math.min(5, video.duration_seconds ?? 5)}
          videoDuration={video.duration_seconds}
          onSubmit={exportCut}
          busy={busy}
        />
      </div>
      {clip ? (
        <div role="status" className="clip-result">
          <strong>{clip.title || "Clip"}</strong>
          <span>{clip.start_seconds}–{clip.end_seconds} s · {clip.status}</span>
          {clip.output_url ? (
            <a href={clip.output_url} download>Download clip</a>
          ) : (
            <code>{clip.output_path ?? "(pending)"}</code>
          )}
        </div>
      ) : null}
      {clipStatus ? <p role="status" className="success">{clipStatus}</p> : null}
      {clipError ? (
        <p role="alert" className="error">
          {clipError}{clipHint ? <> - {clipHint}</> : null}
        </p>
      ) : null}
      {listError && (
        <div className="clip-actions" role="alert">
          The clip list may be out of date.
          <button
            type="button"
            disabled={busy}
            onClick={async () => {
              setBusy(true);
              try {
                await refreshClips();
              } finally {
                setBusy(false);
              }
            }}
          >
            Refresh list
          </button>
        </div>
      )}
      <TimelineShell
        video={video}
        timeline={timeline}
        playerRef={videoRef}
        analyzing={analyzing}
        timelineError={timelineError}
        onRefresh={() => loadTimeline(false)}
        onReanalyze={() => loadTimeline(true)}
        onSeek={handleSeek}
        onUseRange={(start, end) => range.current?.choose(start, end)}
        busy={busy}
      />
      <div className="clip-actions">
        <button type="button" onClick={handleSuggestClips} disabled={busy}>
          Suggest clips
        </button>
        <button type="button" onClick={handleBatchExport} disabled={busy || clips.length === 0}>
          Export draft clips
        </button>
        <button type="button" className="delete-thumbs" onClick={handleCleanup} disabled={busy}>
          Delete thumbnails
        </button>
      </div>
      <SavedClips
        clips={clips}
        busy={busy}
        onSeek={handleSeek}
        onUpdate={handleUpdate}
        onDelete={handleDelete}
        onExport={exportCut}
      />
    </section>
  );
}
