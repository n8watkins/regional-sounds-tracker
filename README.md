# regional-sounds-tracker

Compares regional music sounds (amapiano, Brazilian funk, corridos and others) to help an artist, producer or label decide where to put their effort. For each sound it asks two things:

1. **Is it growing?**
2. **Do new names still get in**, or is it already crowded?

It uses only free sources that need no account or key, and Python 3.11 or newer with nothing to install.

## Run it

This week's numbers, then a table of all sounds:

```bash
python3 track.py
```

The playlist snapshot, which the command above builds on. It only works until Deezer closes its data to outside tools in January 2027:

```bash
python3 track.py --playlists
```

What Deezer answered is kept in `data/raw`, which is not part of this repository. Keep a copy of that folder: with it the snapshot can be worked out again after Deezer has closed, for example when a rule or a starting artist changes:

```bash
python3 track.py --recount
```

The tests, which need no internet:

```bash
python3 -m unittest
```

A full run takes an hour or two, because it asks every site slowly. If a site is down, the week is saved without that part. Start it again the same day and it only asks for what is missing.

Wikipedia lets programs through about twenty times faster when they say how to reach their owner. Without that, the readers often stay empty. Nothing about you is sent unless you choose to:

```bash
TRACKER_CONTACT="https://example.org/about" python3 track.py
```

## Add or change a sound

Every sound is an entry in [`sounds.json`](sounds.json):

| Field | What it is |
|---|---|
| `id`, `name`, `home`, `about`, `origin` | what the page shows (`home` holds two-letter country codes) |
| `queries` | what to type into Deezer's playlist search |
| `anchors` | artists known to belong to the sound; a playlist must hold at least two of them to count |
| `not_words` | words in a playlist title that mean it is something else |
| `tempo` | usual BPM range, used to tell half and double time apart |
| `related` | sounds that share artists with this one |
| `started` | the year an artist began, for those who were around long before their first official release |
| `wikipedia` | its Wikipedia article, if it has one |
| `reports` | what the press or a company has said about it, with a source and a date |

Do not list worldwide stars as anchors: any two anchors let a playlist in, so stars let general pop playlists in too. The list `mainstream` at the top of the file holds searches for general hits. Artists who are just as common there are left out of every sound.

## How it decides

**Growing** rests on two separate signs. A sign counts as up or down only when its whole 90% range is on one side of zero. Both up is "growing", one is "maybe growing", one up and one down is "mixed".

| Sign | Source | Compares |
|---|---|---|
| Listeners | ListenBrainz, up to 40 artists per sound | how many people played them in the latest finished months against the year before, next to the other sounds here |
| Readers | the sound's Wikipedia article, in its main languages | the last 13 weeks against the 13 before, next to up to 40 other articles about music styles |

So "growing" means growing faster than the rest. How fast songs are added to playlists is not a sign. We tried it: people add less as a playlist gets older, so young sounds always looked as if they were dying, and the figure jumped from one quarter to the next.

Playlists that share more than 30% of their songs count as one, because many are copies posted under several accounts.

**Room for new names** is the share of recent playlist spots held by artists whose first release came out in the last three years. "Open" means clearly above the middle of all sounds here, "hard to enter" clearly below. Nine months after the playlist snapshot this switches to the share of listeners who go to new artists, which can still be measured. Worked out from the same playlists for half a year and a year earlier, the order of the sounds was much the same (rank correlations 0.8 and 0.7), so this figure is steady.

Apple Music's daily charts show in how many countries abroad a sound has a song in the top 100.

## What it misses

- TikTok, YouTube, Spotify and SoundCloud, where many of these sounds start. None of them offers numbers this tracker may use for free.
- Places where few people use these sites. A quiet result for a sound from Nigeria, Tanzania, India, Indonesia or the Philippines may only mean it cannot be seen from here.
- Chance. With this many sounds, a few will look like they are growing when they are not.
- Who is really new. An older artist under another name, or music made by AI, looks the same as a newcomer.

## What is saved

`data/playlists.json` is the playlist snapshot, `data/weeks/` holds one file per run, and `data/latest/` holds the tables the page reads. Only artists and totals are saved here. Playlists, their makers and the names of listeners are not.
