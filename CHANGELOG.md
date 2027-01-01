# Changelog

Bug fixes are migrated here from `bugs.md` once verified. Features are
migrated from `features.md`. Each entry keeps the original `BUG-<id>` /
`FEAT-<id>` so history can be traced both ways.

The format is loosely [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
with `Verified`, `Added`, `Changed`, `Fixed`, `Removed`, and `Security`
sections under each release/date heading.

---

## Unreleased

### Verified

### Added
- **FEAT-011:** Manage saved clips from the timeline. Download, rename, accept or delete a clip and retry failed exports.
- **FEAT-023:** Mark and preview clip boundaries from the player. Use a selected highlight for a precise trim with no extra footage.
- **FEAT-021:** Download a selected timeline highlight as WebVTT subtitles or a plain transcript using the saved analysis.
- **FEAT-020:** Export selected activity events from saved diagnostics with `scripts/export_highlights.py`. Each cut gets a plain transcript and relative WebVTT subtitles, with source times and IDs in a shared manifest.

### Changed
- **FEAT-017:** Update the cursor and clock independently so playback leaves the timeline and clip fields alone.
- **FEAT-024:** Move declarative routes to React Router 8.5.5 and type-check the editor with TypeScript 7.1.2.
- **FEAT-022:** Timeline downloads fetch only the transcript cues overlapping the displayed highlight. The API rejects stale selections without reading all diagnostics.
- **FEAT-021:** Updated the frontend to React 19.3.1, Vite 8.4.6, the React plugin 6.4.0 and Vitest 5.1.2. Use Node 24.15+ on the 24.x line.

### Fixed
- **BUG-016:** Keep healthy exports running when one times out. Allow a retry after an interrupted export.
- **BUG-019:** Show the timeline state and retry a failed read without forcing reanalysis.
- **BUG-020:** Validate both markers and use the current trim settings for single exports, retries and batches.
- **BUG-021:** Confirm thumbnail deletion, guard overlapping uploads and show drafts left by failed exports.
- **BUG-022:** Explain invalid fields when FastAPI returns a list of validation errors.
- **BUG-038:** Show saved downloads alongside the editor, preserve older clips in batch results and retry a list read separately from export.
- **BUG-037:** Improve timeline contrast, keyboard focus and narrow layouts.
- **BUG-030:** Keep HTTPX2 and pytest 9 in the backend development extra, remove the unused asyncio plugin and document the OpenCV range.
- **BUG-035:** Keep masks and diagnostics usable under deep Windows data folders.
- **BUG-036:** Count each storage directory once and preserve per-video totals when a sibling disappears.
- **BUG-033:** Preserve independent evaluation matches when a fixture contains a non-finite timestamp.
- **BUG-034:** Skip candidates that cannot meet the overlap threshold and preserve the input order of identical events.
- **BUG-028:** Resolve analysis jobs created in the same second consistently. Workers claim the first queued job and the timeline shows the latest one.
- **BUG-032:** Point backend test instructions to the current suite counts in `VERIFICATION.md`.
- **BUG-025:** Vectorized `_pcm16_rms` (`numpy.frombuffer` fast path with zero-dependency `array("h")` + `math.sumprod` fallback), fixed `_audio_windows` subprocess stderr deadlock (`stderr=subprocess.DEVNULL`), added non-zero exit / wait-timeout logging with window counts, and ensured child termination on exception, timeout, and mid-decode cancellation (`backend/app/services/analysis.py`).
- **BUG-031:** Eliminated duplicate full-VOD `ffmpeg` audio decode in `run_analysis_job` (caching only non-empty successful decodes), replaced $O(W \cdot (V + E + T))$ multimodal timeline fusion scans with time-sorted sweep-line matchers, added Neumaier-compensated $O(1)$ running centroids in `_face_clusters` + `executemany` bulk inserts, and indexed `evaluation._match_segments` with `start_seconds`/prefix-max `end_seconds` binary search for bounded-overlap workloads (`backend/app/services/analysis.py`, `backend/app/services/evaluation.py`).

### Removed

### Security
