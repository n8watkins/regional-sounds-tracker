"""Run the tracker.

python3 track.py                     fetch everything, then score it
python3 track.py --only amapiano     just one sound, to try things out
python3 track.py --score-only        score the newest snapshot again, without the internet
"""
import argparse
import gzip
import json
import time
from datetime import datetime, timezone
from pathlib import Path

from tracker import report
from tracker.collect import Cache, collect
from tracker.sources import Deezer, ListenBrainz, MusicBrainz

HERE = Path(__file__).parent
SNAPSHOTS = HERE / "data" / "snapshots"


def main():
    args = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    args.add_argument("--only", help="comma separated sound ids")
    args.add_argument("--score-only", action="store_true")
    args = args.parse_args()

    sounds = json.loads((HERE / "sounds.json").read_text())["sounds"]
    if args.only:
        sounds = [s for s in sounds if s["id"] in args.only.split(",")]
        if not sounds:
            raise SystemExit("No sound with that id in sounds.json")

    if args.score_only:
        newest = max(SNAPSHOTS.glob("*.json.gz"), default=None)
        if not newest:
            raise SystemExit("No snapshot yet: run python3 track.py first")
        snapshot = json.loads(gzip.decompress(newest.read_bytes()))
    else:
        started, today = time.time(), datetime.now(timezone.utc).date()
        cache = Cache(HERE / "data" / "cache.json")
        try:
            snapshot = collect(sounds, today, Deezer(), MusicBrainz(), ListenBrainz(), cache)
        finally:
            cache.save()  # keep what was looked up, even if a site failed halfway
        SNAPSHOTS.mkdir(parents=True, exist_ok=True)
        name = f"{today}{'-' + '-'.join(s['id'] for s in sounds) if args.only else ''}.json.gz"
        (SNAPSHOTS / name).write_bytes(gzip.compress(json.dumps(snapshot, ensure_ascii=False, separators=(",", ":")).encode()))
        print(f"Snapshot saved in {(time.time() - started) / 60:.0f} minutes")

    result = report.build(snapshot, sounds)
    (HERE / "data" / "latest.json").write_text(json.dumps(result, ensure_ascii=False, indent=1))
    show(result)


def show(result):
    cell = lambda v, unit="": "  -  " if v is None else f"{v}{unit}"
    print(f"\n{'sound':22}{'growing?':18}{'new names?':17}{'new %':>7}{'top 5 %':>9}{'plays':>8}{'adds':>7}{'playlists':>11}")
    for r in result["sounds"]:
        print(
            f"{r['name'][:21]:22}{r['growth']:18}{r['room']:17}{cell(r['new']):>7}{cell(r['top5']):>9}"
            f"{cell(r['plays'], '%'):>8}{cell(r['adds'], '%'):>7}{r['playlists']:>11}"
        )


if __name__ == "__main__":
    main()
