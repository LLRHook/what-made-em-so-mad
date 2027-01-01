"""Offline highlight export from the timeline and transcripts in WMESM diagnostics."""
from __future__ import annotations

import json
from bisect import bisect_right
from collections.abc import Iterator
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from html import escape
from itertools import accumulate
from pathlib import Path


def _string(value: object, field: str) -> str:
    if not isinstance(value, str) or not value.strip() or "\0" in value:
        raise ValueError(f"Invalid or missing {field}")
    value.encode("utf-8")  # Reject unpaired JSON surrogates before creating any files.
    return value


def _interval(row: dict, field: str) -> tuple[Decimal, Decimal]:
    times = (row.get("start_seconds"), row.get("end_seconds"))
    if any(type(t) not in (int, float) for t in times):
        raise ValueError(f"{field} needs numeric start_seconds and end_seconds")
    start, end = (Decimal(str(t)) for t in times)
    if not start.is_finite() or not end.is_finite() or not 0 <= start < end:
        raise ValueError(f"Invalid time range for {field}")
    return start, end


@dataclass(frozen=True)
class Segment:
    start: Decimal
    end: Decimal
    content: str
    metadata: dict


@dataclass(frozen=True)
class Analysis:
    video_id: str
    job_id: str
    events: dict[str, Segment]
    transcripts: list[Segment]


def _segments(rows: object, name: str, owner_key: str, owner_id: str, content_key: str) -> Iterator[Segment]:
    if not isinstance(rows, list):
        raise ValueError(f"Expected a {name} array in the diagnostics bundle")
    for i, row in enumerate(rows):
        field = f"{name}[{i}]"
        if not isinstance(row, dict) or row.get(owner_key, owner_id) != owner_id:
            raise ValueError(f"Invalid {field} or mismatched {owner_key}")
        start, end = _interval(row, field)
        content = _string(row.get(content_key), f"{field}.{content_key}")
        content = content.replace("\r\n", "\n").replace("\r", "\n")
        # Allowlist only portable fields. Diagnostics may contain private paths,
        # storage details, unrelated transcript snippets and identity references.
        metadata = {"start_seconds": row["start_seconds"], "end_seconds": row["end_seconds"]}
        for attr in ("id", "source"):
            if attr in row:
                metadata[attr] = _string(row[attr], f"{field}.{attr}")
        score = row.get("confidence")
        if score is not None:
            if type(score) not in (float, int) or not 0 <= score <= 1:
                raise ValueError(f"Invalid {field}.confidence")
            metadata["confidence"] = score
        yield Segment(start, end, content, metadata)


def read_analysis(path: Path) -> Analysis:
    bundle = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(bundle, dict) or not isinstance(bundle.get("timeline"), dict):
        raise ValueError("Expected a diagnostics JSON bundle with a timeline")
    timeline = bundle["timeline"]
    job = timeline.get("job")
    if not isinstance(job, dict):
        raise ValueError("Missing timeline.job")
    job_id = _string(job.get("id"), "job ID")
    video_id = _string(job.get("video_id"), "video ID")
    video = bundle.get("video", {})
    if not isinstance(video, dict) or video.get("id", video_id) != video_id:
        raise ValueError("Timeline belongs to another video")

    events = {}
    for event in _segments(timeline.get("activity_events"), "activity_events", "job_id", job_id, "label"):
        event_id = _string(event.metadata.get("id"), "activity event ID")
        if event_id in events:
            raise ValueError(f"Duplicate activity event ID {event_id!r}")
        events[event_id] = event

    # Stable order for concurrent speakers and repeated observations.
    cues = _segments(bundle.get("transcripts"), "transcripts", "video_id", video_id, "text")
    return Analysis(video_id, job_id, events, sorted(cues, key=lambda cue: cue.start))


def _timestamp(ms: int) -> str:
    seconds, millis = divmod(ms, 1000)
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02}:{minutes:02}:{seconds:02}.{millis:03}"


def _payload(text: str) -> str:
    # A blank line terminates a WebVTT cue. Keep internal line breaks visible
    # without letting literal tags or "-->" become subtitle markup.
    return "\n".join(escape(line, quote=False) if line.strip() else "\u00a0" for line in text.split("\n"))


def _milliseconds(seconds: Decimal) -> int:
    return int((seconds * 1000).to_integral_value(rounding=ROUND_HALF_UP))


def export_highlights(analysis: Analysis, ids: list[str], output: Path) -> list[dict]:
    if not ids or len(set(ids)) != len(ids):
        raise ValueError("Select one or more distinct event IDs")
    for key in ids:
        if key not in analysis.events:
            raise ValueError(f"Unknown event ID {key!r}. Use --list to see available IDs.")
        event = analysis.events[key]
        if event.end - event.start < Decimal("0.001"):
            raise ValueError(f"Event {key!r} is shorter than one WebVTT millisecond")

    # Skip earlier cues only when *all* of them have ended, including long overlaps.
    cues = analysis.transcripts
    ends = list(accumulate((cue.end for cue in cues), max))
    output.mkdir(parents=True, exist_ok=False)
    highlights = []
    for index, key in enumerate(ids, 1):
        event = analysis.events[key]
        limit = int((event.end - event.start) * 1000)
        stem = f"highlight-{index:03}"
        timings = []
        with (
            (output / f"{stem}.txt").open("x", encoding="utf-8", newline="\n") as plain,
            (output / f"{stem}.vtt").open("x", encoding="utf-8", newline="\n") as vtt,
        ):
            vtt.write("WEBVTT\n\n")
            for i in range(bisect_right(ends, event.start), len(cues)):
                cue = cues[i]
                if cue.start >= event.end:
                    break
                if cue.end <= event.start:
                    continue
                # Test intersection before rounding. A positive sliver still
                # gets one millisecond, contained within the highlight.
                start = min(limit - 1, _milliseconds(max(event.start, cue.start) - event.start))
                end = min(limit, _milliseconds(min(event.end, cue.end) - event.start))
                end = max(start + 1, end)
                plain.write(cue.content + "\n")
                vtt.write(f"{_timestamp(start)} --> {_timestamp(end)}\n{_payload(cue.content)}\n\n")
                timings.append({**cue.metadata, "start_ms": start, "end_ms": end})

        highlights.append({
            **event.metadata, "label": event.content, "duration_ms": limit,
            "transcript": f"{stem}.txt", "subtitles": f"{stem}.vtt", "cues": timings,
        })

    manifest = {"video_id": analysis.video_id, "job_id": analysis.job_id, "highlights": highlights}
    with (output / "highlights.json").open("x", encoding="utf-8", newline="\n") as out:
        json.dump(manifest, out, ensure_ascii=False, indent=2, allow_nan=False)
        out.write("\n")
    return highlights
