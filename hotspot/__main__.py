import argparse
import json
import sys
import time
import tomllib
from pathlib import Path

from .adapters import collect, youtube_metadata
from .common import InputError, read_json, write_json, write_text
from .report import markdown
from .workflow import build_review, pick_ranked


ROOT = Path(__file__).resolve().parent.parent


def main():
    parser = argparse.ArgumentParser(description="Prepare sources and review today's video topics")
    parser.add_argument("--config", type=Path, default=ROOT / "config" / "sources.toml")
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("collect", "render"):
        commands.add_parser(name).add_argument("--run-dir", required=True, type=Path)
    pick = commands.add_parser("pick", help="Read one numbered recommendation without modifying the run.")
    pick.add_argument("--run-dir", required=True, type=Path)
    pick.add_argument("--rank", required=True, type=int)
    youtube = commands.add_parser("youtube", help="Optional metadata lookup. Results are only printed to stdout.")
    youtube.add_argument("--query", action="append", required=True)
    args = parser.parse_args()

    try:
        if args.command == "pick":
            review = read_json(args.run_dir / "candidates.json")
            print(json.dumps(pick_ranked(review, args.rank), ensure_ascii=False, indent=2))
            return 0
        config = tomllib.loads(args.config.read_text(encoding="utf-8-sig"))
        if args.command == "youtube":
            if len(args.query) > config["run"]["video_queries_per_event"]:
                raise InputError("Too many YouTube queries for one event")
            print(json.dumps(youtube_metadata(config, args.query), ensure_ascii=False))
            return 0
        run = args.run_dir
        if args.command == "collect":
            signals = collect(config, ROOT / ".cache" / "sources")
            write_json(run / "signals.json", signals)
            print(f"{len(signals['signals'])} signals -> {run / 'signals.json'}")
            return 0

        start = time.monotonic()
        data = read_json(run / "research.json")
        review = build_review(data, config)
        signals_path = run / "signals.json"
        if review["mode"] == "live" and signals_path.is_file():
            signals = read_json(signals_path)
            review["collection"] = {key: signals[key] for key in ("observed_at", "network_requests", "providers")}
        write_json(run / "candidates.json", review)
        write_text(run / "report.md", markdown(review))
        write_json(run / "run-log.json", {"as_of": review["as_of"], "mode": review["mode"],
                                        "collection": review.get("collection"), "stage": "rendered",
                                        "events": len(review["events"]), "topics": len(review["topics"]),
                                        "top": review["top_ids"], "render_ms": round((time.monotonic() - start) * 1000),
                                        "research_calls": data.get("research_calls"), "model_tokens": data.get("model_tokens"),
                                        "model_cost": data.get("model_cost")})
        print(f"{len(review['top_ids'])} topics -> {run / 'report.md'}")
        return 0
    except (InputError, ValueError, OSError, KeyError, TypeError, AttributeError) as error:
        print(f"hotspot: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
