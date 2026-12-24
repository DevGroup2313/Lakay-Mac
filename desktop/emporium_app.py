#!/usr/bin/env python3
# EMPORIUM  |  Copyright (c) 2026 Yannie D. Forest. All rights reserved.
# NO LICENCE IS GRANTED. See LICENCE.txt.
"""
Lakay: the desktop program for Windows and Mac.

A thin window around the app. Everything Lakay does lives in the one page,
Lakay.html; this program only opens that page in a window of its own, with
the system's own web view (Microsoft Edge WebView2 on Windows, WebKit on Mac).
Nothing is sent anywhere: the page runs offline, and its sealed books stay in
the web view's storage in the person's own profile.

Made after the Forge's Windows program (the_forge_app.py, build 9s80), which
has been proven on GitHub's computers and on real PCs. Kept from it: one copy
at a time, a log beside the books, the start measured, a clean close
recorded, safe graphics after a bad ending, and the browser as a last resort.
Left out: the Forge's second windows and its JavaScript bridge (see "saving
files" below).
"""

import json
import os
import re
import sys
import subprocess
import shutil
import threading
import time

_START = time.perf_counter()
_START_WALL = time.time()

WINDOW_TITLE = "Lakay"
APP_FILE = "Lakay.html"
DATA_FOLDER = "Emporium"            # %LOCALAPPDATA%\Emporium on Windows: kept from the first builds, so the books
                                    # set up before the name became Lakay open as they were
DEFAULT_WIDTH = 1280
DEFAULT_HEIGHT = 820
MIN_WIDTH = 380
MIN_HEIGHT = 560
DAY_COLOUR = "#F3F2F8"               # the page's own background by day
SINGLE_INSTANCE_NAME = "Local\\Lakay.windows.single"
READY_LIMIT_S = 120
READY_POLL_S = 0.25


def tell_user(text, title="Lakay"):
    """A message the person will see: a native box on Windows (the program has
    no console), the terminal elsewhere."""
    try:
        sys.stderr.write(text if text.endswith("\n") else text + "\n")
    except Exception:
        pass
    if sys.platform.startswith("win"):
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(0, str(text), str(title), 0x40)
        except Exception:
            pass


def open_in_browser(app_html):
    """Last resort: the page is the whole app, so the browser can open it."""
    try:
        import webbrowser
        from pathlib import Path
        webbrowser.open(Path(app_html).as_uri())
        return True
    except Exception:
        return False


def open_link(url):
    """Build 28: a page on the web in the computer's own browser (the browser's "outside"; never a file, never a script)"""
    url = str(url or "")
    if not (url.startswith("https://") or url.startswith("http://")):
        return False
    try:
        import webbrowser
        return bool(webbrowser.open(url))
    except Exception:
        return False


def web_dir():
    """Build 28: the browser's own folder (which profile each person's sites keep), apart from the books' storage"""
    path = os.path.join(data_root(), "web")
    try:
        os.makedirs(path, exist_ok=True)
    except Exception:
        log_problem("web_dir: could not create %r" % path)
    return path


def resource_path(filename):
    base = getattr(sys, "_MEIPASS", None) or os.path.dirname(os.path.abspath(__file__))
    return os.path.join(base, filename)


def find_app_html():
    here = os.path.dirname(os.path.abspath(__file__))
    try:
        here_exe = os.path.dirname(os.path.abspath(sys.executable))
    except Exception:
        here_exe = here
    for path in (resource_path(APP_FILE), os.path.join(here, APP_FILE),
                 os.path.join(here, "..", "app", APP_FILE), os.path.join(here_exe, APP_FILE)):
        if path and os.path.isfile(path):
            return os.path.abspath(path)
    return None


def data_root():
    """The folder that holds the books and the log, in the person's own profile."""
    home = os.path.expanduser("~")
    if sys.platform.startswith("win"):
        base = os.environ.get("LOCALAPPDATA") or os.path.join(home, "AppData", "Local")
    elif sys.platform == "darwin":
        base = os.path.join(home, "Library", "Application Support")
    else:
        base = os.environ.get("XDG_DATA_HOME") or os.path.join(home, ".local", "share")
    return os.path.join(base, DATA_FOLDER)


def storage_dir():
    """The web view's own storage, where the sealed books live.

    pywebview runs in private mode by default, which forgets everything when
    the window closes; private_mode=False with this folder keeps the books.
    """
    path = os.path.join(data_root(), "storage")
    try:
        os.makedirs(path, exist_ok=True)
        return path
    except Exception:
        log_problem("storage_dir: could not create %r" % path)
        return None


def log_path():
    d = data_root()
    try:
        os.makedirs(d, exist_ok=True)
        return os.path.join(d, "emporium.log")
    except Exception:
        return os.path.join(os.path.expanduser("~"), "emporium.log")


def log_problem(tag, exc_info=None):
    import datetime
    import traceback
    try:
        with open(log_path(), "a", encoding="utf-8") as fh:
            fh.write("\n=== %s  %s ===\n" % (datetime.datetime.now().isoformat(timespec="seconds"), tag))
            if exc_info:
                traceback.print_exception(exc_info[0], exc_info[1], exc_info[2], file=fh)
            else:
                traceback.print_exc(file=fh)
    except Exception:
        pass


def log_note(tag):
    import datetime
    try:
        with open(log_path(), "a", encoding="utf-8") as fh:
            fh.write("\n=== %s  %s ===\n" % (datetime.datetime.now().isoformat(timespec="seconds"), tag))
    except Exception:
        pass


def _seconds():
    return time.perf_counter() - _START


# ---------------------------------------------------------------- saving files
# Lakay's page forbids code made from text (its Content Security Policy has
# no 'unsafe-eval'). pywebview builds its JavaScript bridge with new Function
# and reads values back with eval, so the bridge is not offered at all: no
# js_api. The page then saves a file the way it does in a browser, as a
# download, and pywebview answers every download with the Windows "Save as"
# dialog (ALLOW_DOWNLOADS, set in main). The page is never weakened for this.


# ---------------------------------------------------------------- a clean ending
def _session_flag():
    d = storage_dir() or os.path.expanduser("~")
    return os.path.join(d, "emporium_session.flag")


def _begin_session():
    """Mark that a run began; return how many earlier runs never ended cleanly.

    A crash inside the web view's graphics takes the whole program with it,
    with nothing for Python to catch. The mark left behind is how the next
    start knows, and switches safe graphics on for that computer.
    """
    prior = 0
    path = _session_flag()
    try:
        if os.path.isfile(path):
            with open(path, "r", encoding="utf-8") as fh:
                prior = int((fh.read() or "0").strip() or "0") or 1
    except Exception:
        prior = 1
    try:
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(str(prior + 1))
    except Exception:
        log_problem("could not write the session mark")
    return prior


def _end_session():
    try:
        os.remove(_session_flag())
    except Exception:
        pass


def _closing_is_clean():
    """The window is closing on purpose (its close button, Alt+F4, a shutdown)."""
    _end_session()


_loaded_once = []
_shown_once = []


def _page_loaded():
    if not _loaded_once:
        _loaded_once.append(1)
        log_note("start: the page has loaded after %.1f s" % _seconds())


def _window_shown():
    if not _shown_once:
        _shown_once.append(1)
        log_note("start: window shown after %.1f s" % _seconds())


# Asked of the page until it is ready: how far it has loaded, whether its door
# or its rooms are drawn (a door with buttons, or the shell), its background
# colour, and the build it says it is.
# The answer comes back as JSON text, which every web view returns the same
# way (WebKit on the Mac turns a bare array into an object of its own).
_READY_JS = (
    "(function(){var d=document,a=d.getElementById('app'),bg='';"
    "try{bg=getComputedStyle(d.body).backgroundColor;}catch(e){}"
    "return JSON.stringify([d.readyState,a?a.childElementCount:0,!!d.querySelector('#introDoor .intro-card, #lockDoor .ild-card, .shell'),bg,d.title]);})()"
)

_RGB_RE = re.compile(r"rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)")
_HEX_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")


def _colour_file():
    d = storage_dir()
    return os.path.join(d, "emporium_window_colour.txt") if d else None


def _remembered_colour():
    try:
        path = _colour_file()
        if path and os.path.isfile(path):
            with open(path, "r", encoding="utf-8") as fh:
                c = fh.read().strip()
            if _HEX_RE.match(c):
                return c.upper()
    except Exception:
        pass
    return DAY_COLOUR


def _remember_colour(css):
    """Keep the page's background colour, so the next window opens in it."""
    try:
        m = _RGB_RE.search(str(css or ""))
        if not m:
            return
        c = "#%02X%02X%02X" % tuple(int(x) for x in m.groups())
        path = _colour_file()
        if path and c != _remembered_colour():
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(c + "\n")
    except Exception:
        pass


# ---------------------------------------------------------------- the window's size, kept between starts (Build 39)
# The owner's words (24 December 2026): "I also want the app's windows to remember the last size that it was set at on my devices
# and reopen to that same size the same way it is done on Ingenium and Phaistos, please make the fix and apply that same recipe to
# the other apps such as Carpe Diem, the Forge, Lakay, Lares and etc,. because their windows always open up small and I have to
# constantly resize it and it is really tedious and annoying." Ingenium's recipe (ingenium_app.py, _window_file, _window_start
# and _window_keep), carried over; besides it, the size is written whole or not at all, and once more as the window closes.
def _window_file():
    """window.json, in Lakay's own folder, beside the books' storage (as Ingenium keeps it beside its stored session)"""
    try:
        return os.path.join(data_root(), "window.json")
    except Exception:
        return None


def _window_start(webview):
    """The main window's first size: as it was last left; else most of the screen it opens on."""
    try:
        p = _window_file()
        if p and os.path.isfile(p):
            with open(p, encoding="utf-8") as fh:
                o = json.load(fh)
            w, h = int(o.get("w", 0)), int(o.get("h", 0))
            if w >= MIN_WIDTH and h >= MIN_HEIGHT:
                try:  # a size left on a larger display still fits this one
                    sc = webview.screens[0]
                    w, h = min(w, int(sc.width)), min(h, int(sc.height))
                except Exception:
                    pass
                return w, h
    except Exception:
        log_problem("window: the size it was left at could not be read")
    try:
        sc = webview.screens[0]
        return (min(int(sc.width), max(DEFAULT_WIDTH, int(sc.width * 0.86))),
                min(int(sc.height), max(DEFAULT_HEIGHT, int(sc.height * 0.86))))
    except Exception:
        return DEFAULT_WIDTH, DEFAULT_HEIGHT


def _window_keep(window, start=None):
    """Keeps the window's size in window.json, a moment after it last changed.

    The size is kept as it is asked for at the next start. On a Mac the size a window
    reports may take in its title bar, which the size it is opened at does not, so the
    difference seen as it first shows is taken off; else it would grow at every start.
    pywebview reports and takes sizes in the same units (points on a Mac, logical pixels
    on Windows at any display scaling), so a size kept on one start is the size of the next."""
    st = {"t": None, "dw": 0, "dh": 0, "last": None, "lock": threading.Lock()}

    def measure():
        try:
            if not start or not window.events.shown.wait(20):
                return
            time.sleep(0.6)
            dw, dh = int(window.width) - int(start[0]), int(window.height) - int(start[1])
            st["dw"], st["dh"] = (dw if 0 <= dw <= 80 else 0), (dh if 0 <= dh <= 80 else 0)
        except Exception:
            pass
    threading.Thread(target=measure, name="window-measure", daemon=True).start()

    def write(w, h):
        p = _window_file()
        w, h = int(w) - st["dw"], int(h) - st["dh"]
        if not p or w < MIN_WIDTH or h < MIN_HEIGHT:   # a minimised window is never kept
            return
        try:
            os.makedirs(os.path.dirname(p), exist_ok=True)
            tmp = p + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump({"w": w, "h": h}, fh)
            os.replace(tmp, p)
        except Exception:
            log_problem("window: its size could not be kept in %r" % p)

    def save():
        try:
            write(window.width, window.height)
        except Exception:
            pass

    def on_resized(*a, **_k):
        try:
            if len(a) >= 2:
                st["last"] = (int(a[0]), int(a[1]))
        except Exception:
            pass
        with st["lock"]:
            if st["t"]:
                st["t"].cancel()
            st["t"] = threading.Timer(0.8, save)
            st["t"].daemon = True
            st["t"].start()

    def on_closing(*_a, **_k):
        # the size the last resize reported: asking the window for its size here could wait on the thread that is closing it
        with st["lock"]:
            pending = st["t"] is not None and st["t"].is_alive()
            if st["t"]:
                st["t"].cancel()
        if pending and st["last"]:
            try:
                write(*st["last"])
            except Exception:
                pass
    try:
        window.events.resized += on_resized
    except Exception:
        log_problem("window: this web view reports no resizing; its size is not remembered")
    try:
        window.events.closing += on_closing
    except Exception:
        pass


# ---------------------------------------------------------------- the seal on the Mac, whole and without a grey square (Build 39)
# The owner's words (24 December 2026): "the Lakay and Lares logos are shrunken on my 16in Macbook pro's apps list and on its
# desktop and dock, it is smaller and encassed in a light greyish square that I hate. I want that removed and I only want the logo
# to shown with nothing around it or shrinking". macOS 26 sets the icon an app ships with in a grey rounded square and shrinks it,
# unless that icon is Apple's rounded square; Lakay's is the Spiral coin alone (release/icons.py: "the logo alone, with no white
# square around it"). A custom icon, the kind Finder's Get Info sets, macOS shows as it is, whatever its shape. Ingenium's recipe
# (ingenium_app.py: show_seal_in_dock, give_bundle_its_seal and _seal_shortcuts), carried over; Ingenium, Phaistos, Clavis, Carpe
# Diem and the Forge show their seals this way. Nothing changes on Windows or on a Mac older than macOS 26.
SEAL = "emporium.icns"      # the approved drawing of the mark, unchanged (the Mac spec puts it beside the program)


def show_seal_in_dock(picture=SEAL):
    """While the app runs, the Dock shows the picture the app gives it, so the coin is given here, at its full size."""
    if sys.platform != "darwin":
        return
    try:
        pic = resource_path(picture)
        if not os.path.isfile(pic):
            return
        from AppKit import NSApplication, NSImage
        img = NSImage.alloc().initWithContentsOfFile_(pic)
        if img is not None:
            NSApplication.sharedApplication().setApplicationIconImage_(img)
    except Exception:
        log_problem("mac: dock seal", sys.exc_info())


def give_bundle_its_seal(picture=SEAL):
    """On macOS 26 and later the app gives its own bundle the coin as its custom icon, once for each copy of the app (a new build
    arrives without one), after macOS has already let it open. The Desktop, the Applications folder, the list of apps and the
    Dock then show the coin at its full size. Nothing is tried when the app cannot write to its own folder. To undo: Get Info on
    the app, click the small icon at the top, press Delete."""
    if sys.platform != "darwin":
        return
    try:
        if int(os.uname().release.split(".")[0]) < 25:   # Darwin 25 is macOS 26
            return
        bundle = os.path.abspath(sys.executable)
        while bundle and bundle != os.path.dirname(bundle) and not bundle.endswith(".app"):
            bundle = os.path.dirname(bundle)
        if not bundle.endswith(".app") or not os.path.isdir(bundle):
            return
        pic = resource_path(picture)
        if not os.path.isfile(pic):
            return
        from AppKit import NSImage, NSWorkspace
        img = NSImage.alloc().initWithContentsOfFile_(pic)
        if img is None:
            return
        if os.access(bundle, os.W_OK) and not os.path.exists(os.path.join(bundle, "Icon\r")):
            ok = NSWorkspace.sharedWorkspace().setIcon_forFile_options_(img, bundle, 0)
            log_note("mac: the seal was %s as this copy's own icon (%s)" % ("given" if ok else "refused", bundle))
        _seal_shortcuts(bundle, img)
    except Exception:
        log_problem("mac: custom icon", sys.exc_info())


def _seal_shortcuts(bundle, img):
    """The shortcuts to this app on the Desktop (Finder aliases, symbolic links) and copies of it there get the coin as their own
    icon too: a shortcut is a file of its own, which macOS 26 draws with the app's shipped icon in its grey square, while a custom
    icon on the shortcut itself is left as it is. Each one is given the seal once (seal_shortcuts.json, in Lakay's own folder,
    remembers which)."""
    from AppKit import NSWorkspace
    from Foundation import NSURL, NSBundle
    ws = NSWorkspace.sharedWorkspace()
    real = os.path.realpath(bundle)
    try:
        mine = NSBundle.bundleWithPath_(bundle).bundleIdentifier()
    except Exception:
        mine = None
    rec_path = None
    try:
        rec_path = os.path.join(data_root(), "seal_shortcuts.json")
    except Exception:
        rec_path = None
    rec = {}
    try:
        if rec_path and os.path.isfile(rec_path):
            with open(rec_path, encoding="utf-8") as fh:
                rec = json.load(fh) or {}
    except Exception:
        rec = {}
    desk = os.path.expanduser("~/Desktop")
    if not os.path.isdir(desk):
        return
    changed = False
    for name in sorted(os.listdir(desk)):
        p = os.path.join(desk, name)
        try:
            ours = False
            if os.path.islink(p):
                ours = os.path.realpath(p) == real
            elif name.endswith(".app") and os.path.isdir(p):
                ours = os.path.realpath(p) == real
                if not ours and mine:
                    b = NSBundle.bundleWithPath_(p)
                    ours = bool(b is not None and b.bundleIdentifier() == mine)
                if ours and os.path.exists(os.path.join(p, "Icon\r")):
                    continue
            elif os.path.isfile(p):
                url = NSURL.fileURLWithPath_(p)
                res = NSURL.URLByResolvingAliasFileAtURL_options_error_(url, 1 << 8, None)
                to = res[0] if isinstance(res, tuple) else res
                if to is not None and to.path() and os.path.realpath(str(to.path())) != os.path.realpath(p):
                    ours = os.path.realpath(str(to.path())) == real
            if not ours:
                continue
            st = os.lstat(p)
            if rec.get(p) == [st.st_ino, int(st.st_mtime)]:
                continue
            if ws.setIcon_forFile_options_(img, p, 0):
                st = os.lstat(p)
                rec[p] = [st.st_ino, int(st.st_mtime)]
                changed = True
                try:
                    ws.noteFileSystemChanged_(p)
                except Exception:
                    pass
                log_note("mac: the seal was given to the shortcut " + p)
        except Exception:
            log_problem("mac: shortcut icon " + p, sys.exc_info())
    if changed and rec_path:
        try:
            with open(rec_path, "w", encoding="utf-8") as fh:
                json.dump(rec, fh)
        except Exception:
            pass


def _watch_start(window):
    """Write down how long the page took to be ready (its door or its rooms
    drawn). Runs on its own thread and only ever asks the page that question."""
    try:
        limit = time.perf_counter() + READY_LIMIT_S
        last = None
        while time.perf_counter() < limit:
            try:
                if window.events.closing.is_set():
                    log_note("start: the window was closed before the page was ready (%.1f s)" % _seconds())
                    return
            except Exception:
                pass
            state = None
            try:
                if window.events.loaded.is_set():
                    # run_js, not evaluate_js: evaluate_js wraps the script in
                    # eval, which the page's security policy refuses.
                    state = window.run_js(_READY_JS)
                    if isinstance(state, str):
                        state = json.loads(state)
            except Exception:
                state = None
            if isinstance(state, (list, tuple)) and len(state) >= 5:
                last = state
                if state[0] == "complete" and state[2]:
                    log_note("start: page ready in %.1f s (the door or the rooms are drawn)" % _seconds())
                    _remember_colour(state[3])
                    return
            time.sleep(READY_POLL_S)
        log_note("start: page NOT ready after %d s (last answer: %r)" % (READY_LIMIT_S, last))
    except Exception as exc:
        log_note("start: the ready watch stopped (%s)" % (exc,))


# ---------------------------------------------------------------- the clipboard, for the page's right-press panel
# Ingenium's own helpers (R78), carried over: the Windows clipboard through user32, the Mac pasteboard through AppKit
# (pbpaste and pbcopy when AppKit is missing).
def _clipboard_read():
    """R78: the text on the computer's clipboard, for the page's own Paste.
    A web view will not hand the clipboard to the page unless the keyboard is
    used, so the edit panel asks the app instead: AppKit's general pasteboard
    on a Mac (pbpaste if AppKit is missing), the Windows clipboard otherwise."""
    try:
        if sys.platform == "darwin":
            try:
                from AppKit import NSPasteboard, NSPasteboardTypeString
                t = NSPasteboard.generalPasteboard().stringForType_(NSPasteboardTypeString)
                return {"ok": True, "text": str(t) if t is not None else ""}
            except ImportError:
                env = dict(os.environ, LANG="en_US.UTF-8", LC_ALL="en_US.UTF-8")
                r = subprocess.run(["/usr/bin/pbpaste", "-Prefer", "txt"], capture_output=True, timeout=5, env=env)
                return {"ok": True, "text": r.stdout.decode("utf-8", "replace")}
        if sys.platform.startswith("win"):
            return {"ok": True, "text": _win_clipboard_text()}
        for cmd in (["wl-paste", "--no-newline"], ["xclip", "-selection", "clipboard", "-o"], ["xsel", "--clipboard", "--output"]):
            if shutil.which(cmd[0]):
                r = subprocess.run(cmd, capture_output=True, timeout=5)
                return {"ok": True, "text": r.stdout.decode("utf-8", "replace")}
        return {"ok": False, "error": "no clipboard tool on this computer"}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def _clipboard_write(text):
    """R78: puts text on the computer's clipboard (the panel's Copy and Cut)."""
    text = "" if text is None else str(text)
    try:
        if sys.platform == "darwin":
            try:
                from AppKit import NSPasteboard, NSPasteboardTypeString
                pb = NSPasteboard.generalPasteboard()
                pb.clearContents()
                return {"ok": bool(pb.setString_forType_(text, NSPasteboardTypeString))}
            except ImportError:
                env = dict(os.environ, LANG="en_US.UTF-8", LC_ALL="en_US.UTF-8")
                subprocess.run(["/usr/bin/pbcopy"], input=text.encode("utf-8"), timeout=5, env=env, check=True)
                return {"ok": True}
        if sys.platform.startswith("win"):
            _win_clipboard_set(text)
            return {"ok": True}
        for cmd in (["wl-copy"], ["xclip", "-selection", "clipboard"], ["xsel", "--clipboard", "--input"]):
            if shutil.which(cmd[0]):
                subprocess.run(cmd, input=text.encode("utf-8"), timeout=5, check=True)
                return {"ok": True}
        return {"ok": False, "error": "no clipboard tool on this computer"}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def _win_clipboard_api():
    import ctypes
    from ctypes import wintypes
    u = ctypes.WinDLL("user32", use_last_error=True)
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    u.OpenClipboard.argtypes = [wintypes.HWND]
    u.OpenClipboard.restype = wintypes.BOOL
    u.CloseClipboard.restype = wintypes.BOOL
    u.EmptyClipboard.restype = wintypes.BOOL
    u.IsClipboardFormatAvailable.argtypes = [wintypes.UINT]
    u.IsClipboardFormatAvailable.restype = wintypes.BOOL
    u.GetClipboardData.argtypes = [wintypes.UINT]
    u.GetClipboardData.restype = wintypes.HANDLE
    u.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    u.SetClipboardData.restype = wintypes.HANDLE
    k.GlobalLock.argtypes = [wintypes.HGLOBAL]
    k.GlobalLock.restype = wintypes.LPVOID
    k.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    k.GlobalUnlock.restype = wintypes.BOOL
    k.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    k.GlobalAlloc.restype = wintypes.HGLOBAL
    k.GlobalFree.argtypes = [wintypes.HGLOBAL]
    k.GlobalFree.restype = wintypes.HGLOBAL
    return ctypes, u, k


def _win_clipboard_open(u):
    # another program may hold the clipboard for a moment; try for about a second
    for _ in range(20):
        if u.OpenClipboard(None):
            return True
        time.sleep(0.05)
    raise OSError("the clipboard is busy in another program")


def _win_clipboard_text():
    ctypes, u, k = _win_clipboard_api()
    CF_UNICODETEXT = 13
    _win_clipboard_open(u)
    try:
        if not u.IsClipboardFormatAvailable(CF_UNICODETEXT):
            return ""
        h = u.GetClipboardData(CF_UNICODETEXT)
        if not h:
            return ""
        ptr = k.GlobalLock(h)
        if not ptr:
            return ""
        try:
            return ctypes.wstring_at(ptr)
        finally:
            k.GlobalUnlock(h)
    finally:
        u.CloseClipboard()


def _win_clipboard_set(text):
    ctypes, u, k = _win_clipboard_api()
    CF_UNICODETEXT, GMEM_MOVEABLE = 13, 0x0002
    data = ctypes.create_unicode_buffer(text)
    size = ctypes.sizeof(data)
    _win_clipboard_open(u)
    try:
        u.EmptyClipboard()
        h = k.GlobalAlloc(GMEM_MOVEABLE, size)
        if not h:
            raise OSError("no memory for the clipboard")
        ptr = k.GlobalLock(h)
        if not ptr:
            k.GlobalFree(h)
            raise OSError("the clipboard memory could not be locked")
        ctypes.memmove(ptr, data, size)
        k.GlobalUnlock(h)
        if not u.SetClipboardData(CF_UNICODETEXT, h):
            k.GlobalFree(h)
            raise OSError("the clipboard refused the text")
    finally:
        u.CloseClipboard()



# The page cannot call the app directly (its security policy refuses the bridge pywebview would inject), so it leaves
# notes in a mailbox (window.__lakayClip) and this thread reads them a few times a second with run_js, which the policy
# allows, does what they ask, and answers. The page's protections stay as strict as they were.
_CLIP_TAKE_JS = "(function(){window.__lakayDesk=1;var c=window.__lakayClip;return JSON.stringify(c&&c.take?c.take():[]);})()"


def _clipboard_mailbox(window):
    try:
        while True:
            try:
                if window.events.closing.is_set():
                    return
            except Exception:
                pass
            notes = []
            try:
                if window.events.loaded.is_set():
                    got = window.run_js(_CLIP_TAKE_JS)
                    notes = json.loads(got) if isinstance(got, str) else (got or [])
            except Exception:
                notes = []
            for n in notes if isinstance(notes, list) else []:
                try:
                    nid = int(n.get("id"))
                    if n.get("op") == "read":
                        r = _clipboard_read()
                    elif n.get("op") == "write":
                        r = _clipboard_write(str(n.get("text", ""))[:1000000])
                    else:
                        continue
                    ok = bool(r.get("ok"))
                    text = r.get("text", "") if ok else r.get("error", "")
                    window.run_js("window.__lakayClip&&window.__lakayClip.answer(%d,%s,%s)" % (nid, "true" if ok else "false", json.dumps(text)))
                except Exception:
                    log_problem("clipboard note")
            time.sleep(0.15)
    except Exception as exc:
        log_note("clipboard mailbox stopped (%s)" % (exc,))


# ---------------------------------------------------------------- one copy at a time
_single_instance = []


def _another_copy_is_open():
    """True when Lakay is already open in this sign-in. Its window is then
    brought forward and this copy ends. A named mutex (CreateMutexW) tells; it
    disappears with the process that holds it, so a crash never leaves it."""
    if not sys.platform.startswith("win"):
        return False
    try:
        import ctypes
        from ctypes import wintypes
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.argtypes = (ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR)
        kernel32.CreateMutexW.restype = wintypes.HANDLE
        handle = kernel32.CreateMutexW(None, False, SINGLE_INSTANCE_NAME)
        err = ctypes.get_last_error()
        if not handle:
            log_note("single copy: no guard on this PC (error %d); opening as usual" % err)
            return False
        if err == 183:   # ERROR_ALREADY_EXISTS
            try:
                kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
                kernel32.CloseHandle(handle)
            except Exception:
                pass
        else:
            _single_instance.append(handle)
            return False
    except Exception as exc:
        log_note("single copy: no guard on this PC (%s); opening as usual" % (exc,))
        return False
    try:
        if _bring_window_forward():
            log_note("start: already open; brought its window forward")
        else:
            log_note("start: already open, but its window has not appeared yet")
            tell_user("Lakay is still opening.\n\nIts window will appear in a moment.")
    except Exception as exc:
        log_note("start: already open; its window could not be brought forward (%s)" % (exc,))
    return True


def _bring_window_forward(wait_s=30.0):
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.FindWindowExW.argtypes = (wintypes.HWND, wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR)
    user32.FindWindowExW.restype = wintypes.HWND
    user32.GetClassNameW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
    user32.GetClassNameW.restype = ctypes.c_int
    user32.IsIconic.argtypes = (wintypes.HWND,)
    user32.IsIconic.restype = wintypes.BOOL
    user32.ShowWindow.argtypes = (wintypes.HWND, ctypes.c_int)
    user32.ShowWindow.restype = wintypes.BOOL
    user32.SetForegroundWindow.argtypes = (wintypes.HWND,)
    user32.SetForegroundWindow.restype = wintypes.BOOL

    def find():
        after = None
        for _ in range(64):
            hwnd = user32.FindWindowExW(None, after, None, WINDOW_TITLE)
            if not hwnd:
                return None
            name = ctypes.create_unicode_buffer(256)
            user32.GetClassNameW(hwnd, name, 256)
            if name.value.startswith("WindowsForms") or name.value == "#32770":
                return hwnd
            after = hwnd
        return None

    end = time.monotonic() + wait_s
    hwnd = find()
    while not hwnd and time.monotonic() < end:
        time.sleep(0.25)
        hwnd = find()
    if not hwnd:
        return False
    user32.ShowWindow(hwnd, 9 if user32.IsIconic(hwnd) else 5)   # SW_RESTORE or SW_SHOW
    user32.SetForegroundWindow(hwnd)
    return True


# ---------------------------------------------------------------- Windows graphics
WEBVIEW2_CLIENT_KEY = r"Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
SAFE_GRAPHICS_ARGS = "--disable-gpu-compositing --disable-features=CalculateNativeWinOcclusion"


def _webview2_runtime():
    """Where the Edge WebView2 Runtime was found, or "" when it was not
    (Microsoft's documented registry test, then Program Files)."""
    try:
        import winreg
        for root, kind, sub in (
                (winreg.HKEY_LOCAL_MACHINE, "per machine", "SOFTWARE\\WOW6432Node\\" + WEBVIEW2_CLIENT_KEY),
                (winreg.HKEY_CURRENT_USER, "per user", "Software\\" + WEBVIEW2_CLIENT_KEY)):
            try:
                with winreg.OpenKey(root, sub) as key:
                    pv = str(winreg.QueryValueEx(key, "pv")[0] or "").strip()
            except FileNotFoundError:
                continue
            if pv and pv != "0.0.0.0":
                return "version %s (registry, %s)" % (pv, kind)
    except Exception as exc:
        return "assumed present (the registry could not be read: %s)" % (exc,)
    try:
        import glob as _glob
        for _p in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"),
                   r"C:\Program Files (x86)", r"C:\Program Files"):
            if _p:
                hits = _glob.glob(os.path.join(_p, "Microsoft", "EdgeWebView", "Application", "*", "msedgewebview2.exe"))
                if hits:
                    return "found under Program Files (%s)" % hits[0]
    except Exception as exc:
        return "assumed present (%s)" % (exc,)
    return ""


def _safe_graphics_file():
    d = storage_dir() or os.path.expanduser("~")
    return os.path.join(d, "emporium_safe_graphics.txt")


def _prepare_windows_graphics(prior_failures):
    """Full graphics by default. After a run that did not end cleanly, safe
    graphics (no compositing on the graphics chip) are switched on for this
    PC and remembered in a small note; deleting the note tries full graphics
    again. These arguments must be set before the web view is made."""
    if not sys.platform.startswith("win"):
        return
    existing = os.environ.get("WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS", "").strip()
    path = _safe_graphics_file()
    remembered = os.path.isfile(path)
    if not remembered and prior_failures < 1:
        log_note("graphics: full (the graphics chip helps draw the window)")
        return
    if not remembered:
        try:
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("Safe graphics are on for Lakay on this PC, because a run did not end\n"
                         "cleanly. The window is drawn without the graphics chip's help.\n\n"
                         "To try full graphics again: close Lakay, delete this file, and open\n"
                         "Lakay. If its window ever closes by itself again, safe graphics\n"
                         "switch back on by themselves.\n")
        except Exception as exc:
            log_note("graphics: safe graphics could not be remembered (%s)" % (exc,))
    args = (existing + " " + SAFE_GRAPHICS_ARGS).strip()
    os.environ["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"] = args
    log_note("graphics: safe, after a run that did not end cleanly (%s); delete %s to try full graphics" % (args, path))


# ---------------------------------------------------------------- the window
def main():
    if _another_copy_is_open():
        return

    app_html = find_app_html()
    if not app_html:
        tell_user("Lakay could not find its page, Lakay.html.\n\n"
                  "Install Lakay again with its installer from the Releases page.")
        sys.exit(1)

    prior = _begin_session()
    _prepare_windows_graphics(prior)
    log_note("start: locating the window component")
    try:
        import webview
    except BaseException:
        log_problem("import webview failed", sys.exc_info())
        if open_in_browser(app_html):
            _end_session()
            tell_user("Lakay has opened in your browser, because the part that draws its own\n"
                      "window would not start on this computer. Everything works the same there,\n"
                      "offline. Details are in:\n  %s" % log_path())
            return
        tell_user("Lakay could not open. Details are in:\n  %s" % log_path())
        sys.exit(1)

    try:
        webview.settings["ALLOW_DOWNLOADS"] = True
    except Exception:
        pass

    # Build 28: Lakay's own browser and Clavis (lakay_web.py): its route from the page is laid before any window opens; should it
    # fail, Lakay opens as before and pages open in the computer's own browser
    web = None
    try:
        import lakay_web
        if lakay_web.install(log=log_problem, data_dir=web_dir, open_url=open_link, page_dir=os.path.dirname(app_html)):
            web = lakay_web
    except Exception:
        log_problem("browser: not available", sys.exc_info())

    try:
        import platform
        log_note("start: python %s on %s %s | pywebview %s | page %s" % (
            platform.python_version(), platform.system(), platform.release(),
            getattr(webview, "__version__", "unknown"), app_html))
    except Exception:
        pass

    if sys.platform.startswith("win"):
        rt = ""
        try:
            rt = _webview2_runtime()
        except Exception:
            rt = "assumed present"
        if not rt:
            log_note("webview2 runtime: not found")
            if open_in_browser(app_html):
                _end_session()
                tell_user("Lakay has opened in your browser.\n\n"
                          "Its own window needs Microsoft Edge WebView2, a free part of Windows\n"
                          "that is missing on this PC. Once it is installed, Lakay opens in its\n"
                          "own window.\n\n"
                          "Note: the books kept in the browser and the books kept in Lakay's own\n"
                          "window are separate. A sealed backup moves a store from one to the other.")
                return
        else:
            log_note("webview2 runtime: %s" % rt)

    from pathlib import Path
    app_url = Path(app_html).as_uri()
    start_w, start_h = _window_start(webview)   # Build 39: the size it was left at, else most of the screen
    try:
        log_note("window: opens at %dx%d (%s)" % (start_w, start_h, "the size it was left at" if os.path.isfile(_window_file() or "")
                                                    else "no size kept yet: most of the screen"))
    except Exception:
        pass
    try:
        window = webview.create_window(
            WINDOW_TITLE, url=app_url, width=start_w, height=start_h,
            min_size=(MIN_WIDTH, MIN_HEIGHT), background_color=_remembered_colour(),
            confirm_close=False, text_select=True)
    except BaseException:
        log_problem("create_window failed", sys.exc_info())
        if open_in_browser(app_html):
            _end_session()
            tell_user("Lakay could not open its own window on this computer, so it has opened\n"
                      "in your browser instead. Details are in:\n  %s" % log_path())
            return
        sys.exit(1)
    try:
        window.events.closing += _closing_is_clean
    except Exception:
        log_problem("could not watch the window closing")
    _window_keep(window, (start_w, start_h))
    if web is not None:
        try:
            web.attach(window)
        except Exception:
            log_problem("browser: the window was not given to it", sys.exc_info())
    try:
        window.events.loaded += _page_loaded
        window.events.shown += _window_shown
    except Exception:
        pass

    def _hook(exc_type, exc, tb):
        log_problem("uncaught", (exc_type, exc, tb))
    sys.excepthook = _hook
    try:
        threading.excepthook = lambda a: log_problem("uncaught in thread", (a.exc_type, a.exc_value, a.exc_traceback))
    except Exception:
        pass

    # The window is only ever opened WITH lasting storage. A window without it
    # would lose the books when it closes, so if this attempt fails the page
    # opens in the browser instead, which keeps its storage.
    store = storage_dir()
    if not store:
        tell_user("Lakay could not make its folder for the books:\n  %s\n\n"
                  "Nothing was opened, so nothing can be lost." % os.path.join(data_root(), "storage"))
        _end_session()
        sys.exit(1)
    threading.Thread(target=_watch_start, args=(window,), name="start-watch", daemon=True).start()
    threading.Thread(target=_clipboard_mailbox, args=(window,), name="clipboard", daemon=True).start()
    kw = {"debug": False, "private_mode": False, "storage_path": store}
    if sys.platform.startswith("win"):
        kw["gui"] = "edgechromium"
    show_seal_in_dock()      # Build 39: on a Mac, the coin whole in the Dock, and as this copy's own icon on macOS 26
    give_bundle_its_seal()
    try:
        log_note("start attempt: gui=%r storage=%s" % (kw.get("gui"), store))
        webview.start(**kw)
        _end_session()
        return
    except Exception:
        log_problem("webview.start failed", sys.exc_info())
    if open_in_browser(app_html):
        _end_session()
        tell_user("Lakay could not open its own window, so it has opened in your browser.\n"
                  "Details are in:\n  %s" % log_path())


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception:
        log_problem("fatal")
        tell_user("Lakay stopped unexpectedly.\n\nDetails are in:\n  %s" % log_path())
        sys.exit(1)
