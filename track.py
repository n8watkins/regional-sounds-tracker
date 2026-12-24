"""Run the tracker.

python3 track.py               this week's numbers, then the table
python3 track.py --playlists   take the playlist snapshot again (only works while Deezer is open)
python3 track.py --recount     work out the snapshot's numbers again from the raw file in data/raw
python3 track.py --offline     rebuild the table from what is already saved
python3 track.py --only bouyon,shatta   just some sounds, saved apart in data/try, to test things
"""
import argparse
import gzip
import json
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from tracker import playlists, report, weekly
from tracker.sources import AppleMusic, Deezer, ListenBrainz, MusicBrainz, Wikipedia

HERE = Path(__file__).parent


def main():
    args = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    args.add_argument("--playlists", action="store_true")
    args.add_argument("--recount", action="store_true")
    args.add_argument("--offline", action="store_true")
    args.add_argument("--only", help="comma separated sound ids")
    args = args.parse_args()

    chosen, data = load(HERE / "sounds.json"), HERE / "data"
    sounds = chosen["sounds"]
    if args.only:
        sounds, data = [s for s in sounds if s["id"] in args.only.split(",")], data / "try"
        if not sounds:
            raise SystemExit("No sound with that id in sounds.json")
    today, started = datetime.now(timezone.utc).date(), time.time()
    snapshot, weeks = data / "playlists.json", data / "weeks"
    saved = load(snapshot)["sounds"] if snapshot.exists() else {}

    if args.recount or args.playlists or (args.only and any(s["id"] not in saved for s in sounds)):
        cache = playlists.Cache(data / "raw" / "cache.json")
        if args.recount:
            kept = sorted((data / "raw").glob("playlists-*.json.gz"))
            if not kept:
                raise SystemExit("No raw playlist file in data/raw to count again")
            raw = json.loads(gzip.decompress(kept[-1].read_bytes()))
        else:
            opened = playlists.Cache(data / "raw" / "opened.json")
            if opened.data.get("date", "") < (today - timedelta(days=3)).isoformat():
                opened.data = {"date": today.isoformat()}
            taken = opened.data["date"]  # a run that is started again finishes the snapshot it began
            raw = playlists.fetch(sounds, chosen["mainstream"], date.fromisoformat(taken), Deezer(), cache, opened)
            both = raw["sounds"].keys() & saved.keys()
            if 2 * sum(len(raw["sounds"][s]["playlists"]) for s in both) < sum(saved[s]["playlists"] for s in both):
                raise SystemExit("Deezer gave less than half of what it gave last time, so the snapshot you have stays as it is.")
            (data / "raw" / f"playlists-{taken}.json.gz").write_bytes(gzip.compress(json.dumps(raw, ensure_ascii=False).encode()))
        save(snapshot, playlists.match(playlists.measure(raw, sounds), raw, MusicBrainz(), cache))
        print(f"Playlist snapshot saved after {minutes(started)}")
    if not snapshot.exists():
        raise SystemExit("No playlist snapshot yet: run python3 track.py --playlists first")
    scenes = load(snapshot)

    past = [load(f) for f in sorted(weeks.glob("*.json"))]
    if not args.offline:
        earlier = [w for w in past if w["date"] < today.isoformat()]
        complete = [w["date"] for w in earlier if "arrivals" not in w["missing"]]
        gap = (today - date.fromisoformat(complete[-1])).days if complete else 90
        cache, draft = playlists.Cache(data / "known.json"), playlists.Cache(data / "raw" / f"week-{today}.json")
        sites = ListenBrainz(), MusicBrainz(), Wikipedia(), AppleMusic()
        try:
            arrivals = weekly.still_here(earlier, scenes)
            week = weekly.read_week(sounds, scenes, arrivals, today, *sites, cache, draft, days=max(14, min(90, gap + 7)))
        finally:
            cache.save()
        save(weeks / f"{today}.json", week)
        past = earlier + [week]
        print(f"Finished after {minutes(started)}")
        if week["missing"]:
            print(f"Not read this time: {', '.join(week['missing'])}. Started again today, it will only ask for those.")
    if not past:
        raise SystemExit("Nothing saved yet: run python3 track.py first")

    result = report.build(scenes, past[-1], sounds, past[:-1])
    for part, rows in result.items():
        save(data / "latest" / f"{part}.json", rows, indent=1)
    show(result)


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def save(path, content, indent=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(content, ensure_ascii=False, indent=indent) + "\n", encoding="utf-8")


def minutes(started):
    return f"{(time.time() - started) / 60:.0f} minutes"


def show(result):
    cell = lambda v, unit="%": "-" if v is None else f"{v}{unit}"
    print(f"\n{'sound':22}{'growing?':18}{'new names?':17}{'people':>8}{'readers':>9}{'adds':>7}{'new':>6}{'new, by people':>16}{'top 5':>7}{'abroad':>8}")
    for r in result["sounds"]:
        print(
            f"{r['name'][:21]:22}{r['growth']:18}{r['room']:17}{cell(r['listeners']):>8}{cell(r['readers']):>9}{cell(r['adds']):>7}"
            f"{cell(r['new']):>6}{cell(r['new_listeners']):>16}{cell(r['top5']):>7}{cell(r['charts_abroad'], ''):>8}"
        )


if __name__ == "__main__":
    main()
