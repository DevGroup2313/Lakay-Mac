# Copyright (c) 2026 Yannie D. Forest. All rights reserved. NO LICENCE IS GRANTED.
"""t_app_size.py APP KEPT: does the app, as she installs it from the Releases page, open at the size it was left at? (28 December 2026)

The owner's words: Carpe Diem, the Forge and Lakay do "not open to the same window size of the last closed window like the rest of my
apps"; asked how she opens them: "As its own app". The size the app keeps (KEPT, its window.json) is set, the app is opened, and its
window is measured from outside by the Mac's own list of windows (Quartz). It is then asked, through System Events, to take another size,
quit, opened again and measured once more. What the app wrote down is printed. Nothing here is part of the app."""
import json
import os
import plistlib
import subprocess
import sys
import time

APP, KEPT = sys.argv[1], os.path.expanduser(sys.argv[2])
INFO = plistlib.load(open(os.path.join(APP, "Contents", "Info.plist"), "rb"))
NAME = str(INFO.get("CFBundleName") or os.path.basename(APP)[:-4])


def say(*a):
    print(*a, flush=True)


def window():
    import Quartz
    best = None
    for r in Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionOnScreenOnly, Quartz.kCGNullWindowID) or []:
        if str(r.get("kCGWindowOwnerName", "")) != NAME or int(r.get("kCGWindowLayer", 1)) != 0:
            continue
        b = r.get("kCGWindowBounds", {})
        w, h = int(b.get("Width", 0)), int(b.get("Height", 0))
        if w >= 600 and h >= 400 and (best is None or w * h > best[0] * best[1]):
            best = (w, h, int(b.get("X", 0)), int(b.get("Y", 0)))
    return best


def wait_window(t=90):
    end = time.time() + t
    while time.time() < end:
        if window():
            time.sleep(4)
            return window()
        time.sleep(1)
    return None


def run(*a):
    p = subprocess.run(list(a), capture_output=True, text=True)
    return p.returncode, (p.stdout + p.stderr).strip()


def quit_app():
    say("quit:", run("osascript", "-e", 'tell application "%s" to quit' % NAME))
    for _ in range(20):
        if not window():
            break
        time.sleep(1)
    if window():
        say("still open; ended:", run("pkill", "-x", NAME))
        time.sleep(3)


def read():
    try:
        return json.load(open(KEPT))
    except Exception as e:  # noqa: BLE001
        return "none (%r)" % e


def main():
    bad = 0
    say("app:", NAME, INFO.get("CFBundleShortVersionString"), "| keeps its size in", KEPT)
    os.makedirs(os.path.dirname(KEPT), exist_ok=True)
    old = read()
    say("window.json before:", old)
    json.dump(dict(old, w=1151, h=711) if isinstance(old, dict) else {"w": 1151, "h": 711}, open(KEPT, "w"))
    say("open:", run("open", "-n", APP))
    got = wait_window()
    ok = bool(got) and abs(got[0] - 1151) <= 2 and abs(got[1] - 711) <= 2
    bad += not ok
    say(("right" if ok else "WRONG") + ": the app opens at the size kept (1151x711; it opened at %s)" % (got and "%sx%s at %s,%s" % got,))
    code, out = run("osascript", "-e", 'tell application "System Events" to tell process "%s" to set size of front window to {1307, 803}' % NAME)
    say("asked to take 1307x803 through System Events:", code, out[:200])
    time.sleep(3)
    say("now:", window(), "| window.json now:", read())
    quit_app()
    kept = read()
    say("window.json after quitting:", kept)
    if code == 0 and isinstance(kept, dict):
        say("open again:", run("open", "-n", APP))
        got = wait_window()
        ok = bool(got) and abs(got[0] - int(kept["w"])) <= 2 and abs(got[1] - int(kept["h"])) <= 2
        bad += not ok
        say(("right" if ok else "WRONG") + ": the app opens again at the size it was left at (%sx%s; it opened at %s)" % (kept["w"], kept["h"], got and "%sx%s" % got[:2]))
        quit_app()
    d = os.path.dirname(KEPT)
    for f in sorted(os.listdir(d)):
        say("in the app's folder:", f)
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
