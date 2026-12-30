#!/usr/bin/env python3
"""Send the check-ins that the FAIR Sync EA saves (its input SendFromFile=true) to FAIR.

    fair_sync_sender.py <config.json> [--once]

For an MT5 that forgets "Allow WebRequest for listed URL" each time it closes. The config, readable only by its owner:
    {"url": "https://<your FAIR site>/api/mt5/sync/", "key": "<your sync key>",
     "file": "<MT5 folder>/MQL5/Files/FAIR_Sync/checkin.json"}

Like the EA: it sends at start, when the newest trade changes, and every 15 minutes; after a failure, again in a minute.
The EA saves the file every minute, so an old file means MT5 is closed or offline. Nothing is sent then, and FAIR shows the
account as quiet, as it should. Standard library only. The key is never printed.
"""
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

HEARTBEAT, RETRY, FRESH, POLL = 15 * 60, 60, 180, 10      # seconds


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):                    # the key goes to the configured address only
        return None


def post(url: str, key: str, body: bytes) -> tuple[int, str]:
    req = urllib.request.Request(url, data=body, method="POST", headers={
        "Content-Type": "application/json", "Authorization": f"Bearer {key}", "X-FAIR-Key": key,
        "User-Agent": "FAIR-Sync/1.1"})
    try:
        with urllib.request.build_opener(NoRedirect).open(req, timeout=20) as r:
            return r.status, r.read(2000).decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read(300).decode("utf-8", "replace")
    except OSError as e:                                  # no network, DNS, timeout
        return 0, str(e)


class Sender:
    def __init__(self, cfg: dict, send=post, log=lambda s: print(s, flush=True)):
        self.cfg, self.send, self.log = cfg, send, log
        self.sent = None                                  # the last check-in FAIR answered
        self.next = 0.0                                   # when to send again if nothing changes
        self.failed = None                                # (check-in, when to retry it)
        self.said = ""

    def say(self, msg: str) -> None:                      # one line per change, not one per attempt
        if msg != self.said:
            self.log(msg)
        self.said = msg

    def step(self, now: float) -> None:
        f = Path(self.cfg["file"])
        try:
            age, body = now - f.stat().st_mtime, f.read_bytes()
            json.loads(body)
        except (OSError, ValueError) as e:
            return self.say(f"no check-in to send yet ({type(e).__name__})")
        if age > FRESH:
            return self.say("MT5 has stopped saving check-ins: closed or offline. Waiting.")
        if body == self.sent and now < self.next:
            return
        if self.failed and self.failed[0] == body and now < self.failed[1]:
            return
        status, text = self.send(self.cfg["url"], self.cfg["key"], body)
        if status == 200:
            if body != self.sent or self.failed or self.said:
                self.log(f"synced. {text}")
            self.sent, self.next, self.failed, self.said = body, now + HEARTBEAT, None, ""
            return
        # 401/404 need a fix on FAIR (key, account number): as in the EA, wait for the next heartbeat
        self.failed = (body, now + (HEARTBEAT if status in (401, 404) else RETRY))
        self.say(f"FAIR answered {status}: {text}" if status else f"could not reach FAIR: {text}")


def main() -> None:
    cfg = json.loads(Path(sys.argv[1]).read_text())
    if not cfg["url"].startswith(("https://", "http://127.0.0.1", "http://localhost")):
        sys.exit("the url must be https")
    s = Sender(cfg)
    while True:
        s.step(time.time())
        if "--once" in sys.argv:
            return
        time.sleep(POLL)


if __name__ == "__main__":
    main()
