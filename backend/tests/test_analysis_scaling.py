"""Regression tests for local media analysis & timeline postprocessing scaling."""
from __future__ import annotations

import concurrent.futures
import io
import json
import logging
import math
import random
import shutil
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from app.core.errors import ValidationFailedError
from app.services import analysis as analysis_mod
from app.services import evaluation as eval_mod
from app.services.analysis import (
    AudioWindow,
    ExpressionSample,
    VadInterval,
    _classify_activity,
    _expression_cues_for_window,
    _face_clusters,
    _label_window,
    _match_overlapping_intervals,
    _match_point_samples,
    _merge_labeled_windows,
    _pcm16_rms,
    _percentile,
    _transcript_cues_for_window,
    _vad_cues_for_window,
    ensure_auto_analysis,
    list_vad_segments,
)
from app.services.ffprobe import ProbedMetadata


class _CountingSequence:
    """Sequence wrapper that counts element reads deterministically."""

    def __init__(self, items: list[Any]) -> None:
        self._items = list(items)
        self.reads = 0

    def __len__(self) -> int:
        return len(self._items)

    def __bool__(self) -> bool:
        return bool(self._items)

    def __getitem__(self, idx: Any) -> Any:
        if isinstance(idx, slice):
            sliced = self._items[idx]
            self.reads += len(sliced)
            return sliced
        self.reads += 1
        return self._items[idx]

    def __iter__(self):
        for item in self._items:
            self.reads += 1
            yield item


_CHILD_PYTHON = getattr(sys, "_base_executable", sys.executable)


def _naive_pcm16_rms(data: bytes) -> float:
    count = len(data) // 2
    if count == 0:
        return 0.0
    total = 0
    for i in range(0, count * 2, 2):
        sample = int.from_bytes(data[i : i + 2], byteorder="little", signed=True)
        total += sample * sample
    return math.sqrt(total / count) / 32768.0


def _brute_force_classify_activity(
    audio_windows: list[AudioWindow],
    streamer_profile: dict[str, Any],
    vad_segments: list[VadInterval],
    expression_features: list[ExpressionSample],
    transcripts: list[dict[str, Any]],
) -> list[analysis_mod.LabeledWindow]:
    nonzero = [w.rms for w in audio_windows if w.rms > 0]
    median = _percentile(nonzero, 50) if nonzero else 0.0
    p75 = _percentile(nonzero, 75) if nonzero else 0.0
    p90 = _percentile(nonzero, 90) if nonzero else 0.0
    labels = [
        _label_window(
            w,
            median=median,
            p75=p75,
            p90=p90,
            streamer_profile=streamer_profile,
            transcript_cues=_transcript_cues_for_window(w, transcripts),
            vad_cues=_vad_cues_for_window(w, vad_segments),
            expression_cues=_expression_cues_for_window(w, expression_features),
        )
        for w in audio_windows
    ]
    return _merge_labeled_windows(labels)


def _brute_force_match_segments(
    truth: list[dict[str, Any]],
    pred: list[dict[str, Any]],
    *,
    min_iou: float = 0.5,
) -> tuple[list[tuple[dict[str, Any], dict[str, Any]]], list[float]]:
    available = set(range(len(truth)))
    matches: list[tuple[dict[str, Any], dict[str, Any]]] = []
    errors: list[float] = []
    for prediction in sorted(pred, key=lambda item: item.get("confidence", 0.0), reverse=True):
        best_index = None
        best_iou = 0.0
        for index in sorted(available):
            score = eval_mod._iou_seconds(truth[index], prediction)
            if score > best_iou:
                best_iou = score
                best_index = index
        if best_index is not None and best_iou >= min_iou:
            actual = truth[best_index]
            available.remove(best_index)
            matches.append((actual, prediction))
            errors.append(abs(actual["start_seconds"] - prediction["start_seconds"]))
            errors.append(abs(actual["end_seconds"] - prediction["end_seconds"]))
    return matches, errors


def test_pcm16_rms_matches_reference_in_stdlib_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(analysis_mod, "_get_numpy", lambda: None)

    cases = [
        b"",
        b"\x7f",
        struct.pack("<4h", 0, 0, 0, 0),
        struct.pack("<4h", -32768, 32767, -32768, 32767),
        struct.pack("<6h", -12345, 5432, 0, 12000, -900, 31000) + b"\xff",
        struct.pack("<1024h", *[int(16000 * math.sin(i * 0.1)) for i in range(1024)]),
    ]
    for payload in cases:
        assert _pcm16_rms(payload) == pytest.approx(_naive_pcm16_rms(payload), rel=1e-12, abs=1e-12)


def test_pcm16_rms_uses_numpy_fast_path_when_available(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []

    class _FakeArray:
        def __init__(self, values: list[float]) -> None:
            self.values = values

        def astype(self, _dtype: Any, copy: bool = False) -> _FakeArray:
            calls.append("astype")
            return _FakeArray([float(v) for v in self.values])

    class _FakeNumpy:
        float64 = float

        @staticmethod
        def frombuffer(buf: bytes | memoryview, dtype: str = "<i2") -> _FakeArray:
            assert dtype == "<i2"
            calls.append("frombuffer")
            raw = bytes(buf)
            count = len(raw) // 2
            return _FakeArray(list(struct.unpack(f"<{count}h", raw)))

        @staticmethod
        def dot(a: _FakeArray, b: _FakeArray) -> float:
            calls.append("dot")
            return sum(x * y for x, y in zip(a.values, b.values))

    monkeypatch.setattr(analysis_mod, "_get_numpy", lambda: _FakeNumpy())
    payload = struct.pack("<8h", -10000, 10000, -20000, 20000, 0, 5000, -5000, 15000)
    got = _pcm16_rms(payload)
    assert calls == ["frombuffer", "astype", "dot"]
    assert got == pytest.approx(_naive_pcm16_rms(payload), rel=1e-12, abs=1e-12)


def test_pcm16_rms_real_numpy_matches_stdlib_and_reference(monkeypatch: pytest.MonkeyPatch) -> None:
    np = pytest.importorskip("numpy")
    rng = random.Random(2026)
    payloads = [
        b"",
        struct.pack("<4h", 0, 0, 0, 0),
        struct.pack("<4h", -32768, 32767, -32768, 32767),
        struct.pack("<40000h", *[int(20000 * math.sin(i * 0.05)) for i in range(40000)]),
    ]
    for _ in range(32):
        n = rng.randint(1, 2000)
        payloads.append(struct.pack(f"<{n}h", *[rng.randint(-32768, 32767) for _ in range(n)]))

    for payload in payloads:
        monkeypatch.setattr(analysis_mod, "_get_numpy", lambda: np)
        with_numpy = _pcm16_rms(payload)
        monkeypatch.setattr(analysis_mod, "_get_numpy", lambda: None)
        with_stdlib = _pcm16_rms(payload)
        expected = _naive_pcm16_rms(payload)
        assert with_numpy == expected
        assert with_stdlib == expected


def test_audio_windows_does_not_deadlock_on_large_stderr(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """BUG-025 regression: heavy stderr output must not fill a pipe buffer and deadlock."""
    fake_video = tmp_path / "vod.mp4"
    fake_video.write_bytes(b"placeholder")

    # Emit 256 KB to stderr BEFORE writing 2s of 16 kHz PCM16 audio to stdout.
    # With stderr=subprocess.PIPE (unconsumed), writing >64 KB blocks forever.
    helper_script = tmp_path / "noisy_ffmpeg.py"
    helper_script.write_text(
        (
            "import struct, sys\n"
            "sys.stderr.buffer.write(b'W' * (256 * 1024))\n"
            "sys.stderr.buffer.flush()\n"
            "chunk = struct.pack('<16000h', *([16384] * 16000))\n"
            "sys.stdout.buffer.write(chunk)\n"
            "sys.stdout.buffer.write(chunk)\n"
            "sys.stdout.buffer.flush()\n"
        ),
        encoding="utf-8",
    )

    real_popen = subprocess.Popen
    captured_stderr_arg: list[Any] = []
    spawned: list[subprocess.Popen[bytes]] = []

    def redirected_popen(_cmd: list[str], **kwargs: Any):
        captured_stderr_arg.append(kwargs.get("stderr"))
        proc = real_popen([_CHILD_PYTHON, str(helper_script)], **kwargs)
        spawned.append(proc)
        return proc

    monkeypatch.setattr(analysis_mod.shutil, "which", lambda _name: "ffmpeg")
    monkeypatch.setattr(analysis_mod.subprocess, "Popen", redirected_popen)

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(analysis_mod._audio_windows, fake_video, 2.0, window_seconds=1.0)
        try:
            windows = future.result(timeout=5.0)
        except concurrent.futures.TimeoutError:
            for proc in spawned:
                proc.kill()
            pytest.fail("_audio_windows timed out (deadlocked on stderr pipe)")

    assert captured_stderr_arg == [subprocess.DEVNULL]
    assert len(windows) == 2
    assert windows[0].rms == pytest.approx(0.5, rel=1e-4)
    assert windows[1].rms == pytest.approx(0.5, rel=1e-4)


def test_audio_windows_logs_nonzero_exit_with_window_count(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    fake_video = tmp_path / "vod.mp4"
    fake_video.write_bytes(b"placeholder")

    partial_script = tmp_path / "partial_fail.py"
    partial_script.write_text(
        (
            "import struct, sys\n"
            "sys.stdout.buffer.write(struct.pack('<16000h', *([16384] * 16000)))\n"
            "sys.stdout.buffer.flush()\n"
            "sys.exit(3)\n"
        ),
        encoding="utf-8",
    )
    empty_script = tmp_path / "empty_fail.py"
    empty_script.write_text("import sys; sys.exit(2)\n", encoding="utf-8")

    real_popen = subprocess.Popen
    monkeypatch.setattr(analysis_mod.shutil, "which", lambda _name: "ffmpeg")

    monkeypatch.setattr(
        analysis_mod.subprocess,
        "Popen",
        lambda _cmd, **kw: real_popen([_CHILD_PYTHON, str(partial_script)], **kw),
    )
    with caplog.at_level(logging.WARNING, logger="app.services.analysis"):
        partial = analysis_mod._audio_windows(fake_video, duration=2.0, window_seconds=1.0)
    assert len(partial) == 1
    assert any("exited with code 3" in rec.message and "1 windows decoded" in rec.message for rec in caplog.records)

    caplog.clear()
    monkeypatch.setattr(
        analysis_mod.subprocess,
        "Popen",
        lambda _cmd, **kw: real_popen([_CHILD_PYTHON, str(empty_script)], **kw),
    )
    with caplog.at_level(logging.WARNING, logger="app.services.analysis"):
        empty = analysis_mod._audio_windows(fake_video, duration=2.0, window_seconds=1.0)
    assert empty == []
    assert any("exited with code 2" in rec.message and "0 windows decoded" in rec.message for rec in caplog.records)


def test_audio_windows_kills_child_on_wait_timeout(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    fake_video = tmp_path / "vod.mp4"
    fake_video.write_bytes(b"placeholder")

    hang_script = tmp_path / "hang_after_eof.py"
    hang_script.write_text(
        (
            "import os, struct, sys, time\n"
            "sys.stdout.buffer.write(struct.pack('<16000h', *([16384] * 16000)))\n"
            "sys.stdout.buffer.flush()\n"
            "sys.stdout.close()\n"
            "os.close(1)\n"
            "time.sleep(8)\n"
        ),
        encoding="utf-8",
    )

    real_popen = subprocess.Popen
    spawned: list[subprocess.Popen[bytes]] = []

    def redirected_popen(_cmd: list[str], **kwargs: Any):
        proc = real_popen([_CHILD_PYTHON, str(hang_script)], **kwargs)
        spawned.append(proc)
        return proc

    monkeypatch.setattr(analysis_mod.shutil, "which", lambda _name: "ffmpeg")
    monkeypatch.setattr(analysis_mod.subprocess, "Popen", redirected_popen)

    t0 = time.monotonic()
    with caplog.at_level(logging.WARNING, logger="app.services.analysis"):
        windows = analysis_mod._audio_windows(fake_video, duration=2.0, window_seconds=1.0, wait_timeout=0.2)
    elapsed = time.monotonic() - t0

    assert len(windows) == 1
    assert elapsed < 5.0
    assert len(spawned) == 1
    assert spawned[0].poll() is not None
    assert any("wait timed out" in rec.message and "1 windows decoded" in rec.message for rec in caplog.records)


def test_audio_windows_kills_child_on_midstream_exception(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_video = tmp_path / "vod.mp4"
    fake_video.write_bytes(b"placeholder")

    stream_script = tmp_path / "long_stream.py"
    stream_script.write_text(
        (
            "import struct, sys, time\n"
            "chunk = struct.pack('<16000h', *([8192] * 16000))\n"
            "for _ in range(100):\n"
            "    sys.stdout.buffer.write(chunk)\n"
            "    sys.stdout.buffer.flush()\n"
            "    time.sleep(0.1)\n"
        ),
        encoding="utf-8",
    )

    real_popen = subprocess.Popen
    spawned: list[subprocess.Popen[bytes]] = []

    def redirected_popen(_cmd: list[str], **kwargs: Any):
        proc = real_popen([_CHILD_PYTHON, str(stream_script)], **kwargs)
        spawned.append(proc)
        return proc

    monkeypatch.setattr(analysis_mod.shutil, "which", lambda _name: "ffmpeg")
    monkeypatch.setattr(analysis_mod.subprocess, "Popen", redirected_popen)
    monkeypatch.setattr(analysis_mod, "_pcm16_rms", lambda _data: (_ for _ in ()).throw(RuntimeError("synthetic rms failure")))

    t0 = time.monotonic()
    with pytest.raises(RuntimeError, match="synthetic rms failure"):
        analysis_mod._audio_windows(fake_video, duration=100.0, window_seconds=1.0, wait_timeout=1.0)
    elapsed = time.monotonic() - t0

    assert elapsed < 5.0
    assert len(spawned) == 1
    assert spawned[0].poll() is not None


def test_audio_windows_cancels_and_kills_child_mid_decode(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_video = tmp_path / "vod.mp4"
    fake_video.write_bytes(b"placeholder")

    stream_script = tmp_path / "slow_stream.py"
    stream_script.write_text(
        (
            "import struct, sys, time\n"
            "chunk = struct.pack('<16000h', *([8192] * 16000))\n"
            "for _ in range(100):\n"
            "    sys.stdout.buffer.write(chunk)\n"
            "    sys.stdout.buffer.flush()\n"
            "    time.sleep(0.05)\n"
        ),
        encoding="utf-8",
    )

    real_popen = subprocess.Popen
    spawned: list[subprocess.Popen[bytes]] = []

    def redirected_popen(_cmd: list[str], **kwargs: Any):
        proc = real_popen([_CHILD_PYTHON, str(stream_script)], **kwargs)
        spawned.append(proc)
        return proc

    monkeypatch.setattr(analysis_mod.shutil, "which", lambda _name: "ffmpeg")
    monkeypatch.setattr(analysis_mod.subprocess, "Popen", redirected_popen)

    checks = 0

    def cancel_on_second_chunk() -> None:
        nonlocal checks
        checks += 1
        if checks >= 2:
            raise ValidationFailedError("analysis job was cancelled")

    t0 = time.monotonic()
    with pytest.raises(ValidationFailedError, match="cancelled"):
        analysis_mod._audio_windows(
            fake_video,
            duration=100.0,
            window_seconds=1.0,
            check_cancelled=cancel_on_second_chunk,
            cancel_check_interval_seconds=0.0,
            wait_timeout=1.0,
        )
    elapsed = time.monotonic() - t0

    assert checks == 2
    assert elapsed < 3.0
    assert len(spawned) == 1
    assert spawned[0].poll() is not None


def test_run_analysis_job_cancellation_kills_audio_child_promptly(
    client,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("app.api.videos.has_ffmpeg", lambda: True)
    monkeypatch.setattr("app.api.videos.has_ffprobe", lambda: True)
    monkeypatch.setattr(
        "app.api.videos.probe_file",
        lambda _p: ProbedMetadata(duration_seconds=30.0, fps=30.0, width=640, height=360, codec="h264"),
    )
    monkeypatch.setattr("app.api.videos.generate_thumbnails", lambda *a, **k: [])
    monkeypatch.setattr(analysis_mod, "_silero_vad_segments", lambda *_a, **_k: [])
    monkeypatch.setattr(analysis_mod, "_audio_windows", lambda *_a, **_k: [AudioWindow(0.0, 5.0, 0.05)])

    res = client.post("/api/videos", files={"file": ("vod.mp4", io.BytesIO(b"fake-video"), "video/mp4")})
    assert res.status_code == 201, res.text
    video_id = res.json()["video_id"]

    queued = client.post(f"/api/videos/{video_id}/analysis-jobs?force=true&autostart=false")
    assert queued.status_code == 202, queued.text
    job_id = queued.json()["id"]

    stream_script = tmp_path / "slow_job_stream.py"
    stream_script.write_text(
        (
            "import struct, sys, time\n"
            "chunk = struct.pack('<16000h', *([12000] * 16000))\n"
            "for _ in range(100):\n"
            "    sys.stdout.buffer.write(chunk)\n"
            "    sys.stdout.buffer.flush()\n"
            "    time.sleep(0.08)\n"
        ),
        encoding="utf-8",
    )

    real_popen = subprocess.Popen
    spawned: list[subprocess.Popen[bytes]] = []
    started = threading.Event()

    def redirected_popen(_cmd: list[str], **kwargs: Any):
        proc = real_popen([_CHILD_PYTHON, str(stream_script)], **kwargs)
        spawned.append(proc)
        started.set()
        return proc

    monkeypatch.undo()
    monkeypatch.setattr(analysis_mod.shutil, "which", lambda _name: "ffmpeg")
    monkeypatch.setattr(analysis_mod.subprocess, "Popen", redirected_popen)
    monkeypatch.setattr(analysis_mod, "_silero_vad_segments", lambda *_a, **_k: [])
    monkeypatch.setattr(analysis_mod, "_AUDIO_CANCEL_CHECK_INTERVAL_SECONDS", 0.05)

    def cancel_after_start() -> None:
        assert started.wait(timeout=5.0)
        time.sleep(0.15)
        analysis_mod.cancel_analysis_job(job_id)

    canceller = threading.Thread(target=cancel_after_start, daemon=True)
    canceller.start()
    t0 = time.monotonic()
    result = analysis_mod.run_analysis_job(job_id)
    elapsed = time.monotonic() - t0
    canceller.join(timeout=5.0)

    assert result.status == "cancelled"
    assert elapsed < 3.0
    assert len(spawned) == 1
    assert spawned[0].poll() is not None


def test_run_analysis_job_does_not_cache_empty_failed_decode(
    client,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("app.api.videos.has_ffmpeg", lambda: True)
    monkeypatch.setattr("app.api.videos.has_ffprobe", lambda: True)
    monkeypatch.setattr(
        "app.api.videos.probe_file",
        lambda _p: ProbedMetadata(duration_seconds=10.0, fps=30.0, width=640, height=360, codec="h264"),
    )
    monkeypatch.setattr("app.api.videos.generate_thumbnails", lambda *a, **k: [])
    monkeypatch.setattr(analysis_mod, "_silero_vad_segments", lambda *_a, **_k: [])

    calls = 0

    def flaky_audio_windows(*_a, **_k):
        nonlocal calls
        calls += 1
        if calls == 1:
            return []  # Transient decode failure during VAD must not be cached
        return [AudioWindow(0.0, 5.0, 0.004), AudioWindow(5.0, 10.0, 0.08)]

    monkeypatch.setattr(analysis_mod, "_audio_windows", flaky_audio_windows)

    res = client.post("/api/videos", files={"file": ("vod.mp4", io.BytesIO(b"fake-video"), "video/mp4")})
    assert res.status_code == 201, res.text
    video_id = res.json()["video_id"]

    assert calls == 2
    timeline = client.get(f"/api/videos/{video_id}/timeline").json()
    assert timeline["job"]["status"] == "complete"
    assert any(
        event["evidence"]["context"]["signals"].get("audio_available") is True
        for event in timeline["activity_events"]
    )


def test_run_analysis_job_decodes_audio_only_once_on_energy_vad_path(
    client,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("app.api.videos.has_ffmpeg", lambda: True)
    monkeypatch.setattr("app.api.videos.has_ffprobe", lambda: True)
    monkeypatch.setattr(
        "app.api.videos.probe_file",
        lambda _p: ProbedMetadata(duration_seconds=20.0, fps=30.0, width=1280, height=720, codec="h264"),
    )
    monkeypatch.setattr("app.api.videos.generate_thumbnails", lambda *a, **k: [])
    monkeypatch.setattr(analysis_mod, "_silero_vad_segments", lambda *_a, **_k: [])

    audio_calls = 0

    def fake_audio_windows(*_a, **_k):
        nonlocal audio_calls
        audio_calls += 1
        return [
            AudioWindow(0.0, 5.0, 0.002),
            AudioWindow(5.0, 10.0, 0.025),
            AudioWindow(10.0, 15.0, 0.04),
            AudioWindow(15.0, 20.0, 0.14),
        ]

    monkeypatch.setattr(analysis_mod, "_audio_windows", fake_audio_windows)

    res = client.post("/api/videos", files={"file": ("vod.mp4", io.BytesIO(b"fake-video"), "video/mp4")})
    assert res.status_code == 201, res.text
    video_id = res.json()["video_id"]

    # Initial auto-analysis during upload must decode audio once, not twice.
    assert audio_calls == 1

    audio_calls = 0
    timeline = ensure_auto_analysis(video_id, force=True, profile="balanced")
    assert audio_calls == 1
    assert timeline.job.status == "complete"
    vad_segments = list_vad_segments(timeline.job.id)
    assert len(vad_segments) >= 1
    labels = {event.label for event in timeline.activity_events}
    assert {"focused", "talking", "yelling/frustrated"}.issubset(labels)


def test_sweep_line_fusion_matches_bruteforce_on_edge_cases(monkeypatch: pytest.MonkeyPatch) -> None:
    """Unsorted cues, overlapping windows, long spans, tie-breaks, and boundary points."""
    audio_windows = [
        AudioWindow(10.0, 15.0, 0.12),
        AudioWindow(0.0, 5.0, 0.004),
        AudioWindow(2.0, 7.0, 0.045),  # overlaps [0, 5) and [5, 10)
        AudioWindow(5.0, 10.0, 0.08),
        AudioWindow(15.0, 20.0, 0.05),
    ]
    vad_segments = [
        VadInterval(start_seconds=0.0, end_seconds=20.0, speech_probability=0.5, source="long_span", evidence={}),
        # Two equal-overlap segments in [10, 15) to verify tie-breaking preserves original order
        VadInterval(start_seconds=10.0, end_seconds=13.0, speech_probability=0.9, source="first_tie", evidence={}),
        VadInterval(start_seconds=12.0, end_seconds=15.0, speech_probability=0.9, source="second_tie", evidence={}),
        # Touching boundary only (end == 5.0): must NOT match [5, 10)
        VadInterval(start_seconds=3.0, end_seconds=5.0, speech_probability=0.8, source="touch_only", evidence={}),
    ]
    expression_features = [
        ExpressionSample(
            time_seconds=15.0,  # exact start of [15, 20) -> included in [15, 20), excluded from [10, 15)
            bbox=None,
            face_visible=True,
            mouth_open=0.6,
            smile=0.7,
            brow_raise=0.1,
            squint=0.1,
            head_pose=None,
            confidence=0.8,
            evidence={},
        ),
        ExpressionSample(
            time_seconds=5.0,  # included in [2, 7) and [5, 10), excluded from [0, 5)
            bbox=None,
            face_visible=True,
            mouth_open=0.5,
            smile=0.8,
            brow_raise=0.1,
            squint=0.1,
            head_pose=None,
            confidence=0.8,
            evidence={},
        ),
        ExpressionSample(
            time_seconds=0.0,
            bbox=None,
            face_visible=False,
            mouth_open=None,
            smile=None,
            brow_raise=None,
            squint=None,
            head_pose=None,
            confidence=0.1,
            evidence={},
        ),
    ]
    transcripts = [
        {"start_seconds": 11.0, "end_seconds": 14.0, "text": "SECOND"},
        {"start_seconds": 10.5, "end_seconds": 13.0, "text": "first"},
        {"start_seconds": 0.0, "end_seconds": 20.0, "text": "haha"},
        {"start_seconds": 5.0, "end_seconds": 5.0, "text": "zero-len"},
    ]

    fake_video = {"id": "vid-edge", "local_path": "missing.mp4", "duration_seconds": 20.0}
    fake_profile = {
        "id": "prof-edge",
        "prompt_json": json.dumps({"type": "user_confirmed_roi", "label": "streamer", "confidence": 0.9}),
    }

    monkeypatch.setattr(analysis_mod, "_transcript_segments_for_video", lambda _vid: transcripts)

    actual = _classify_activity(
        fake_video,
        fake_profile,
        window_seconds=5.0,
        transcription_enabled=True,
        vad_segments=vad_segments,
        expression_features=expression_features,
        audio_windows=audio_windows,
    )
    expected = _brute_force_classify_activity(
        audio_windows,
        fake_profile,
        vad_segments,
        expression_features,
        transcripts,
    )
    assert actual == expected


def test_sweep_line_fusion_performs_bounded_linear_cue_reads(monkeypatch: pytest.MonkeyPatch) -> None:
    """1-hour synthetic VOD @ 1s windows must inspect cues in O(V + E + T), not O(W * (V + E + T))."""
    window_count = 3600
    audio_windows = [AudioWindow(float(i), float(i + 1), 0.01 + (i % 5) * 0.03) for i in range(window_count)]
    vad_segments = _CountingSequence(
        [
            VadInterval(float(i * 2), float(i * 2 + 1.5), 0.8, "energy_vad_fallback", {})
            for i in range(window_count // 2)
        ]
    )
    expression_features = _CountingSequence(
        [
            ExpressionSample(
                time_seconds=float(i) + 0.25,
                bbox=None,
                face_visible=(i % 3 != 0),
                mouth_open=0.5 if i % 7 == 0 else 0.1,
                smile=0.7 if i % 7 == 0 else 0.1,
                brow_raise=0.1,
                squint=0.1,
                head_pose=None,
                confidence=0.8,
                evidence={},
            )
            for i in range(window_count)
        ]
    )
    transcripts = _CountingSequence(
        [
            {"start_seconds": float(i * 3), "end_seconds": float(i * 3 + 2.0), "text": "nice play" if i % 2 else "haha!"}
            for i in range(window_count // 3)
        ]
    )

    fake_video = {"id": "vid-1h", "local_path": "missing.mp4", "duration_seconds": float(window_count)}
    fake_profile = {
        "id": "prof-1h",
        "prompt_json": json.dumps({"type": "user_confirmed_roi", "label": "streamer", "confidence": 0.9}),
    }
    monkeypatch.setattr(analysis_mod, "_transcript_segments_for_video", lambda _vid: transcripts)

    events = _classify_activity(
        fake_video,
        fake_profile,
        window_seconds=1.0,
        transcription_enabled=True,
        vad_segments=vad_segments,
        expression_features=expression_features,
        audio_windows=audio_windows,
    )
    assert events
    # Sweep-line reads each cue container once during indexing; quadratic baseline would read ~23.76M times.
    assert vad_segments.reads == len(vad_segments)
    assert expression_features.reads == len(expression_features)
    assert transcripts.reads == len(transcripts)


def test_match_segments_indexed_matches_bruteforce_on_random_and_tie_traces() -> None:
    rng = random.Random(1234)
    for _trial in range(10):
        truth = []
        pred = []
        for _ in range(40):
            s = round(rng.uniform(0.0, 200.0), 2)
            e = round(s + rng.uniform(0.5, 18.0), 2)
            truth.append({"label": "talking", "start_seconds": s, "end_seconds": e, "confidence": 1.0})
        # Include exact duplicate truth spans to test lowest-index tie-breaking
        truth.append({"label": "talking", "start_seconds": 50.0, "end_seconds": 60.0, "confidence": 1.0})
        truth.append({"label": "talking", "start_seconds": 50.0, "end_seconds": 60.0, "confidence": 1.0})
        for _ in range(45):
            s = round(rng.uniform(0.0, 200.0), 2)
            e = round(s + rng.uniform(0.5, 18.0), 2)
            pred.append(
                {
                    "label": "talking",
                    "start_seconds": s,
                    "end_seconds": e,
                    "confidence": round(rng.uniform(0.1, 1.0), 2),
                }
            )
        for min_iou in (0.0, 0.1, 0.5):
            actual = eval_mod._match_segments(truth, pred, min_iou=min_iou)
            expected = _brute_force_match_segments(truth, pred, min_iou=min_iou)
            assert actual == expected


def _evaluation_event(start: float, end: float, confidence: float = 1.0) -> dict[str, Any]:
    return {"label": "talking", "start_seconds": start, "end_seconds": end, "confidence": confidence}


def test_invalid_boundaries_cannot_hide_other_matches() -> None:
    for bad in (math.nan, math.inf, -math.inf):
        for field in ("start_seconds", "end_seconds", "confidence"):
            for side in ("truth", "pred"):
                truth = [_evaluation_event(0, 10), _evaluation_event(20, 30), _evaluation_event(0, 10)]
                pred = [_evaluation_event(0, 10, 0.8), _evaluation_event(20, 30), _evaluation_event(0, 10, 0.9)]
                rows = truth if side == "truth" else pred
                rows[0][field] = bad
                matches, errors = eval_mod._match_segments(truth, pred)
                pairs, expected = _brute_force_match_segments(truth, pred)
                assert [(id(a), id(b)) for a, b in matches] == [(id(a), id(b)) for a, b in pairs]
                assert json.dumps(errors) == json.dumps(expected)


def test_iou_keeps_original_operand_order() -> None:
    from itertools import product

    values = (-math.inf, -10.0, -0.0, 0.0, 0.1, 10.0, math.inf, math.nan)
    for a0, a1, b0, b1 in product(values, repeat=4):
        overlap = max(0.0, min(a1, b1) - max(a0, b0))
        union = max(a1, b1) - min(a0, b0)
        expected = 0.0 if union <= 0 else overlap / union
        result = eval_mod._iou_seconds(_evaluation_event(a0, a1), _evaluation_event(b0, b1))
        assert result == expected or (math.isnan(expected) and math.isnan(result))


def test_matcher_tie_across_pivot_keeps_original_order_at_exact_threshold() -> None:
    truth = [_evaluation_event(2, 6), _evaluation_event(0, 4), _evaluation_event(2, 6)]
    pred = [_evaluation_event(1, 5, 0.5), _evaluation_event(1, 5), _evaluation_event(1, 5)]
    matches, _ = eval_mod._match_segments(truth, pred, min_iou=3 / 5)
    assert [id(a) for a, _ in matches] == list(map(id, truth))
    assert [id(b) for _, b in matches] == [id(pred[1]), id(pred[2]), id(pred[0])]
    assert eval_mod._match_segments(truth, pred, min_iou=math.nextafter(3 / 5, 1)) == ([], [])


def test_spanning_and_repeated_matches_have_bounded_work(monkeypatch: pytest.MonkeyPatch) -> None:
    count = 1_000
    score = eval_mod._iou_seconds
    checks = 0

    def counted(a: dict[str, Any], b: dict[str, Any]) -> float:
        nonlocal checks
        checks += 1
        return score(a, b)

    monkeypatch.setattr(eval_mod, "_iou_seconds", counted)
    truth = [_evaluation_event(-10, count * 3)]
    truth.extend(_evaluation_event(i * 3, i * 3 + 2) for i in range(count))
    pred = [_evaluation_event(i * 3 + 0.1, i * 3 + 2.1, i % 11) for i in range(count)]
    pairs, _ = eval_mod._match_segments(truth, pred)
    assert len(pairs) == count
    assert all(item is not truth[0] for item, _ in pairs)
    assert checks <= 2 * count

    checks = 0
    truth = [_evaluation_event(0, 10) for _ in range(count)]
    pred = [_evaluation_event(1, 11) for _ in range(count + 25)]
    pairs, _ = eval_mod._match_segments(truth, pred)
    assert [id(item) for item, _ in pairs] == list(map(id, truth))
    assert checks == count


def test_match_segments_performs_bounded_iou_checks_on_long_trace(monkeypatch: pytest.MonkeyPatch) -> None:
    segment_count = 1000
    truth = [
        {"label": "talking", "start_seconds": float(i * 10), "end_seconds": float(i * 10 + 6), "confidence": 1.0}
        for i in range(segment_count)
    ]
    pred = [
        {
            "label": "talking",
            "start_seconds": float(i * 10 + 0.5),
            "end_seconds": float(i * 10 + 5.5),
            "confidence": round(0.5 + (i % 20) * 0.02, 3),
        }
        for i in range(segment_count)
    ]

    orig_iou = eval_mod._iou_seconds
    iou_calls = 0

    def counted_iou(a: dict[str, Any], b: dict[str, Any]) -> float:
        nonlocal iou_calls
        iou_calls += 1
        return orig_iou(a, b)

    monkeypatch.setattr(eval_mod, "_iou_seconds", counted_iou)
    matches, errors = eval_mod._match_segments(truth, pred, min_iou=0.5)
    assert len(matches) == segment_count
    assert len(errors) == segment_count * 2
    # Indexed search checks only overlapping candidates (1,000 calls vs 500,500 quadratic baseline).
    assert iou_calls <= segment_count * 2


def test_face_clusters_incremental_centroid_matches_reference() -> None:
    rng = random.Random(99)
    centers = [(120, 90), (1050, 80), (1080, 580), (500, 320)]
    detections = [
        {
            "time_seconds": float(i),
            "x": centers[i % len(centers)][0] + rng.randint(-20, 20),
            "y": centers[i % len(centers)][1] + rng.randint(-20, 20),
            "width": 72,
            "height": 72,
            "frame_width": 1280,
            "frame_height": 720,
        }
        for i in range(120)
    ]

    # Naive reference
    ref_clusters: list[list[dict[str, Any]]] = []
    for det in detections:
        cx = (det["x"] + det["width"] / 2.0) / max(1, det["frame_width"])
        cy = (det["y"] + det["height"] / 2.0) / max(1, det["frame_height"])
        matched = None
        for cluster in ref_clusters:
            ax = sum((d["x"] + d["width"] / 2.0) / max(1, d["frame_width"]) for d in cluster) / len(cluster)
            ay = sum((d["y"] + d["height"] / 2.0) / max(1, d["frame_height"]) for d in cluster) / len(cluster)
            if abs(cx - ax) <= 0.18 and abs(cy - ay) <= 0.18:
                matched = cluster
                break
        if matched is None:
            ref_clusters.append([det])
        else:
            matched.append(det)
    ref_clusters.sort(
        key=lambda c: (len(c), analysis_mod._cluster_stability(c), sum(d["width"] * d["height"] for d in c) / len(c)),
        reverse=True,
    )

    assert _face_clusters(detections) == ref_clusters


def test_face_clusters_four_face_boundary_matches_compensated_sum() -> None:
    """Boundary regression: Neumaier running sum must match Python 3.12+ sum() at <= 0.18."""
    detections = [
        {"x": 276, "y": 449, "width": 2, "height": 2, "frame_width": 1600, "frame_height": 900, "time_seconds": 0.0},
        {"x": 270, "y": 449, "width": 2, "height": 2, "frame_width": 1600, "frame_height": 900, "time_seconds": 0.0},
        {"x": 270, "y": 449, "width": 2, "height": 2, "frame_width": 1600, "frame_height": 900, "time_seconds": 0.0},
        {"x": 560, "y": 449, "width": 2, "height": 2, "frame_width": 1600, "frame_height": 900, "time_seconds": 0.0},
    ]
    clusters = _face_clusters(detections)
    assert len(clusters) == 2
    assert [len(c) for c in clusters] == [3, 1]
    assert [d["x"] for d in clusters[0]] == [276, 270, 270]
    assert [d["x"] for d in clusters[1]] == [560]


def test_interval_and_point_matchers_handle_empty_inputs() -> None:
    win = [AudioWindow(0.0, 5.0, 0.1)]
    assert _match_overlapping_intervals([], [], get_start=lambda x: x[0], get_end=lambda x: x[1]) == []
    assert _match_overlapping_intervals(win, [], get_start=lambda x: x[0], get_end=lambda x: x[1]) == [[]]
    assert _match_point_samples([], []) == []
    assert _match_point_samples(win, []) == [[]]


def test_run_analysis_job_with_silero_vad_skips_energy_decode(
    client,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("app.api.videos.has_ffmpeg", lambda: True)
    monkeypatch.setattr("app.api.videos.has_ffprobe", lambda: True)
    monkeypatch.setattr(
        "app.api.videos.probe_file",
        lambda _p: ProbedMetadata(duration_seconds=10.0, fps=30.0, width=640, height=360, codec="h264"),
    )
    monkeypatch.setattr("app.api.videos.generate_thumbnails", lambda *a, **k: [])
    monkeypatch.setattr(
        analysis_mod,
        "_silero_vad_segments",
        lambda *_a, **_k: [VadInterval(0.0, 5.0, 0.9, "silero_vad", {})],
    )

    audio_calls = 0

    def fake_audio_windows(*_a, **_k):
        nonlocal audio_calls
        audio_calls += 1
        return [AudioWindow(0.0, 5.0, 0.05), AudioWindow(5.0, 10.0, 0.002)]

    monkeypatch.setattr(analysis_mod, "_audio_windows", fake_audio_windows)

    res = client.post("/api/videos", files={"file": ("vod.mp4", io.BytesIO(b"fake-video"), "video/mp4")})
    assert res.status_code == 201, res.text
    assert audio_calls == 1


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not on PATH")
def test_real_synthetic_mp4_analysis_runs_single_ffmpeg_audio_decode(
    isolated_settings,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """End-to-end check on a tiny locally generated MP4 verifying single-pass ffmpeg decode."""
    ffmpeg = shutil.which("ffmpeg")
    assert ffmpeg is not None
    mp4 = tmp_path / "tiny_10s.mp4"
    gen = subprocess.run(
        [
            ffmpeg,
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=c=black:s=160x120:r=5:d=10",
            "-f",
            "lavfi",
            "-i",
            "aevalsrc=exprs='if(lt(t,5),0.01*sin(2*PI*300*t),0.45*sin(2*PI*600*t))':s=16000:d=10",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-crf",
            "35",
            "-c:a",
            "aac",
            "-b:a",
            "64k",
            str(mp4),
        ],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert gen.returncode == 0 and mp4.exists(), gen.stderr

    from app.db.database import connection

    with connection(isolated_settings) as conn:
        conn.execute(
            """
            INSERT INTO videos (id, source_type, source_uri, sha256, local_path,
                                duration_seconds, fps, width, height, created_at)
            VALUES ('vid-real-mp4', 'local', 'tiny_10s.mp4', 'sha-real-mp4', ?, 10.0, 5.0, 160, 120, '2026-12-31T00:00:00Z')
            """,
            (str(mp4),),
        )

    orig_popen = analysis_mod.subprocess.Popen
    spawn_count = 0

    def counted_popen(*args: Any, **kwargs: Any):
        nonlocal spawn_count
        spawn_count += 1
        return orig_popen(*args, **kwargs)

    monkeypatch.setattr(analysis_mod.subprocess, "Popen", counted_popen)

    timeline = ensure_auto_analysis("vid-real-mp4", profile="balanced")
    assert timeline.job.status == "complete"
    assert spawn_count == 1
    assert list_vad_segments(timeline.job.id)
    assert timeline.activity_events
