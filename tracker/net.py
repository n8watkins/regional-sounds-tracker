"""One polite JSON client per site: waits its turn, retries, gives up clearly."""
import http.client
import json
import math
import os
import random
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlencode

# Some sites, Wikipedia above all, answer much faster when a program says how to reach its owner. Nothing about you
# is sent unless you choose to: TRACKER_CONTACT="https://example.org/about-me" python3 track.py
CONTACT = os.environ.get("TRACKER_CONTACT", "").strip()
USER_AGENT = "regional-sounds-tracker/0.1" + (f" ({CONTACT})" if CONTACT else "")


class SourceError(RuntimeError):
    """A site refused, or did not answer after several tries."""


class Patience:
    """Lets a long run survive questions that keep failing, but not a site that is down or mostly broken."""

    def __init__(self, in_a_row=10, share=0.1, minutes=None):
        """minutes: how long all questions together may take, for a site that may let us through only now and then."""
        self.in_a_row, self.share, self.minutes = in_a_row, share, minutes
        self.end = time.monotonic() + 60 * minutes if minutes is not None else math.inf
        self.asked, self.streak, self.failed = 0, 0, []

    def __call__(self, ask):
        """The answer, or None if this question failed and we can live without it."""
        if time.monotonic() > self.end:
            raise SourceError(f"it took longer than {self.minutes} minutes")
        self.asked += 1
        try:
            answer = ask()
            self.streak = 0
            return answer
        except SourceError as err:
            self.streak += 1
            self.failed.append(str(err))
            if self.streak >= self.in_a_row or len(self.failed) > max(20, self.share * self.asked):
                raise
            return None

    def report(self, say):
        if self.failed:
            say(f"  left out {len(self.failed)} of {self.asked} questions that kept failing, the last one: {self.failed[-1][:200]}")


def side_by_side(ask, keys, workers=6):
    """{key: ask(key)}, several at a time. After a failure, what is still in line is not asked any more."""
    keys, pool = list(dict.fromkeys(keys)), ThreadPoolExecutor(workers)
    try:
        return dict(zip(keys, pool.map(ask, keys)))
    finally:
        pool.shutdown(cancel_futures=True)


class Site:
    def __init__(self, base, per_second, inspect=None, tries=6, opener=None, sleep=time.sleep):
        """inspect(body) may return "ok", "retry", "missing" or "refused" for sites that report errors inside a 200."""
        self.base = base.rstrip("/")
        self.gap = self.usual_gap = 1.0 / per_second
        self.inspect = inspect or (lambda body: "ok")
        self.tries = tries
        self.open = opener or (lambda req: urllib.request.urlopen(req, timeout=30))
        self.sleep = sleep
        self.calls = 0
        self._next = 0.0
        self._slowed, self._good = 0.0, 0
        self._lock = threading.Lock()

    def get(self, path, params=None):
        query = "?" + urlencode(params, doseq=True) if params else ""
        return self._call(urllib.request.Request(self.base + path + query))

    def post(self, path, body):
        req = urllib.request.Request(self.base + path, data=json.dumps(body).encode(), method="POST")
        req.add_header("Content-Type", "application/json")
        return self._call(req)

    def _wait_turn(self):
        with self._lock:
            now = time.monotonic()
            start = max(now, self._next)
            self._next = start + self.gap
            self.calls += 1
        if start > now:
            self.sleep(start - now)
        return start

    def _too_fast(self, asked):
        """Go slower from here on. Questions sent before the last time we slowed down do not count again."""
        with self._lock:
            if asked >= self._slowed:
                self.gap, self._slowed, self._good = min(10, self.gap * 1.5), time.monotonic(), 0

    def _went_well(self):
        """After a run of good answers, carefully speed up again."""
        with self._lock:
            self._good += 1
            if self._good >= 20 and self.gap > self.usual_gap:
                self.gap, self._good = max(self.usual_gap, self.gap / 1.25), 0

    def _call(self, req):
        req.add_header("User-Agent", USER_AGENT)
        req.add_header("Accept", "application/json")
        problem = "no answer"
        for attempt in range(self.tries):
            asked = self._wait_turn()
            pause = min(30, 1.5 * 2 ** attempt) + random.random()
            try:
                with self.open(req) as res:
                    raw = res.read()
                self._went_well()
                if res.status == 204 or not raw:
                    return None
                body = json.loads(raw)
                state = self.inspect(body)
                if state == "ok":
                    return body
                if state == "missing":
                    return None
                if state == "refused":
                    raise SourceError(f"{req.full_url} refused: {str(body)[:200]}")
                problem = "asked to slow down"
            except urllib.error.HTTPError as err:
                if err.code == 404:
                    return None
                if err.code not in (429, 500, 502, 503, 504):
                    raise SourceError(f"{req.full_url} answered {err.code}") from err
                problem = f"answered {err.code}"
                if err.code == 429:
                    self._too_fast(asked)
                told = (err.headers.get("Retry-After") or err.headers.get("X-RateLimit-Reset-In") or "").strip()
                if told.isdigit():
                    pause = min(120, int(told) + 1)
            except (OSError, http.client.HTTPException, ValueError) as err:  # no connection, cut off, or not JSON
                if "403" in str(err):  # a network policy said no; asking again will not help
                    raise SourceError(f"{req.full_url}: {err}") from err
                problem = f"{type(err).__name__}: {err}"
            if attempt < self.tries - 1:
                self.sleep(pause)
        raise SourceError(f"{req.full_url} failed {self.tries} times ({problem})")
