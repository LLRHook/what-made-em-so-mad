from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import Any

from app.core.config import get_settings
from app.core.errors import NotFoundError, ValidationFailedError
from app.core.paths import artifact_path, clip_dir, video_diagnostics_dir, video_dir, video_roi_dir, video_thumbs_dir
from app.db.database import connection
from app.domain.models import CleanupArtifactsRequest, StorageUsageResponse


def storage_usage() -> StorageUsageResponse:
    settings = get_settings()
    videos: list[dict[str, Any]] = []
    with connection() as conn:
        rows = conn.execute(
            """
            SELECT v.id, v.source_uri, v.title, v.created_at,
                   COUNT(c.id) AS clip_count
            FROM videos v
            LEFT JOIN clips c ON c.video_id = v.id
            GROUP BY v.id
            ORDER BY v.created_at DESC
            """
        ).fetchall()
    for row in rows:
        videos.append(
            {
                "id": row["id"],
                "source_uri": row["source_uri"],
                "title": row["title"],
                "created_at": row["created_at"],
                "clip_count": int(row["clip_count"] or 0),
                "bytes": 0,
                "thumbnails_bytes": 0,
            }
        )

    by_video = {os.path.normcase(v["id"]): v for v in videos}
    videos_bytes = _dir_size(settings.videos_dir, by_video)
    clips_bytes = _dir_size(settings.clips_dir)
    database_bytes = _file_size(settings.db_path)
    return StorageUsageResponse(
        data_dir=str(settings.data_dir),
        total_bytes=videos_bytes + clips_bytes + database_bytes,
        videos_bytes=videos_bytes,
        clips_bytes=clips_bytes,
        database_bytes=database_bytes,
        videos=videos,
    )


def cleanup_video_artifacts(video_id: str, body: CleanupArtifactsRequest) -> StorageUsageResponse:
    if not body.thumbnails and not body.clips and not body.diagnostics:
        raise ValidationFailedError("select at least one artifact type to clean up")

    with connection() as conn:
        if conn.execute("SELECT 1 FROM videos WHERE id = ?", (video_id,)).fetchone() is None:
            raise NotFoundError("video")
        clip_rows = conn.execute(
            "SELECT id, status FROM clips WHERE video_id = ?",
            (video_id,),
        ).fetchall()

    if body.thumbnails:
        shutil.rmtree(video_thumbs_dir(video_id), ignore_errors=True)

    if body.diagnostics:
        shutil.rmtree(artifact_path(video_diagnostics_dir(video_id), tree=True), ignore_errors=True)
        shutil.rmtree(artifact_path(video_roi_dir(video_id), tree=True), ignore_errors=True)
        shutil.rmtree(artifact_path(video_dir(video_id) / "masks", tree=True), ignore_errors=True)
        with connection() as conn:
            conn.execute("UPDATE roi_candidates SET preview_path = NULL WHERE video_id = ?", (video_id,))
            conn.execute(
                """
                UPDATE track_segments
                SET artifact_ref = NULL
                WHERE job_id IN (SELECT id FROM analysis_jobs WHERE video_id = ?)
                """,
                (video_id,),
            )

    if body.clips:
        cleaned_clip_ids: list[str] = []
        for clip in clip_rows:
            if body.failed_clips_only and clip["status"] != "failed":
                continue
            shutil.rmtree(clip_dir(clip["id"]), ignore_errors=True)
            cleaned_clip_ids.append(clip["id"])
        if cleaned_clip_ids:
            placeholders = ",".join("?" for _ in cleaned_clip_ids)
            with connection() as conn:
                conn.execute(
                    f"""
                    UPDATE clips
                    SET output_path = NULL,
                        status = CASE WHEN status = 'exported' THEN 'draft' ELSE status END
                    WHERE id IN ({placeholders})
                    """,
                    cleaned_clip_ids,
                )

    return storage_usage()


def _file_size(path: Path) -> int:
    try:
        return path.stat().st_size
    except OSError:
        return 0


def _dir_size(path: Path, by_video: dict[str, dict[str, Any]] | None = None) -> int:
    """Sum regular files once. Uncatalogued files still count toward the root."""
    total = 0
    stack: list[tuple[Path | str, int, dict[str, Any] | None, bool]] = [
        (artifact_path(path, tree=True), 0, None, False)
    ]
    while stack:
        folder, depth, owner, thumbnail = stack.pop()
        try:
            with os.scandir(folder) as entries:
                for item in entries:
                    try:
                        if item.is_dir(follow_symlinks=False):
                            if item.is_junction():
                                continue
                            child = owner
                            if by_video is not None and depth == 0:
                                child = by_video.get(os.path.normcase(item.name))
                            inside_thumbs = thumbnail or (depth == 1 and os.path.normcase(item.name) == "thumbs")
                            stack.append((item.path, depth + 1, child, inside_thumbs))
                        elif item.is_file(follow_symlinks=False):
                            size = item.stat(follow_symlinks=False).st_size
                            total += size
                            if owner is not None:
                                owner["bytes"] += size
                                if thumbnail:
                                    owner["thumbnails_bytes"] += size
                    except OSError:
                        # A worker may move or remove an artifact during the scan.
                        continue
        except OSError:
            continue
    return total
