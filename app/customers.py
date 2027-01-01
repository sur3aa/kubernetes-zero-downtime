"""Customers who never stop and never retry. Prints what happened to them as JSON.

Every request uses a new connection, because a reused one would hide a copy that has gone away.
"""
import json
import sys
import threading
import time
import urllib.error
import urllib.request
from collections import Counter

url, seconds, people = sys.argv[1], float(sys.argv[2]), int(sys.argv[3])
start, seen, lock = time.monotonic(), [], threading.Lock()


def customer(number):
    time.sleep(number / people / 5)
    while time.monotonic() - start < seconds:
        asked = time.monotonic()
        try:
            with urllib.request.urlopen(url, timeout=2) as answer:
                result = "version " + answer.read().decode()
        except urllib.error.HTTPError as e:
            result = f"error {e.code}"
        except Exception as e:
            reason = str(getattr(e, "reason", e)).lower()
            result = "no answer in 2 s" if "timed out" in reason else "refused" if "refused" in reason else "cut off" if "reset" in reason or "closed" in reason else reason
        with lock:
            seen.append((asked - start, result))
        time.sleep(0.05)


threads = [threading.Thread(target=customer, args=(n,)) for n in range(people)]
for t in threads:
    t.start()
for t in threads:
    t.join()
bad = [(when, why) for when, why in seen if not why.startswith("version")]
print(json.dumps({
    "asked": len(seen), "failed": len(bad), "why": Counter(why for _, why in bad),
    "first": round(min(bad)[0], 1) if bad else None, "last": round(max(bad)[0], 1) if bad else None,
    "versions": Counter(why for _, why in seen if why.startswith("version")),
}))
