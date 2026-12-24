"""Run the tracker.

python3 track.py               this week's numbers, then the table
python3 track.py --playlists   take the playlist snapshot again (only works while Deezer is open)
python3 track.py --offline     rebuild the table from what is already saved
python3 track.py --only gqom   just some sounds, saved apart in data/try, to test things
"""
import argparse
import gzip
import json
import time
from datetime import date, datetime, timezone
from pathlib import Path

from tracker import playlists, report, weekly
from tracker.sources import AppleMusic, Deezer, ListenBrainz, MusicBrainz, Wikipedia

HERE = Path(__file__).parent


def main():
    args = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    args.add_argument("--playlists", action="store_true")
    args.add_argument("--offline", action="store_true")
    args.add_argument("--only", help="comma separated sound ids")
    args = args.parse_args()

    sounds, data = json.loads((HERE / "sounds.json").read_text())["sounds"], HERE / "data"
    if args.only:
        sounds, data = [s for s in sounds if s["id"] in args.only.split(",")], data / "try"
        if not sounds:
            raise SystemExit("No sound with that id in sounds.json")
    today, started = datetime.now(timezone.utc).date(), time.time()
    snapshot, weeks = data / "playlists.json", data / "weeks"

    if args.playlists or (args.only and not snapshot.exists()):
        cache = playlists.Cache(data / "raw" / "cache.json")
        try:
            raw = playlists.fetch(sounds, today, Deezer(), cache)
        finally:
            cache.save()  # keep what was looked up, even if a site failed halfway
        kept = data / "raw" / f"playlists-{today}.json.gz"
        kept.write_bytes(gzip.compress(json.dumps(raw, ensure_ascii=False).encode()))
        save(snapshot, playlists.match(playlists.measure(raw, sounds), sounds, MusicBrainz(), cache))
        print(f"Playlist snapshot saved after {minutes(started)}")
    if not snapshot.exists():
        raise SystemExit("No playlist snapshot yet: run python3 track.py --playlists first")
    scenes = load(snapshot)

    past = [load(f) for f in sorted(weeks.glob("*.json"))]
    if not args.offline:
        earlier = [w for w in past if w["date"] < today.isoformat()]
        gap = (today - date.fromisoformat(earlier[-1]["date"])).days if earlier else 90
        cache, draft = playlists.Cache(data / "known.json"), playlists.Cache(data / "raw" / f"week-{today}.json")
        sites = ListenBrainz(), MusicBrainz(), Wikipedia(), AppleMusic()
        try:
            week = weekly.read_week(sounds, scenes, earlier, today, *sites, cache, draft, days=max(14, min(90, gap + 7)))
        finally:
            cache.save()
        save(weeks / f"{today}.json", week)
        past = earlier + [week]
        print(f"Finished after {minutes(started)}")
    if not past:
        raise SystemExit("Nothing saved yet: run python3 track.py first")

    result = report.build(scenes, past[-1], sounds, [a for w in past for a in w["arrivals"]])
    for part, rows in result.items():
        save(data / "latest" / f"{part}.json", rows, indent=1)
    show(result)


def load(path):
    return json.loads(path.read_text())


def save(path, content, indent=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(content, ensure_ascii=False, indent=indent) + "\n")


def minutes(started):
    return f"{(time.time() - started) / 60:.0f} minutes"


def show(result):
    cell = lambda v, unit="%": "-" if v is None else f"{v}{unit}"
    print(f"\n{'sound':22}{'growing?':18}{'new names?':17}{'plays':>7}{'readers':>9}{'adds':>7}{'new':>6}{'new, by plays':>15}{'top 5':>7}{'abroad':>8}")
    for r in result["sounds"]:
        print(
            f"{r['name'][:21]:22}{r['growth']:18}{r['room']:17}{cell(r['plays']):>7}{cell(r['readers']):>9}{cell(r['adds']):>7}"
            f"{cell(r['new']):>6}{cell(r['new_plays']):>15}{cell(r['top5']):>7}{r['charts_abroad']:>8}"
        )


if __name__ == "__main__":
    main()
