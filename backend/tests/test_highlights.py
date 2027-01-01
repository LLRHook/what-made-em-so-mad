"""Fictional, text-only diagnostics. No application, data directory or media needed."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from app.domain.models import TimelineResponse, TranscriptSegmentResponse
from app.services.highlights import export_highlights, read_analysis

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "export_highlights.py"


def test_timeline_download_contract_matches_cli(tmp_path: Path) -> None:
    source = SCRIPT.parents[1] / "fixtures" / "highlight.json"
    fixture = json.loads(source.read_text(encoding="utf-8"))
    result = _run(_save(tmp_path, fixture), "--event", "first", "--out", "downloads")
    assert result.returncode == 0, result.stderr
    for extension in ("txt", "vtt"):
        file = tmp_path / "downloads" / f"highlight-001.{extension}"
        assert file.read_bytes() == fixture["expected"][extension].encode("utf-8")


def _bundle() -> dict:
    # Use the same response models as the diagnostics writer for both inputs.
    created = "2026-01-01T00:00:00Z"
    timeline = TimelineResponse(
        job=dict(id="job1", video_id="v1", status="complete", params={}, versions={}, created_at=created),
        lifecycle_segments=[],
        streamer_profile=None,
        activity_events=[
            dict(id=key, job_id="job1", start_seconds=start, end_seconds=end,
                 label="talking", confidence=0.91, source="fusion", evidence={"note": "private"})
            for key, start, end in (("A", 10, 13), ("B", 12, 15), ("quiet", 30, 32))
        ],
    )
    cues = [
        ("late", 12.5, 15, "¿Luz? 🌙"),
        ("early", 9.25, 10.5, "灯り"),
        ("outside", 8, 10, "Before"),
        ("repeat1", 10.25, 12, "Blink!"),
        ("repeat2", 10.25, 12, "Blink!"),
        ("touch", 13, 14, "Again"),
        ("spans", 2, 20, "Cloud & <sky> --> blue\r\n\r\nMétéo"),
    ]
    return {
        "export": {"format": "wmesm_diagnostics_bundle@1"},
        "video": {"id": "v1", "local_path": "private"},
        "timeline": timeline.model_dump(mode="json"),
        "transcripts": [
            TranscriptSegmentResponse(
                id=key, video_id="v1", start_seconds=start, end_seconds=end,
                text=text, source="imported", created_at=created,
            ).model_dump(mode="json")
            for key, start, end, text in cues
        ],
        "storage": {"data_dir": "private"},
    }


def _save(directory: Path, bundle: dict) -> Path:
    path = directory / "fictional analysis.json"
    path.write_text(json.dumps(bundle, ensure_ascii=False), encoding="utf-8-sig")
    return path


def _run(source: Path, *args: str) -> subprocess.CompletedProcess:
    # Isolated Python with site-packages disabled checks the standalone command.
    return subprocess.run(
        [sys.executable, "-I", "-S", "-X", "utf8", str(SCRIPT), str(source), *args],
        capture_output=True, encoding="utf-8", cwd=source.parent, timeout=10,
    )


def test_list_and_export_multiple_measured_events(tmp_path: Path) -> None:
    source = _save(tmp_path, _bundle())
    before = source.read_bytes()
    listing = _run(source, "--list")
    assert listing.returncode == 0, listing.stderr
    assert "A\t10.0\t13.0\ttalking\t0.91" in listing.stdout
    assert list(tmp_path.iterdir()) == [source]

    result = _run(source, "--event", "B", "--event", "A", "--out", "sidecars")
    assert result.returncode == 0, result.stderr
    assert source.read_bytes() == before
    dest = tmp_path / "sidecars"
    assert sorted(p.name for p in dest.iterdir()) == [
        "highlight-001.txt", "highlight-001.vtt", "highlight-002.txt", "highlight-002.vtt", "highlights.json",
    ]
    metadata = (dest / "highlights.json").read_text(encoding="utf-8")
    assert "private" not in metadata
    manifest = json.loads(metadata)
    assert (manifest["job_id"], manifest["video_id"]) == ("job1", "v1")
    b, a = manifest["highlights"]
    assert (b["id"], a["id"], a["label"], a["confidence"]) == ("B", "A", "talking", 0.91)
    assert (a["start_seconds"], a["end_seconds"], a["duration_ms"]) == (10, 13, 3000)
    assert [c["id"] for c in a["cues"]] == ["spans", "early", "repeat1", "repeat2", "late"]
    assert a["cues"][1] == {
        "id": "early", "source": "imported", "start_seconds": 9.25, "end_seconds": 10.5,
        "start_ms": 0, "end_ms": 500,
    }
    assert [c["id"] for c in b["cues"]] == ["spans", "late", "touch"]
    assert (dest / b["transcript"]).read_text(encoding="utf-8") == (
        "Cloud & <sky> --> blue\n\nMétéo\n¿Luz? 🌙\nAgain\n"
    )
    assert "00:00:00.500 --> 00:00:03.000\n¿Luz? 🌙" in (dest / b["subtitles"]).read_text(encoding="utf-8")
    assert (dest / a["subtitles"]).read_bytes() == (
        "WEBVTT\n\n"
        "00:00:00.000 --> 00:00:03.000\nCloud &amp; &lt;sky&gt; --&gt; blue\n\u00a0\nMétéo\n\n"
        "00:00:00.000 --> 00:00:00.500\n灯り\n\n"
        "00:00:00.250 --> 00:00:02.000\nBlink!\n\n"
        "00:00:00.250 --> 00:00:02.000\nBlink!\n\n"
        "00:00:02.500 --> 00:00:03.000\n¿Luz? 🌙\n\n"
    ).encode("utf-8")


def test_relative_millisecond_rounding_and_hour_carry(tmp_path: Path) -> None:
    bundle = _bundle()
    event = bundle["timeline"]["activity_events"][0]
    event.update(start_seconds=10.123, end_seconds=3610.1259)
    bundle["transcripts"] = [
        {"start_seconds": start, "end_seconds": end, "text": "tick"}
        for start, end in (
            (10, 10.123), (10.122, 10.1231), (70.1225, 3610.1225),
            (3610.1258, 3611), (3610.1259, 3612),
        )
    ]
    dest = tmp_path / "out"
    export_highlights(read_analysis(_save(tmp_path, bundle)), ["A"], dest)
    assert (dest / "highlight-001.vtt").read_text(encoding="utf-8") == (
        "WEBVTT\n\n"
        "00:00:00.000 --> 00:00:00.001\ntick\n\n"
        "00:01:00.000 --> 01:00:00.000\ntick\n\n"
        "01:00:00.001 --> 01:00:00.002\ntick\n\n"
    )


def test_silent_event_has_no_invented_text_or_unsafe_filename(tmp_path: Path) -> None:
    bundle = _bundle()
    bundle["timeline"]["activity_events"][-1]["id"] = "../CON"
    source = _save(tmp_path, bundle)
    result = _run(source, "--event", "../CON", "--out", "quiet")
    assert result.returncode == 0 and "0 cues" in result.stdout
    assert (tmp_path / "quiet" / "highlight-001.txt").read_bytes() == b""
    assert (tmp_path / "quiet" / "highlight-001.vtt").read_bytes() == b"WEBVTT\n\n"


def test_missing_transcripts_is_distinct_from_a_silent_event(tmp_path: Path) -> None:
    bundle = _bundle()
    del bundle["transcripts"]
    result = _run(_save(tmp_path, bundle), "--event", "A", "--out", "out")
    assert result.returncode == 2 and "transcripts" in result.stderr
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize("selection", [[], ["A", "missing"], ["B", "B"]])
def test_reject_bad_selection_before_writing(tmp_path: Path, selection: list[str]) -> None:
    args = [arg for key in selection for arg in ("--event", key)]
    result = _run(_save(tmp_path, _bundle()), "--out", "out", *args)
    assert result.returncode == 2 and "Traceback" not in result.stderr
    assert not (tmp_path / "out").exists()


def test_refuse_existing_output(tmp_path: Path) -> None:
    source = _save(tmp_path, _bundle())
    dest = tmp_path / "out"
    dest.mkdir()
    old = dest / "highlight-001.vtt"
    old.write_bytes(b"keep me")
    result = _run(source, "--event", "A", "--out", "out")
    assert result.returncode == 2 and "already exists" in result.stderr
    assert list(dest.iterdir()) == [old] and old.read_bytes() == b"keep me"


@pytest.mark.parametrize("change, error", [
    ({"start_seconds": -1}, "time range"),
    ({"start_seconds": 15}, "time range"),
    ({"end_seconds": float("inf")}, "time range"),
    ({"start_seconds": True}, "numeric"),
    ({"text": "\0"}, "text"),
    ({"video_id": "v2"}, "video_id"),
])
def test_invalid_transcript(tmp_path: Path, change: dict, error: str) -> None:
    bundle = _bundle()
    bundle["transcripts"][0].update(change)
    with pytest.raises(ValueError, match=error):
        read_analysis(_save(tmp_path, bundle))


def test_ambiguous_or_unrepresentable_events(tmp_path: Path) -> None:
    bundle = _bundle()
    second = bundle["timeline"]["activity_events"][1]
    second["id"] = "A"
    with pytest.raises(ValueError, match="Duplicate"):
        read_analysis(_save(tmp_path, bundle))
    second.update(id="B", end_seconds=12.0001)
    dest = tmp_path / "out"
    with pytest.raises(ValueError, match="millisecond"):
        export_highlights(read_analysis(_save(tmp_path, bundle)), ["A", "B"], dest)
    assert not dest.exists()
