"""List and export activity events from a local WMESM diagnostics JSON file."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.services.highlights import export_highlights, read_analysis  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path, help="Saved diagnostics JSON with timeline and transcripts")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--list", action="store_true", help="List event IDs, source times, labels and confidence")
    mode.add_argument("--event", action="append", metavar="ID", help="Export an event (repeat for more)")
    parser.add_argument("--out", type=Path, help="New directory for UTF-8 text, WebVTT and highlights.json")
    args = parser.parse_args()
    if args.list and args.out:
        parser.error("--out is only used with --event")
    if args.event and not args.out:
        parser.error("--event requires --out")

    try:
        analysis = read_analysis(args.bundle)
        if args.list:
            print("ID\tStart (s)\tEnd (s)\tLabel\tConfidence")
            for key, event in analysis.events.items():
                score = event.metadata.get("confidence", "-")
                print(f"{key}\t{event.start}\t{event.end}\t{event.content}\t{score}")
            return

        for item in export_highlights(analysis, args.event, args.out):
            print(f"{item['transcript']} + {item['subtitles']} ({len(item['cues'])} cues)")
    except FileExistsError:
        parser.error("Output already exists. Choose a new directory with --out.")
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    # Keep Unicode event labels readable when the listing is redirected on Windows.
    sys.stdout.reconfigure(encoding="utf-8")
    main()
