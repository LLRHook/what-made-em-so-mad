import type { ActivityEvent, SelectedTranscript, TranscriptSelection } from "./api/types";

function timestamp(ms: number) {
  const two = (n: number) => String(n).padStart(2, "0");
  const seconds = Math.floor(ms / 1000);
  return [Math.floor(seconds / 3600), Math.floor(seconds / 60) % 60, seconds % 60]
    .map(two).join(":") + "." + String(ms % 1000).padStart(3, "0");
}

function payload(text: string) {
  return text.split("\n").map((line) =>
    line.trim() ? line.replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;") : "\u00a0",
  ).join("\n");
}

function validRange({ start_seconds: start, end_seconds: end }: Pick<TranscriptSelection, "start_seconds" | "end_seconds">) {
  return Number.isFinite(start) && Number.isFinite(end) && start >= 0 && end > start;
}

// Python uses Decimal(str(seconds)). Align the same decimal digits before
// subtraction, so a value just below a half-ms stays distinct from a tie.
function decimalSeconds(time: number) {
  const [mantissa, exponent = "0"] = String(time).split("e");
  const [whole, fraction = ""] = mantissa.split(".");
  return { digits: BigInt(whole + fraction), places: fraction.length - Number(exponent) };
}

function relativeMs(time: number, origin: ReturnType<typeof decimalSeconds>, round: "floor" | "nearest") {
  const point = decimalSeconds(time);
  const places = Math.max(3, point.places, origin.places);
  const scaled = (value: typeof point) => value.digits * 10n ** BigInt(places - value.places);
  const unit = 10n ** BigInt(places - 3);
  const offset = scaled(point) - scaled(origin);
  return Number((offset + (round === "nearest" ? unit / 2n : 0n)) / unit);
}

export function highlightFiles(data: SelectedTranscript, videoId: string, event: ActivityEvent) {
  const { event: saved, transcripts } = data;
  const { start_seconds: start, end_seconds: end } = event;
  if (
    data.video_id !== videoId || saved?.id !== event.id || saved.job_id !== event.job_id ||
    saved.start_seconds !== start || saved.end_seconds !== end
  ) {
    throw new Error("The timeline has changed. Refresh it before downloading.");
  }
  if (!validRange(event)) throw new Error("Invalid highlight range.");
  const origin = decimalSeconds(start);
  const duration = relativeMs(end, origin, "floor");
  if (!Number.isSafeInteger(duration) || duration < 1) {
    throw new Error("Select a highlight at least one millisecond long.");
  }
  if (!Array.isArray(transcripts) || transcripts.some((cue) =>
    cue.video_id !== videoId || !validRange(cue) ||
    typeof cue.text !== "string" || !cue.text.trim() || cue.text.includes("\0")
  )) {
    throw new Error("The saved transcript is missing or invalid.");
  }

  // Intersect before quantizing. Preserve repeats, input order for ties and
  // at least one millisecond for every positive overlap inside the cut.
  const cues = transcripts
    .filter((cue) => cue.start_seconds < end && cue.end_seconds > start)
    .sort((a, b) => a.start_seconds - b.start_seconds);
  let txt = "";
  let vtt = "WEBVTT\n\n";
  for (const cue of cues) {
    const from = Math.min(duration - 1, relativeMs(Math.max(start, cue.start_seconds), origin, "nearest"));
    const to = Math.min(duration, Math.max(from + 1, relativeMs(Math.min(end, cue.end_seconds), origin, "nearest")));
    const text = cue.text.replace(/\r\n?/g, "\n");
    txt += text + "\n";
    vtt += `${timestamp(from)} --> ${timestamp(to)}\n${payload(text)}\n\n`;
  }
  return { txt, vtt, count: cues.length };
}
