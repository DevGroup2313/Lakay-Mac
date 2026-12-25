# LAKAY | Copyright (c) 2026 Yannie D. Forest. All rights reserved. NO LICENCE IS GRANTED. See LICENCE.txt.
"""LAKAY_WEB · Lakay's own browser, the desktop program's half (Build 28).

Her words (17 December 2026): "give Lakay its own web browser matching that of Clavis, Ingenium and Phaistos with full and exact
parity but customised and personalised for the Lakay app ... and also wire Clavis's search engine into the app and its browser in the
same way". The page's half is src/js/32-browser.js; this is the program's:

  - The route. Lakay's page keeps its strict policy (no eval, no new Function, nothing fetched). pywebview's own bridge breaks it twice:
    its script builds each call with new Function, and every answer goes back through evaluate_js, which wraps the script in eval; and
    it would hand a call's object to the function as the object's names, not its values (util.js_bridge_call: func(*param)). So the
    page posts each call on the web view's own message channel under the one name "lakay.web" ({fn, args, id}), install() takes that
    name out of pywebview's hands before any window opens, and each answer goes back with run_js, as the clipboard's already do
    (emporium_app.py, _clipboard_mailbox). Every other message goes to pywebview exactly as before.
  - The tabs: the family's tab host (lakay_tabs.py, made by make_lakay_tabs.py from ing_tabs.py), each site in a web view of its own
    inside Lakay's window; a profile for each person at the till, named by a fingerprint of the store and the person, never a name.
  - Clavis, the family's search engine: its own page, carried beside Lakay.html and checked by its size and SHA-256 (clavis.json,
    written by build.py), served by this program on this computer only (127.0.0.1, one file, GET and HEAD) and opened in a tab of its
    own. Clavis keeps its library in that tab's profile, never in Lakay's books, and the books never reach it. Build 30: that tab alone
    is lent Clavis's bridge (lakay_tabs.clavis_js), so that Clavis's Travel opens its fare sites in private tabs; op_hello tells the tabs
    Clavis's address, and the bridge acts on that address only.
  - Build 35: a hand on a shown tab is use of Lakay. While a tab is shown in front of the page and Lakay is the program in front, the
    computer's own count of when its keys or pointer were last used tells the page, at most once every five seconds, so that Lakay's
    idle lock counts reading in a tab as it counts a touch on its own page (use_look).
Calls are taken one at a time, in the order the page sent them, on a thread of their own; none of them waits on the window's thread
while that thread waits on it."""
import hashlib
import json
import os
import queue
import subprocess
import sys
import threading
import time

_S = {"window": None, "host": None, "tabs": None, "log": None, "data": None, "open": None, "page_dir": None, "q": None,
      "clavis": None, "server": None, "lock": threading.Lock(), "installed": False}

# Clavis's address on this computer: always the same port, so Clavis finds its library again (an origin is its port too); the next
# few if another program holds it
CLAVIS_PORTS = (42083, 42084, 42085, 42086, 42087)
CLAVIS_FILE = "clavis.html"


def _log(tag, exc=False):
    f = _S.get("log")
    try:
        if f:
            f("browser: " + tag, sys.exc_info() if exc else None)
    except Exception:
        pass


# ---------------------------------------------------------------- the route from the page
def install(log=None, data_dir=None, open_url=None, page_dir=None):
    """Before webview.start(): pywebview's platforms bind util.js_bridge_call when they are imported (as start() does), so the name
    lakay.web is taken out of its hands here, and every other call reaches it as before. Returns whether the route is in place."""
    _S.update({k: v for k, v in (("log", log), ("data", data_dir), ("open", open_url), ("page_dir", page_dir)) if v is not None})
    if _S["installed"]:
        return True
    try:
        import webview.util as U
        orig = U.js_bridge_call
        if getattr(orig, "_lakay", False):
            _S["installed"] = True
            return True

        def js_bridge_call(window, func_name, param, value_id):
            if func_name == "lakay.web":
                take(window, param)
                return None
            return orig(window, func_name, param, value_id)
        js_bridge_call._lakay = True
        U.js_bridge_call = js_bridge_call
        # a platform already imported keeps its own name for it: it is given the route too
        for name in ("webview.platforms.edgechromium", "webview.platforms.cocoa", "webview.platforms.winforms"):
            mod = sys.modules.get(name)
            if mod is not None and hasattr(mod, "js_bridge_call"):
                mod.js_bridge_call = js_bridge_call
        _S["installed"] = True
        return True
    except Exception:
        _log("the route from the page could not be laid; sites open in the computer's browser", True)
        return False


def attach(window):
    """Lakay's main window: the only one whose page may ask for tabs"""
    _S["window"] = window


def take(window, msg):
    """One call from the page, as the message channel hands it: {"fn": name, "args": [...], "id": n}. Anything else is dropped."""
    if window is None or window is not _S["window"] or not isinstance(msg, dict):
        return
    fn, args, mid = msg.get("fn"), msg.get("args"), msg.get("id")
    if not isinstance(fn, str) or fn not in OPS or not isinstance(args, list) or isinstance(mid, bool) or not isinstance(mid, int):
        return
    with _S["lock"]:
        if _S["q"] is None:
            _S["q"] = queue.Queue()
            threading.Thread(target=_worker, name="lakay-web", daemon=True).start()
    _S["q"].put((fn, args[:6], mid))


def _worker():
    while True:
        fn, args, mid = _S["q"].get()
        ok, val = True, None
        try:
            val = OPS[fn](*args)
        except TypeError:
            ok = False
            _log("a call the page made in a form not known (%s)" % fn)
        except Exception:
            ok = False
            _log("a call the page made did not go through (%s)" % fn, True)
        answer(mid, ok, val)


def answer(mid, ok, val):
    w = _S["window"]
    if w is None:
        return
    try:
        body = json.dumps(val, ensure_ascii=True, default=str)
    except Exception:
        body, ok = "null", False
    try:
        w.run_js("window.Emporium&&Emporium.web&&Emporium.web.answer(%d,%s,%s);void 0" % (int(mid), "true" if ok else "false", body))
    except Exception:
        _log("the page did not hear an answer", True)


# ---------------------------------------------------------------- the tabs
def _tabs():
    if _S["tabs"] is None:
        import lakay_tabs
        d = _S.get("data")
        lakay_tabs.setup("Lakay", 0, log=_S.get("log"), data_dir=d, open_url=_S.get("open"))
        _S["tabs"] = lakay_tabs
    return _S["tabs"]


def _host():
    if _S["host"] is None:
        _S["host"] = _tabs().TabHost(_S["window"], 1)
    return _S["host"]


def set_who(key):
    """A person's sites in a profile of their own: the page closes every tab before it names another person (or none, when Lakay locks)"""
    t = _tabs()
    key = "".join(c for c in str(key or "") if c.isalnum())[:24]
    if key == t.PROFILE.get("who", ""):
        return True
    h = _S["host"]
    if h is not None:
        for tid in list(h.info):
            try:
                h.close(tid, 0)
            except Exception:
                _log("a tab was not closed when the person changed", True)
    t.PROFILE["who"] = key
    return True


def op_hello(o=None):
    o = o if isinstance(o, dict) else {}
    set_who(o.get("who"))
    h = _host()
    out = h.hello()
    if out.get("ok"):
        h.set_theme({"night": bool(o.get("night")), "pages": "auto"})
        c = clavis_url()
        if c:
            out["clavis"] = c
            _tabs().CLAVIS["url"] = c   # Build 30: Clavis's tab alone is lent its bridge (lakay_tabs.clavis_js), on this address only
        use_start()                     # Build 35: from now on, a hand on a shown tab is use of Lakay
    return out


def op_open(url, active=True, private=False):
    return _host().open(str(url or ""), bool(active), True if private else None)


def op_close(tid, next_active=0):
    return _host().close(int(tid or 0), int(next_active or 0))


def op_show(tid):
    return _host().show(int(tid or 0))


def op_go(tid, what):
    return _host().go(int(tid or 0), str(what or ""))


def op_load(tid, url):
    return _host().load(int(tid or 0), str(url or ""))


def op_layout(rect):
    return _host().layout(rect if isinstance(rect, dict) else {})


def op_rest(on):
    return _host().lower(bool(on))


def op_theme(o):
    o = o if isinstance(o, dict) else {}
    return _host().set_theme({"night": bool(o.get("night")), "pages": str(o.get("pages") or "auto")})


def op_clear(o):
    return _host().clear(o if isinstance(o, dict) else {})


def op_find(tid, text="", back=False):
    return _host().find(int(tid or 0), str(text or ""), bool(back))


def op_print(tid):
    return _host().print_page(int(tid or 0))


def op_zoom(tid, how):
    return _host().zoom_page(int(tid or 0), str(how or ""))


def op_solid(o):
    return _host().set_solid(o if isinstance(o, dict) else {})


def op_who(key=""):
    return set_who(key)


def op_folder():
    """the Downloads folder, where the pages' files are kept, shown in the computer's own file window"""
    d = os.path.join(os.path.expanduser("~"), "Downloads")
    if not os.path.isdir(d):
        return False
    try:
        if sys.platform == "win32":
            os.startfile(d)                       # noqa: the computer's own file window
        elif sys.platform == "darwin":
            subprocess.Popen(["open", d])
        else:
            return False
        return True
    except Exception:
        _log("the Downloads folder could not be shown", True)
        return False


def op_outside(url):
    """a page in the computer's own browser (only a page on the web: http or https, never a file, never a script)"""
    url = str(url or "")
    if not _tabs().tab_url_ok(url) or not (url.startswith("https://") or url.startswith("http://")):
        return False
    f = _S.get("open")
    try:
        if f:
            return bool(f(url))
        import webbrowser
        return bool(webbrowser.open(url))
    except Exception:
        _log("a page could not be handed to the computer's browser", True)
        return False


# ---------------------------------------------------------------- Build 40: the desktop alerts of the reminders
# The owner's answer (25 December 2026), "All of D2 to D7", gives Lakay the reminders' snooze and a desktop alert, as Clavis's bell has
# them (Clavis's src/side.js: "Desktop alerts that give one summary while the app is open"). Clavis gives its summary with the web view's
# own notices, which Apple's web view on the Mac does not have at all, so Lakay's program gives it with the computer's own means, and
# only once the person has turned Desktop alerts on in the Alerts panel (the page asks; nothing here acts by itself):
#   - on the Mac, how many reminders wait is the number on Lakay's icon in the Dock (none: no number), and the icon hops once when a
#     reminder comes due while another program is in front (NSDockTile, requestUserAttention: neither asks the Mac for a permission);
#   - on Windows, a notice from Lakay at the corner of the screen (the notification area's own balloon, which Windows 10 and 11 show
#     as a notice), and Lakay's key on the taskbar lights up until Lakay is brought in front (FlashWindowEx), when a reminder comes due
#     while another program is in front.
# The page sends only a count and its own fixed words ("A reminder is due.", "3 reminders wait."): never what a reminder says, so a
# notice on the screen tells nothing of a person's own reminders to whoever stands at the counter.
NSInformationalRequest = 10          # AppKit: the icon hops once (NSCriticalRequest, 0, would hop until Lakay is in front)
FLASHW_TRAY, FLASHW_TIMERNOFG = 0x2, 0xC
_ALERT = {"icon": None, "front": None}


def _platform():
    return sys.platform


def op_alert(o=None):
    """{n: how many reminders wait (0 to 999), due: a reminder has just come due, say: show a notice, title, body: the notice's words}"""
    o = o if isinstance(o, dict) else {}
    try:
        n = int(o.get("n") or 0)
    except (TypeError, ValueError):
        n = 0
    n = max(0, min(n, 999))
    due, say = o.get("due") is True, o.get("say") is True
    title = " ".join(str(o.get("title") or "Lakay").split())[:60] or "Lakay"
    body = " ".join(str(o.get("body") or "").split())[:160] if say else ""
    p = _platform()
    if p == "darwin":
        return _mac_alert(n, due)
    if p == "win32":
        return _win_alert(due, title, body)
    return False


def _mac_alert(n, due):
    from PyObjCTools import AppHelper

    def run():
        try:
            from AppKit import NSApplication
            app = NSApplication.sharedApplication()
            app.dockTile().setBadgeLabel_(str(n) if n > 0 else "")
            if due and not app.isActive():
                app.requestUserAttention_(NSInformationalRequest)
        except Exception:
            _log("the Dock could not be told how many reminders wait", True)
    AppHelper.callAfter(run)
    return True


def _front():
    """whether a window of this program is the one in front (use_readers, Build 35); False where it cannot be read"""
    if _ALERT["front"] is None:
        r = _USE["read"] if _USE["read"] is not None else use_readers()
        _ALERT["front"] = r[1] if r else False
    f = _ALERT["front"]
    try:
        return bool(f()) if f else False
    except Exception:
        return False


def _win_alert(due, title, body):
    w = _S["window"]
    form = getattr(w, "native", None) if w is not None else None
    if form is None:
        return False
    from System import Action
    in_front = _front()

    def run():
        try:
            if body:
                win_notice(form, title, body)
            if due and not in_front:
                win_flash(form)
        except Exception:
            _log("Windows could not be told that a reminder waits", True)
    form.BeginInvoke(Action(run))
    return True


def win_notice(form, title, body):
    """a notice from Lakay at the corner of the screen: the notification area's balloon, with Lakay's own icon; Lakay's small icon there
    shows only while the notice does, and a press on the notice brings Lakay in front"""
    import clr
    clr.AddReference("System.Windows.Forms")
    clr.AddReference("System.Drawing")
    from System.Windows.Forms import NotifyIcon, ToolTipIcon, FormWindowState
    from System.Drawing import Icon
    ni = _ALERT["icon"]
    if ni is None:
        ni = NotifyIcon()
        try:
            ni.Icon = Icon.ExtractAssociatedIcon(sys.executable)
        except Exception:
            ni.Icon = form.Icon
        ni.Text = "Lakay"

        def gone(sender, args):
            ni.Visible = False

        def pressed(sender, args):
            ni.Visible = False
            try:
                if form.WindowState == FormWindowState.Minimized:
                    form.WindowState = FormWindowState.Normal
                form.Activate()
            except Exception:
                pass
        ni.BalloonTipClosed += gone
        ni.BalloonTipClicked += pressed
        _ALERT["icon"] = ni
    ni.Visible = True
    ni.ShowBalloonTip(10000, title, body, getattr(ToolTipIcon, "None"))
    return ni


def win_flash(form):
    """Lakay's key on the taskbar lights up until Lakay is brought in front"""
    import ctypes
    from ctypes import wintypes as w

    class FLASHWINFO(ctypes.Structure):
        _fields_ = [("cbSize", w.UINT), ("hwnd", w.HWND), ("dwFlags", w.DWORD), ("uCount", w.UINT), ("dwTimeout", w.DWORD)]
    u = ctypes.WinDLL("user32")   # a private handle: the program's other calls keep their own types
    u.FlashWindowEx.restype, u.FlashWindowEx.argtypes = w.BOOL, [ctypes.POINTER(FLASHWINFO)]
    fi = FLASHWINFO(ctypes.sizeof(FLASHWINFO), int(form.Handle.ToInt64()), FLASHW_TRAY | FLASHW_TIMERNOFG, 0, 0)
    u.FlashWindowEx(ctypes.byref(fi))
    return True


OPS = {"hello": op_hello, "open": op_open, "close": op_close, "show": op_show, "go": op_go, "load": op_load, "layout": op_layout,
       "rest": op_rest, "theme": op_theme, "clear": op_clear, "find": op_find, "print": op_print, "zoom": op_zoom, "solid": op_solid,
       "who": op_who, "folder": op_folder, "outside": op_outside, "alert": op_alert}


# ---------------------------------------------------------------- Build 35: a hand on a shown tab is use of Lakay
# The owner's answer (24 December 2026), "Count tabs too", to "Should the Windows and Mac programs count reading in a site's tab as use
# too?". A site's tab, and Clavis's, lies over Lakay's page in a web view of its own, so a hand on it never reached the page, and Lakay
# locked itself after the minutes set in Settings while a person was still reading there. Once the page has first opened its tabs
# (op_hello), this program looks every five seconds. While a tab is shown in front of the page (not set aside under a sheet) and Lakay
# is the program in front, it asks the computer how many seconds ago its keys, pointer or touchpad were last used (Windows:
# GetLastInputInfo; the Mac: CGEventSourceSecondsSinceLastEventType); if they were used since its last look, it tells the page with the
# call the iPhone, iPad and Fire apps make (Build 34), and the page counts it as a touch on itself (Emporium.web.touched, which does
# nothing while the books are shut, so it never opens a locked store). Only that length of time is read: never which key, what was
# typed, or where the pointer was; nothing is kept and nothing is sent. No site and no Clavis can make the call: it comes from the
# computer's own count, read by this program, never from a page.
USE_EVERY = 5.0
USED_JS = "(function(){try{var w=window.Emporium&&Emporium.web;if(w&&w.touched)w.touched();}catch(e){}})()"
_USE = {"read": None, "thread": None, "every": USE_EVERY, "noted": False}


def use_readers():
    """This computer's two answers, as functions: how many seconds ago its keys or pointer were last used, and whether a window of this
    program is the one in front. None on a computer that has neither, or where they could not be reached."""
    try:
        if sys.platform == "win32":
            import ctypes
            from ctypes import wintypes as w

            class LASTINPUTINFO(ctypes.Structure):
                _fields_ = [("cbSize", w.UINT), ("dwTime", w.DWORD)]
            u, k = ctypes.WinDLL("user32"), ctypes.WinDLL("kernel32")   # private handles: the program's other calls keep their own types
            u.GetLastInputInfo.restype, u.GetLastInputInfo.argtypes = w.BOOL, [ctypes.POINTER(LASTINPUTINFO)]
            k.GetTickCount.restype, k.GetTickCount.argtypes = w.DWORD, []
            u.GetForegroundWindow.restype, u.GetForegroundWindow.argtypes = w.HWND, []
            u.GetAncestor.restype, u.GetAncestor.argtypes = w.HWND, [w.HWND, w.UINT]
            u.GetWindowThreadProcessId.restype, u.GetWindowThreadProcessId.argtypes = w.DWORD, [w.HWND, ctypes.POINTER(w.DWORD)]
            me = os.getpid()

            def idle():
                li = LASTINPUTINFO(ctypes.sizeof(LASTINPUTINFO), 0)
                if not u.GetLastInputInfo(ctypes.byref(li)):
                    return None
                return ((k.GetTickCount() - li.dwTime) & 0xFFFFFFFF) / 1000.0   # the count of milliseconds turns over every 49.7 days

            def front():
                fg = u.GetForegroundWindow()
                if not fg:
                    return False
                top = u.GetAncestor(fg, 2) or fg   # GA_ROOT: the whole window, never a part of it drawn by a page's own process
                pid = w.DWORD(0)
                u.GetWindowThreadProcessId(top, ctypes.byref(pid))
                return pid.value == me
            return idle, front
        if sys.platform == "darwin":
            import ctypes
            import objc
            from AppKit import NSRunningApplication
            cg = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
            since = cg.CGEventSourceSecondsSinceLastEventType
            since.restype, since.argtypes = ctypes.c_double, [ctypes.c_int32, ctypes.c_uint32]

            def idle():
                return float(since(0, 0xFFFFFFFF))   # kCGEventSourceStateCombinedSessionState, kCGAnyInputEventType: any key, pointer or touchpad

            def front():
                with objc.autorelease_pool():
                    me = NSRunningApplication.currentApplication()   # none for a process that is not an app: never in front
                    return bool(me is not None and me.isActive())
            return idle, front
    except Exception:
        _log("this computer's last use could not be read; a hand on a tab is not counted", True)
    return None


def use_start():
    """The look, begun once, when the page first opens its tabs; never on a computer whose last use cannot be read."""
    if _USE["thread"] is not None:
        return True
    if _USE["read"] is None:
        _USE["read"] = use_readers() or False
    if not _USE["read"]:
        return False
    with _S["lock"]:
        if _USE["thread"] is None:
            _USE["thread"] = threading.Thread(target=_use_loop, name="lakay-use", daemon=True)
            _USE["thread"].start()
    return True


def _use_loop():
    last = time.monotonic()
    while True:
        time.sleep(_USE["every"])
        now = time.monotonic()
        try:
            use_look(now - last)
        except Exception:
            if not _USE["noted"]:
                _USE["noted"] = True
                _log("a look at this computer's last use did not go through (noted once)", True)
        last = now


def use_look(span):
    """One look, span seconds after the one before; whether the page was told. Only while Lakay's window is open, a tab is shown in front
    of its page and not set aside, Lakay is the program in front, and the computer's keys or pointer were used since that look."""
    win, host, read = _S["window"], _S["host"], _USE["read"]
    if win is None or host is None or not read:
        return False
    try:
        if win.events.closing.is_set():
            return False
    except Exception:
        pass
    tid = getattr(host, "active", 0)
    if not tid or tid not in getattr(host, "info", {}) or getattr(host, "lowered", False):
        return False
    idle, front = read
    if not front():
        return False
    s = idle()
    if s is None or not 0 <= s < span:
        return False
    win.run_js(USED_JS)
    return True


# ---------------------------------------------------------------- Clavis, on this computer only
def clavis_checked(page_dir):
    """Clavis's page, as build.py wrote it beside Lakay.html: its bytes, when they are the ones clavis.json names (size and SHA-256)"""
    try:
        meta = json.load(open(os.path.join(page_dir, "clavis.json"), encoding="utf-8"))
        want_size, want_sha = int(meta["size"]), str(meta["sha256"]).lower()
        with open(os.path.join(page_dir, CLAVIS_FILE), "rb") as f:
            data = f.read()
    except Exception:
        return None
    if len(data) != want_size or hashlib.sha256(data).hexdigest() != want_sha:
        _log("Clavis's page is not the one this Lakay was built with; it is not opened")
        return None
    return data


def _handler(data, port):
    from http.server import BaseHTTPRequestHandler

    class H(BaseHTTPRequestHandler):
        server_version = "Lakay"
        sys_version = ""

        def log_message(self, *a):
            pass

        def _send(self, head_only):
            # only this computer's own address as the page asked for it (no other name pointed here), only Clavis's one page
            host = (self.headers.get("Host") or "").strip().lower()
            path = self.path.split("?", 1)[0].split("#", 1)[0]
            if host not in ("127.0.0.1:%d" % port,) or path not in ("/" + CLAVIS_FILE,):
                self.send_response(404)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-cache")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            if not head_only:
                self.wfile.write(data)

        def do_GET(self):
            self._send(False)

        def do_HEAD(self):
            self._send(True)

        def _no(self):
            self.send_response(405)
            self.send_header("Content-Length", "0")
            self.end_headers()
        do_POST = do_PUT = do_DELETE = do_PATCH = do_OPTIONS = _no
    return H


def clavis_url():
    """Clavis's address on this computer, served the first time it is asked for; "" where Lakay carries no Clavis, or not this one"""
    with _S["lock"]:
        if _S["clavis"] is not None:
            return _S["clavis"]
        _S["clavis"] = ""
        d = _S.get("page_dir")
        data = clavis_checked(d) if d else None
        if not data:
            return ""
        from http.server import ThreadingHTTPServer
        for port in CLAVIS_PORTS:
            try:
                srv = ThreadingHTTPServer(("127.0.0.1", port), _handler(data, port))
            except OSError:
                continue
            srv.daemon_threads = True
            threading.Thread(target=srv.serve_forever, name="lakay-clavis", daemon=True).start()
            _S["server"] = srv
            _S["clavis"] = "http://127.0.0.1:%d/%s" % (port, CLAVIS_FILE)
            if port != CLAVIS_PORTS[0]:
                _log("Clavis is served at another port this time (%d); its library from the usual one is not seen" % port)
            return _S["clavis"]
        _log("no port on this computer was free for Clavis")
        return ""
