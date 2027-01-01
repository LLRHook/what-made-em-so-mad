"""Read just the cues needed for a local highlight download."""
from __future__ import annotations

from app.core.errors import ValidationFailedError
from app.db.database import connection
from app.domain.models import SelectedCue, SelectedTranscript, TranscriptSelection
from app.services.analysis import ANALYSIS_KIND


def select_transcript(video_id: str, event: TranscriptSelection) -> SelectedTranscript:
    if event.end_seconds <= event.start_seconds:
        raise ValidationFailedError("The highlight must end after it starts.")

    # Match the latest automatic job using the same ordering as the timeline.
    # A single statement keeps the range check and cues in one SQLite snapshot.
    # An empty left join is a silent highlight. No rows means a stale selection.
    with connection() as conn:
        rows = conn.execute(
            """
            SELECT t.start_seconds, t.end_seconds, t.text
            FROM activity_events AS e
            LEFT JOIN transcript_segments AS t
              ON t.video_id = :video
             AND t.start_seconds < e.end_seconds
             AND t.end_seconds > e.start_seconds
            WHERE e.id = :event AND e.job_id = :job
              AND e.start_seconds = :start AND e.end_seconds = :end
              AND e.job_id = (
                SELECT id FROM analysis_jobs
                WHERE video_id = :video AND json_extract(params_json, '$.kind') = :kind
                ORDER BY created_at DESC, rowid DESC LIMIT 1
              )
            ORDER BY t.start_seconds, t.rowid
            """,
            {
                "video": video_id, "kind": ANALYSIS_KIND, "event": event.id, "job": event.job_id,
                "start": event.start_seconds, "end": event.end_seconds,
            },
        )
        cues = []
        matched = False
        for row in rows:
            matched = True
            if row["text"] is not None:
                cues.append(SelectedCue(video_id=video_id, **dict(row)))

    if not matched:
        raise ValidationFailedError("The timeline has changed. Refresh it before downloading.")
    return SelectedTranscript(video_id=video_id, event=event, transcripts=cues)
