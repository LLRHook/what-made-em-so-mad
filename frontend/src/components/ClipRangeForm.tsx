import { useImperativeHandle, useRef, useState, type Ref } from "react";

export type ClipFormValues = {
  start_seconds: number;
  end_seconds: number;
  title: string;
  labels: string[];
  pre_roll_seconds: number;
  post_roll_seconds: number;
  mode: "stream_copy_when_possible" | "re_encode";
};

type ExportSettings = Pick<ClipFormValues, "pre_roll_seconds" | "post_roll_seconds" | "mode">;

export type ClipRangeHandle = {
  getSettings: () => ExportSettings | null;
  choose: (start: number, end: number) => void;
};

type Props = {
  ref?: Ref<ClipRangeHandle>;
  readPosition?: () => number | undefined;
  onJump?: (seconds: number) => void;
  initialStart?: number;
  initialEnd?: number;
  videoDuration?: number | null;
  onSubmit: (values: ClipFormValues) => void;
  busy?: boolean;
};

export function validateRange(start: number, end: number, duration: number | null | undefined): string | null {
  if (!Number.isFinite(start) || start < 0) return "start must be ≥ 0";
  if (!Number.isFinite(end) || end <= start) return "end must be greater than start";
  if (duration != null && end > duration) return "range extends past end of video";
  return null;
}

function roundSeconds(seconds: number): number {
  return Math.round(seconds * 1000) / 1000;
}

export function ClipRangeForm({
  ref, readPosition, onJump, initialStart = 0, initialEnd = 5, videoDuration, onSubmit, busy,
}: Props) {
  const startInput = useRef<HTMLInputElement>(null);
  const [start, setStart] = useState(initialStart);
  const [end, setEnd] = useState(initialEnd);
  const [title, setTitle] = useState("");
  const [labelsText, setLabelsText] = useState("");
  const [preRoll, setPreRoll] = useState(2);
  const [postRoll, setPostRoll] = useState(3);
  const [error, setError] = useState<string | null>(null);

  const [note, setNote] = useState("");
  const [precise, setPrecise] = useState(false);

  const before = useRef<HTMLInputElement>(null);
  const after = useRef<HTMLInputElement>(null);

  function getSettings(): ExportSettings | null {
    if (precise) return { pre_roll_seconds: 0, post_roll_seconds: 0, mode: "re_encode" };
    if (!Number.isFinite(preRoll) || preRoll < 0) {
      setError("Enter a pre-roll of zero seconds or more.");
      before.current?.focus();
      return null;
    }
    if (!Number.isFinite(postRoll) || postRoll < 0) {
      setError("Enter a post-roll of zero seconds or more.");
      after.current?.focus();
      return null;
    }
    return { pre_roll_seconds: preRoll, post_roll_seconds: postRoll, mode: "stream_copy_when_possible" };
  }

  useImperativeHandle(ref, () => ({
    getSettings,
    choose(from, to) {
      if (busy) return;
      const first = roundSeconds(from);
      const last = roundSeconds(to);
      const reason = validateRange(first, last, videoDuration);
      startInput.current?.focus();
      setError(reason);
      if (reason) return;
      setStart(first);
      setEnd(last);
      setPrecise(true);
      setNote("Highlight loaded with no extra footage.");
    },
  }));

  function mark(edge: "start" | "end") {
    const current = readPosition?.();
    if (current == null || !Number.isFinite(current) || current < 0) {
      setError("Load the video before setting a marker.");
      return;
    }
    const position = Math.min(roundSeconds(current), videoDuration ?? Infinity);
    if (edge === "start") setStart(position);
    else setEnd(position);
    setNote(`${edge === "start" ? "Start" : "End"} set at ${position.toFixed(3)} s.`);
    setError(null);
  }

  function marker(edge: "start" | "end", value: number) {
    if (!readPosition) return null;
    return (
      <div className="marker-actions">
        <button type="button" onClick={() => mark(edge)} disabled={busy}>Mark {edge}</button>
        {onJump && (
          <button
            type="button"
            onClick={() => onJump(value)}
            aria-label={`Go to ${edge}`}
            disabled={busy || !Number.isFinite(value) || value < 0 || (videoDuration != null && value > videoDuration)}
          >
            Go
          </button>
        )}
      </div>
    );
  }

  function handleSubmit(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    if (busy) return;
    setNote("");
    const err = validateRange(start, end, videoDuration);
    if (err) {
      setError(err);
      return;
    }
    const settings = getSettings();
    if (!settings) return;
    setError(null);
    onSubmit({
      start_seconds: start,
      end_seconds: end,
      title,
      labels: labelsText
        .split(",")
        .map((s) => s.trim())
        .filter(Boolean),
      ...settings,
    });
  }

  return (
    <form noValidate onSubmit={handleSubmit} aria-labelledby="clip-form-heading" className="clip-form">
      <div className="clip-heading">
        <h2 id="clip-form-heading">Clip range</h2>
        <span title="Duration without extra time">{end > start ? `${(end - start).toFixed(3)} s` : "Check range"}</span>
      </div>
      <div className="boundary">
        <label>
          Start (seconds)
          <input
            ref={startInput}
            type="number"
            step="0.001"
            min={0}
            value={Number.isFinite(start) ? start : ""}
            onChange={(e) => { setStart(e.currentTarget.valueAsNumber); setNote(""); setError(null); }}
          />
        </label>
        {marker("start", start)}
      </div>
      <div className="boundary">
        <label>
          End (seconds)
          <input
            type="number"
            step="0.001"
            min={0}
            value={Number.isFinite(end) ? end : ""}
            onChange={(e) => { setEnd(e.currentTarget.valueAsNumber); setNote(""); setError(null); }}
          />
        </label>
        {marker("end", end)}
      </div>
      <label className="precise">
        <input
          type="checkbox"
          checked={precise}
          disabled={busy}
          onChange={(event) => {
            setPrecise(event.currentTarget.checked);
            setError(null);
            setNote("");
          }}
        />
        Precise trim
      </label>
      {precise ? (
        <p className="trim-note">Re-encode just the marked range. Slower, with no pre-roll or post-roll.</p>
      ) : (
        <>
          <label>
            Pre-roll (seconds)
            <input
              type="number"
              ref={before}
              step="0.001"
              min={0}
              value={Number.isFinite(preRoll) ? preRoll : ""}
              onChange={(e) => { setPreRoll(e.currentTarget.valueAsNumber); setError(null); }}
            />
          </label>
          <label>
            Post-roll (seconds)
            <input
              type="number"
              ref={after}
              step="0.001"
              min={0}
              value={Number.isFinite(postRoll) ? postRoll : ""}
              onChange={(e) => { setPostRoll(e.currentTarget.valueAsNumber); setError(null); }}
            />
          </label>
        </>
      )}
      <label className="clip-detail">
        Title (optional)
        <input maxLength={120} value={title} onChange={(e) => setTitle(e.target.value)} />
      </label>
      <label className="clip-detail">
        Labels (comma-separated, optional)
        <input value={labelsText} onChange={(e) => setLabelsText(e.target.value)} />
      </label>
      {note && !error ? <p role="status" className="mark-note">{note}</p> : null}
      {error ? (
        <p role="alert" className="error">
          {error}
        </p>
      ) : null}
      <button type="submit" disabled={busy}>
        {busy ? "Working…" : "Export clip"}
      </button>
    </form>
  );
}
