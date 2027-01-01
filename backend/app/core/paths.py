from __future__ import annotations

import os
from pathlib import Path

from app.core.config import get_settings


def _extended_windows_path(absolute: str) -> str:
    if absolute.startswith(("\\\\?\\", "\\\\.\\")):
        return absolute
    if absolute.startswith("\\\\"):
        return "\\\\?\\UNC\\" + absolute[2:]
    return "\\\\?\\" + absolute


def artifact_path(path: Path, *, tree: bool = False) -> Path:
    """Allow deep generated filenames without changing Windows settings.

    Directory walks and cleanup need the extended root even when the root
    itself is short. Preserve familiar paths for ordinary individual files.
    """
    if os.name != "nt":
        return path
    absolute = os.path.abspath(path)
    if not tree and len(absolute.encode("utf-16-le", errors="surrogatepass")) < 2 * 248:
        return path
    return Path(_extended_windows_path(absolute))


def video_dir(video_id: str) -> Path:
    return get_settings().videos_dir / video_id


def video_source_path(video_id: str) -> Path:
    return video_dir(video_id) / "source.mp4"


def video_thumbs_dir(video_id: str) -> Path:
    return video_dir(video_id) / "thumbs"


def video_roi_dir(video_id: str) -> Path:
    return video_dir(video_id) / "roi"


def video_identity_dir(video_id: str) -> Path:
    return video_dir(video_id) / "identity"


def video_masks_dir(video_id: str, job_id: str) -> Path:
    return video_dir(video_id) / "masks" / job_id


def video_diagnostics_dir(video_id: str) -> Path:
    return video_dir(video_id) / "diagnostics"


def clip_dir(clip_id: str) -> Path:
    return get_settings().clips_dir / clip_id


def clip_output_path(clip_id: str) -> Path:
    return clip_dir(clip_id) / "output.mp4"


def ensure_parent(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    return path
