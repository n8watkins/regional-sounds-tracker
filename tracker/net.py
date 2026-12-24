"""One polite JSON client per site: waits its turn, retries, gives up clearly."""
import http.client
import json
import random
import threading
import time
import urllib.error
import urllib.request
from urllib.parse import urlencode

USER_AGENT = "regional-sounds-tracker/0.1"


class SourceError(RuntimeError):
    """A site refused, or did not answer after several tries."""


class Patience:
    """Lets a long run survive a few questions that keep failing, but not a site that is down."""

    def __init__(self, allowed=20):
        self.allowed, self.failed = allowed, []

    def __call__(self, ask):
        """The answer, or None if this question failed and we can live without it."""
        try:
            return ask()
        except SourceError as err:
            self.failed.append(str(err))
            if len(self.failed) > self.allowed:
                raise
            return None

    def report(self, say):
        if self.failed:
            say(f"  left out {len(self.failed)} questions that kept failing, the last one: {self.failed[-1]}")


class Site:
    def __init__(self, base, per_second, inspect=None, tries=6, opener=None, sleep=time.sleep):
        """inspect(body) may return "ok", "retry" or "missing" for sites that report errors inside a 200."""
        self.base = base.rstrip("/")
        self.gap = 1.0 / per_second
        self.inspect = inspect or (lambda body: "ok")
        self.tries = tries
        self.open = opener or (lambda req: urllib.request.urlopen(req, timeout=30))
        self.sleep = sleep
        self.calls = 0
        self._next = 0.0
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

    def _call(self, req):
        req.add_header("User-Agent", USER_AGENT)
        req.add_header("Accept", "application/json")
        problem = "no answer"
        for attempt in range(self.tries):
            self._wait_turn()
            pause = min(30, 1.5 * 2 ** attempt) + random.random()
            try:
                with self.open(req) as res:
                    raw = res.read()
                    if res.status == 204 or not raw:
                        return None
                    body = json.loads(raw)
                state = self.inspect(body)
                if state == "ok":
                    return body
                if state == "missing":
                    return None
                problem = "asked to slow down"
            except urllib.error.HTTPError as err:
                if err.code == 404:
                    return None
                if err.code not in (429, 500, 502, 503, 504):
                    raise SourceError(f"{req.full_url} answered {err.code}") from err
                problem = f"answered {err.code}"
                if err.code == 429:  # too fast for this site, so go slower from here on
                    self.gap = min(10, self.gap * 1.5)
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
