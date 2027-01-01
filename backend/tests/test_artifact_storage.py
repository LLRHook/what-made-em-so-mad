"""Only temporary files created by pytest participate in these storage checks."""

from __future__ import annotations

from collections import Counter
import json
import os
from pathlib import Path

from app.core.paths import _extended_windows_path, artifact_path
from app.db.database import connection
from app.domain.models import CleanupArtifactsRequest
from app.services import analysis, storage, videos


def _video(video_id: str) -> None:
    with connection() as db:
        db.execute(
            """INSERT INTO videos(id, source_type, source_uri, sha256, local_path, created_at)
               VALUES (?, 'local', 'synthetic://test', ?, 'source.mp4', '2026-01-01')""",
            (video_id, video_id),
        )


def _put(path: Path, count: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"X" * count)


def test_report_walks_folders_once_and_counts_only_direct_thumb_subtree(isolated_settings, monkeypatch):
    _video("present")
    _video("missing")
    root = isolated_settings.videos_dir
    _put(root / "present" / "thumbs" / "draft" / "frame", 7)
    _put(root / "present" / "source.mp4", 2)
    _put(root / "present" / "work" / "thumbs" / "other", 13)
    _put(root / "unlisted" / "file", 17)
    _put(root / "file", 19)
    _put(isolated_settings.clips_dir / "one" / "output.mp4", 23)
    scans: Counter[str] = Counter()
    scan = os.scandir

    def observed(path):
        scans[os.path.normcase(os.path.normpath(path))] += 1
        return scan(path)

    with monkeypatch.context() as patch:
        patch.setattr(storage.os, "scandir", observed)
        result = storage.storage_usage()

    assert scans and max(scans.values()) == 1
    rows = {v["id"]: v for v in result.videos}
    assert rows["present"]["bytes"] == 22
    assert rows["present"]["thumbnails_bytes"] == 7
    assert rows["missing"]["bytes"] == rows["missing"]["thumbnails_bytes"] == 0
    assert result.videos_bytes == 58
    assert result.clips_bytes == 23
    assert result.total_bytes == 81 + result.database_bytes


def test_vanished_directory_does_not_drop_siblings(isolated_settings, monkeypatch):
    _video("one")
    root = isolated_settings.videos_dir / "one"
    _put(root / "gone" / "preview", 40)
    _put(root / "thumbs" / "ok", 50)
    scan = os.scandir

    def concurrent(path):
        if Path(path).name == "gone":
            raise FileNotFoundError
        return scan(path)

    with monkeypatch.context() as patch:
        patch.setattr(storage.os, "scandir", concurrent)
        result = storage.storage_usage()
    assert result.videos_bytes == result.videos[0]["thumbnails_bytes"] == 50
    assert result.clips_bytes == 0


def test_windows_volume_and_share_paths_are_extended_once():
    for original, expected in [
        (r"C:\files\app", r"\\?\C:\files\app"),
        (r"\\server\share\app", r"\\?\UNC\server\share\app"),
    ]:
        assert _extended_windows_path(original) == expected
        assert _extended_windows_path(expected) == expected
    assert artifact_path(Path("short.txt")) == Path("short.txt")


def test_deep_generated_mask_can_be_read_counted_and_removed(isolated_settings):
    # Exercise deep generated filenames while keeping the database at the fixture root.
    video_id = "v" * 32
    _video(video_id)
    folder = isolated_settings.videos_dir / video_id
    job_id = "j" * max(32, min(230, 270 - len(str(folder))))
    untouched = folder / "source.mp4"
    _put(untouched, 5)

    def make_mask():
        ref = analysis._write_mask_artifact(
            video_id=video_id, job_id=job_id, bbox={"x": 0, "y": 0, "width": 1, "height": 1},
            start_seconds=0, end_seconds=1, state="present", source="fixture",
        )
        assert ref is not None
        path = Path(ref)
        assert len(str(path)) > 260
        assert json.loads(path.read_text(encoding="utf-8"))["job_id"] == job_id
        return path

    first = make_mask()
    assert storage.storage_usage().videos[0]["bytes"] == first.stat().st_size + 5
    remaining = storage.cleanup_video_artifacts(video_id, CleanupArtifactsRequest(diagnostics=True))
    assert remaining.videos_bytes == 5
    assert untouched.read_bytes() == b"XXXXX"
    assert not first.exists()
    second = make_mask()
    videos.delete_video(video_id)
    assert not second.exists()
    assert not folder.exists()
