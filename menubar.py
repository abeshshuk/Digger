"""Digger as a Mac app: starts Digger, shows it in its own window (Dock icon, menu bar icon), and quits it cleanly.

Started by Digger.app. Needs PyObjC (the launcher installs it the first time).
"""
import json
import os
import plistlib
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)


def _native():
    """Apps whose launcher is a script can get started in Intel mode (Rosetta) on Apple silicon Macs. Digger's
    add-ons (numpy, ffmpeg…) are installed for Apple silicon, so switch back before anything loads."""
    if sys.platform != "darwin" or os.environ.get("DIGGER_NATIVE"):
        return
    try:
        translated = subprocess.run(["sysctl", "-n", "sysctl.proc_translated"], capture_output=True,
                                    text=True).stdout.strip() == "1"
    except Exception:
        translated = False
    if translated:
        os.environ["DIGGER_NATIVE"] = "1"
        print("menubar: was running under Rosetta, restarting as Apple silicon", file=sys.stderr, flush=True)
        os.execv("/usr/bin/arch", ["/usr/bin/arch", "-arm64", sys.executable, os.path.abspath(__file__)])


_native()
import paths  # noqa: E402

import objc  # noqa: E402,F401
from AppKit import (NSApplication, NSApplicationActivationPolicyRegular, NSImage, NSMenu, NSMenuItem,  # noqa: E402
                    NSStatusBar, NSVariableStatusItemLength)
from Foundation import NSBundle, NSObject, NSTimer  # noqa: E402
from PyObjCTools import AppHelper  # noqa: E402


def _framework(mod):
    """A PyObjC part (WebKit for Digger's window, MediaPlayer for media keys); installed once if missing."""
    import importlib
    try:
        return importlib.import_module(mod)
    except ImportError:
        pass
    for extra in ([], ["--break-system-packages"]):
        try:
            subprocess.check_call([sys.executable, "-m", "pip", "install", "--user", "--quiet", *extra,
                                   f"pyobjc-framework-{mod}"])
            import site
            site.addsitedir(site.getusersitepackages())
            importlib.invalidate_caches()
            return importlib.import_module(mod)
        except Exception as e:
            print(f"menubar: {mod} install:", e, file=sys.stderr, flush=True)
    return None


WK = _framework("WebKit")
MP = _framework("MediaPlayer") if WK else None
APPDEL = None

if WK:
    class Bridge(NSObject, protocols=[objc.protocolNamed("WKScriptMessageHandler")]):
        """Messages from the page: what's playing, for the Mac's Now Playing and media keys."""
        def userContentController_didReceiveScriptMessage_(self, ucc, msg):
            if APPDEL:
                try:
                    APPDEL.nowPlaying(dict(msg.body()))
                except Exception as e:
                    print("menubar: now playing:", e, file=sys.stderr, flush=True)

PORT = 4790
URL = f"http://localhost:{PORT}"
MAIN = {}          # this Mac is a window onto the main Mac's Digger: {"url", "key"} (set below from prefs)
LOG = paths.data("digger.log")
AGENT = os.path.expanduser("~/Library/LaunchAgents/local.digger.menubar.plist")
APP = os.environ.get("DIGGER_APP", "")           # path of Digger.app, set by its launcher
CHROME = "/Applications/Google Chrome.app"
PREFS_FILE = os.path.expanduser("~/Library/Application Support/Digger/prefs.json")


def prefs():
    try:
        return json.load(open(PREFS_FILE))
    except Exception:
        return {}


def set_pref(k, v):
    p = prefs()
    p[k] = v
    os.makedirs(os.path.dirname(PREFS_FILE), exist_ok=True)
    json.dump(p, open(PREFS_FILE, "w"))


def main_mac():
    """{"url": "http://your-main-mac.local:4790", "key": "…"} when this Mac uses the main Mac's Digger instead of
    running its own (one library, nothing to sync), else {}."""
    m = prefs().get("main_mac") or {}
    return m if m.get("url") and m.get("key") else {}


def use_chrome():
    """Digger in a Chrome app window (faster than the built-in WebKit window) when Chrome is installed."""
    return os.path.isdir(CHROME) and prefs().get("window", "chrome") == "chrome"


def osa(script):
    try:
        return subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=10).stdout.strip()
    except Exception:
        return ""


def installed_app():
    """Digger installed from Chrome as an app (Chrome's "Install Digger"): its own Dock icon and window,
    which macOS brings forward properly, even in full screen. Returns the app's path, or None."""
    import plistlib
    for d in ("~/Applications/Chrome Apps.localized", "~/Applications/Chrome Apps"):
        d = os.path.expanduser(d)
        if not os.path.isdir(d):
            continue
        for name in os.listdir(d):
            if not name.endswith(".app"):
                continue
            try:
                with open(os.path.join(d, name, "Contents", "Info.plist"), "rb") as f:
                    info = plistlib.load(f)
            except Exception:
                continue
            url = str(info.get("CrAppModeShortcutURL") or "")
            if f"localhost:{PORT}" in url or f"127.0.0.1:{PORT}" in url or (not url and name == "Digger.app"):
                return os.path.join(d, name)
    return None


# Chrome windows showing Digger: bring one to the front, or close them all
CHROME_FIND = """
if application "Google Chrome" is running then
  tell application "Google Chrome"
    repeat with w in windows
      try
        if (URL of active tab of w) starts with "%s" then
          %s
        end if
      end try
    end repeat
  end tell
end if
return "none"
"""


def ask(path, data=None, timeout=1.5):
    """Digger's answer; {} if it's running but too old to know this question. Raises if it isn't running."""
    h = {"Content-Type": "application/json"}
    if MAIN:
        h["X-Digger-Key"] = MAIN["key"]
    req = urllib.request.Request(URL + path, data=json.dumps(data).encode() if data is not None else None, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read() or b"{}")
    except urllib.error.HTTPError:
        return {}


class Digger(NSObject):
    def init(self):
        self = objc.super(Digger, self).init()
        self.proc = None            # the Digger server, when we started it
        self.state = {"text": "Starting…", "busy": 0, "up": False}
        self.quitting = False
        self.opened = False
        self.crashes = []
        self.web = None
        self.window = None
        return self

    # ---------------------------------------------------------------- server
    @objc.python_method
    def startServer(self):
        if MAIN:                                   # the main Mac runs Digger: nothing to start here
            self.state["external"] = True
            return
        try:
            ask("/api/status_lite")
            self.state["external"] = True          # already running (e.g. from Terminal): just use it
            return
        except Exception:
            pass
        os.makedirs(os.path.dirname(LOG), exist_ok=True)
        log = open(LOG, "a", buffering=1)
        log.write(f"\n===== {time.strftime('%Y-%m-%d %H:%M:%S')} started from the menu bar =====\n")
        self.proc = subprocess.Popen([sys.executable, "-u", os.path.join(HERE, "digger.py"), "--no-browser"], cwd=HERE,
                                     stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
        self.state["external"] = False

    @objc.python_method
    def stopServer(self):
        if MAIN:                                   # never stop the main Mac's Digger from here
            return
        try:
            ask("/api/shutdown", {}, timeout=3)
        except Exception:
            pass
        if self.proc:
            try:
                self.proc.wait(10)
            except subprocess.TimeoutExpired:
                self.proc.send_signal(signal.SIGTERM)
                try:
                    self.proc.wait(5)
                except subprocess.TimeoutExpired:
                    self.proc.kill()
        self.proc = None

    @objc.python_method
    def poll(self):                    # background thread
        while not self.quitting:
            st = dict(self.state)
            try:
                j = ask("/api/status_lite")
                c = j.get("counts") or {}
                busy = sum(c.get(k, 0) for k in ("downloading", "verifying", "searching"))
                waiting = sum(c.get(k, 0) for k in ("queued", "waiting"))
                st.update(up=True, busy=busy)
                if j.get("paused"):
                    st["text"] = "Running · downloads paused"
                elif busy or waiting:
                    st["text"] = f"Running · {busy} downloading, {waiting} queued"
                else:
                    st["text"] = "Running"
                if not self.opened:
                    self.opened = True
                    AppHelper.callAfter(self.showWindow)
            except Exception:
                st["up"] = False
                if self.proc and self.proc.poll() is not None and not self.quitting:
                    now = time.time()
                    if self.proc.returncode != 3:          # 3 = you pressed Restart (or an update): not a crash
                        self.crashes = [t for t in self.crashes if now - t < 300] + [now]
                    if len(self.crashes) <= 3:
                        st["text"] = "Stopped unexpectedly · restarting"
                        self.startServer()
                    else:
                        st["text"] = "Keeps stopping · see the log"
                        self.proc = None
                elif not self.proc and not st.get("external"):
                    st["text"] = "Not running"
                else:
                    st["text"] = "Starting…" if not self.opened else "Not answering…"
            self.state = st
            time.sleep(3)

    # ---------------------------------------------------------------- menu
    @objc.python_method
    def build(self):
        self.item = NSStatusBar.systemStatusBar().statusItemWithLength_(NSVariableStatusItemLength)
        try:                                     # its own name, so a hidden icon of some other Python app can't hide it
            self.item.setAutosaveName_("DiggerMenuBar")
            self.item.setVisible_(True)
        except Exception as e:
            print("menubar: autosave/visible:", e, file=sys.stderr)
        btn = self.item.button()
        img = None
        try:
            img = NSImage.imageWithSystemSymbolName_accessibilityDescription_("opticaldisc", "Digger")
        except Exception:
            pass
        if img:
            img.setTemplate_(True)
            btn.setImage_(img)
        else:
            btn.setTitle_("Digger")
        m = NSMenu.alloc().init()
        m.setAutoenablesItems_(False)

        def add(title, sel, key=""):
            it = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(title, sel, key)
            if sel:
                it.setTarget_(self)
            m.addItem_(it)
            return it
        add("Open Digger", "openDigger:", "o")
        add("Open in Browser", "openBrowser:")
        self.status = add("Starting…", None)
        self.status.setEnabled_(False)
        m.addItem_(NSMenuItem.separatorItem())
        add("Open Library Folder", "openLibrary:")
        add("Show Log", "showLog:")
        self.login = add("Open at Login", "toggleLogin:")
        self.login.setState_(1 if os.path.exists(AGENT) else 0)
        m.addItem_(NSMenuItem.separatorItem())
        add("Restart Digger", "restart:")
        add("Quit Digger", "quit:", "q")
        self.item.setMenu_(m)
        self.timer = NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(1.5, self, "tick:", None, True)
        AppHelper.callLater(3, self.report)

    @objc.python_method
    def report(self):
        try:
            w = self.item.button().window()
            print(f"menubar: python={sys.executable} visible={self.item.isVisible()} "
                  f"frame={tuple(w.frame()) if w else None} onscreen={w.isOnActiveSpace() if w else None} "
                  f"image={self.item.button().image() is not None}", file=sys.stderr, flush=True)
        except Exception as e:
            print("menubar: report failed:", e, file=sys.stderr, flush=True)

    def tick_(self, _):
        st = self.state
        self.status.setTitle_(st["text"] + ("  (started in Terminal)" if st.get("external") else ""))
        self.item.button().setTitle_(f" {st['busy']}" if st.get("busy") else "")
        self.item.button().setAlphaValue_(1.0 if st.get("up") else 0.45)

    def openDigger_(self, _):
        self.showWindow()

    def openBrowser_(self, _):
        webbrowser.open(URL)

    def reloadPage_(self, _):
        if self.web:
            self.web.reload()

    # ---------------------------------------------------------------- window
    @objc.python_method
    def showWindow(self):
        if MAIN:                                   # the main Mac's Digger, signed in with its key once
            first = URL + "/?key=" + MAIN["key"]
            if use_chrome():
                if osa(CHROME_FIND % (URL, 'set index of w to 1\n          activate\n          return "found"')) != "found":
                    subprocess.Popen(["open", "-na", CHROME, "--args", f"--app={first}", "--window-size=1440,900"])
            else:
                webbrowser.open(first)
            return
        shim = installed_app()
        if use_chrome() and shim:
            # Digger installed as its own app from Chrome: opening it brings its window forward, full screen too
            subprocess.Popen(["open", shim])
            if getattr(self, "window", None):
                self.window.orderOut_(None)
            return
        if use_chrome():
            # an existing Digger window in Chrome comes to the front; otherwise open one as an app window
            # (no tabs or address bar) - it then behaves like Digger's own window
            if osa(CHROME_FIND % (URL, 'set index of w to 1\n          activate\n          return "found"')) != "found":
                subprocess.Popen(["open", "-na", CHROME, "--args", f"--app={URL}", "--window-size=1440,900"])
            if getattr(self, "window", None):
                self.window.orderOut_(None)
            return
        if not WK:
            webbrowser.open(URL)
            return
        from AppKit import NSWindow, NSMakeRect
        if not getattr(self, "window", None):
            cfg = WK.WKWebViewConfiguration.alloc().init()
            try:
                cfg.setMediaTypesRequiringUserActionForPlayback_(0)      # autoplay, like the browser tab
            except Exception:
                pass
            prefs = cfg.preferences()
            for k in ("developerExtrasEnabled", "elementFullscreenEnabled"):
                try:
                    prefs.setValue_forKey_(True, k)
                except Exception:
                    pass
            self.window = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
                NSMakeRect(0, 0, 1440, 900), 1 | 2 | 4 | 8, 2, False)       # titled, closable, minimisable, resizable
            self.window.setTitle_("Digger")
            self.window.setReleasedWhenClosed_(False)
            self.window.setMinSize_((700, 500))
            if not self.window.setFrameUsingName_("DiggerWindow"):
                self.window.center()
            self.window.setFrameAutosaveName_("DiggerWindow")
            self.bridge = Bridge.alloc().init()
            cfg.userContentController().addScriptMessageHandler_name_(self.bridge, "digger")
            self.setupRemote()
            self.web = WK.WKWebView.alloc().initWithFrame_configuration_(self.window.contentView().bounds(), cfg)
            self.web.setAutoresizingMask_(2 | 16)                          # width and height follow the window
            self.web.setUIDelegate_(self)
            self.web.setNavigationDelegate_(self)
            try:
                self.web.setInspectable_(True)
            except Exception:
                pass
            self.window.contentView().addSubview_(self.web)
            from Foundation import NSURL, NSURLRequest
            self.web.loadRequest_(NSURLRequest.requestWithURL_(NSURL.URLWithString_(URL)))
        self.window.makeKeyAndOrderFront_(None)
        NSApplication.sharedApplication().activateIgnoringOtherApps_(True)

    # ---------------------------------------------------------------- media keys / Now Playing
    @objc.python_method
    def js(self, what):
        if self.web:
            self.web.evaluateJavaScript_completionHandler_(f"window.diggerRemote && diggerRemote('{what}')", None)

    @objc.python_method
    def setupRemote(self):
        if not MP or getattr(self, "remote_on", False):
            return
        self.remote_on = True
        try:
            cc = MP.MPRemoteCommandCenter.sharedCommandCenter()

            def handler(what):
                def h(event):
                    AppHelper.callAfter(self.js, what)
                    return 0                                   # MPRemoteCommandHandlerStatusSuccess
                return h
            self.remote_handlers = [handler(w) for w in ("toggle", "play", "pause", "next", "prev")]
            for cmd, h in zip((cc.togglePlayPauseCommand(), cc.playCommand(), cc.pauseCommand(), cc.nextTrackCommand(),
                               cc.previousTrackCommand()), self.remote_handlers):
                cmd.setEnabled_(True)
                cmd.addTargetWithHandler_(h)
        except Exception as e:
            print("menubar: media keys:", e, file=sys.stderr, flush=True)

    @objc.python_method
    def nowPlaying(self, b):
        if not MP:
            return
        info = {MP.MPMediaItemPropertyTitle: b.get("title") or "Digger", MP.MPMediaItemPropertyArtist: b.get("artist") or "",
                MP.MPMediaItemPropertyAlbumTitle: b.get("album") or "",
                MP.MPMediaItemPropertyPlaybackDuration: float(b.get("duration") or 0),
                MP.MPNowPlayingInfoPropertyElapsedPlaybackTime: float(b.get("position") or 0),
                MP.MPNowPlayingInfoPropertyPlaybackRate: 1.0 if b.get("playing") else 0.0}
        c = MP.MPNowPlayingInfoCenter.defaultCenter()
        c.setNowPlayingInfo_(info)
        c.setPlaybackState_(1 if b.get("playing") else 2)          # playing / paused

    @objc.python_method
    def _external(self, url):
        from AppKit import NSWorkspace
        if url is not None:
            NSWorkspace.sharedWorkspace().openURL_(url)

    # links that open a new tab (Discogs, Bandcamp, Buy links…) go to your normal browser
    def webView_createWebViewWithConfiguration_forNavigationAction_windowFeatures_(self, wv, cfg, action, feats):
        self._external(action.request().URL())
        return None

    def webView_decidePolicyForNavigationAction_decisionHandler_(self, wv, action, handler):
        url = action.request().URL()
        frame = action.targetFrame()
        if (frame is not None and frame.isMainFrame() and url is not None and url.scheme() in ("http", "https")
                and url.host() not in ("localhost", "127.0.0.1")):
            self._external(url)
            handler(0)                       # cancel here
        else:
            handler(1)

    def webView_runJavaScriptConfirmPanelWithMessage_initiatedByFrame_completionHandler_(self, wv, msg, frame, handler):
        from AppKit import NSAlert
        a = NSAlert.alloc().init()
        a.setMessageText_(msg)
        a.addButtonWithTitle_("OK")
        a.addButtonWithTitle_("Cancel")
        handler(a.runModal() == 1000)

    def webView_runJavaScriptAlertPanelWithMessage_initiatedByFrame_completionHandler_(self, wv, msg, frame, handler):
        from AppKit import NSAlert
        a = NSAlert.alloc().init()
        a.setMessageText_(msg)
        a.runModal()
        handler()

    def webViewWebContentProcessDidTerminate_(self, wv):
        wv.reload()

    def webView_didFailProvisionalNavigation_withError_(self, wv, nav, err):
        AppHelper.callLater(2, wv.reload)        # Digger was still starting: try again

    def openLibrary_(self, _):
        subprocess.Popen(["open", os.path.dirname(LOG)])

    def showLog_(self, _):
        if not os.path.exists(LOG):
            open(LOG, "a").close()
        subprocess.Popen(["open", "-a", "Console", LOG])

    def toggleLogin_(self, _):
        if os.path.exists(AGENT):
            os.remove(AGENT)
            self.login.setState_(0)
            return
        app = APP or os.path.join(HERE, "Digger.app")
        os.makedirs(os.path.dirname(AGENT), exist_ok=True)
        with open(AGENT, "wb") as f:
            plistlib.dump({"Label": "local.digger.menubar", "ProgramArguments": ["/usr/bin/open", "-a", app],
                           "RunAtLoad": True}, f)
        self.login.setState_(1)

    def restart_(self, _):
        self.state = dict(self.state, text="Restarting…", up=False)
        self.crashes = []

        def go():
            self.stopServer()
            time.sleep(1)
            self.startServer()
        threading.Thread(target=go, daemon=True).start()

    def quit_(self, _):
        NSApplication.sharedApplication().terminate_(None)

    # Dock: clicking the icon opens Digger; right-click has these; Quit (Dock, ⌘Q or menu) stops Digger cleanly
    def applicationDockMenu_(self, _):
        m = NSMenu.alloc().init()
        items = (("Open Digger", "openDigger:"), ("Open Library Folder", "openLibrary:"), ("Restart Digger", "restart:"))
        if MAIN:
            items = (("Open Digger (on the main Mac)", "openDigger:"), ("Run Digger on this Mac instead", "useOwnCopy:"))
        for title, sel in items:
            it = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(title, sel, "")
            it.setTarget_(self)
            m.addItem_(it)
        return m

    def useOwnCopy_(self, _):
        """Back to this Mac's own Digger (its own library and downloads)."""
        set_pref("main_mac", None)
        subprocess.Popen(["open", "-n", APP] if APP else [sys.executable, os.path.abspath(__file__)])
        NSApplication.sharedApplication().terminate_(None)

    def toggleChrome_(self, _):
        set_pref("window", "webkit" if use_chrome() else "chrome")
        self.chromeItem.setState_(1 if use_chrome() else 0)
        if not use_chrome():
            osa(CHROME_FIND % (URL, "close w"))
        self.showWindow()

    def applicationShouldTerminate_(self, _):
        if not self.quitting:
            if use_chrome():
                osa(CHROME_FIND % (URL, "close w"))          # Digger's Chrome window goes when Digger quits
            self.quitting = True
            try:
                self.status.setTitle_("Stopping…")
            except Exception:
                pass
            self.stopServer()
        return 1                                  # NSTerminateNow

    # clicking the Dock icon (or opening Digger.app again) brings back the window
    def applicationShouldHandleReopen_hasVisibleWindows_(self, app, flag):
        self.showWindow()
        return False

    def applicationWillTerminate_(self, _):
        if not self.quitting:
            self.quitting = True
            self.stopServer()


def main():
    global URL, MAIN
    MAIN = main_mac()
    if MAIN:
        URL = MAIN["url"].rstrip("/")
    print(f"menubar: starting, pid {os.getpid()}" + (f", using the main Mac at {URL}" if MAIN else ""), file=sys.stderr, flush=True)
    info = NSBundle.mainBundle().infoDictionary()          # call it Digger, not Python, in the Dock and menus
    if info is not None:
        info["CFBundleName"] = "Digger"
        info["CFBundleDisplayName"] = "Digger"
    app = NSApplication.sharedApplication()
    app.setActivationPolicy_(NSApplicationActivationPolicyRegular)       # Dock icon as well as the menu bar one
    icns = os.path.join(APP or os.path.join(HERE, "Digger.app"), "Contents", "Resources", "Digger.icns")
    if os.path.exists(icns):
        img = NSImage.alloc().initWithContentsOfFile_(icns)
        if img:
            app.setApplicationIconImage_(img)
    global APPDEL
    d = Digger.alloc().init()
    APPDEL = d
    app.setDelegate_(d)
    mine = {"openDigger:", "openBrowser:", "restart:", "reloadPage:", "openLibrary:", "showLog:", "toggleChrome:"}

    def menu(title, items):
        top = NSMenuItem.alloc().init()
        sub = NSMenu.alloc().initWithTitle_(title)
        for t, sel, key in items:
            if t is None:
                sub.addItem_(NSMenuItem.separatorItem())
                continue
            it = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(t, sel, key)
            if sel in mine:
                it.setTarget_(d)
            if sel == "toggleChrome:":
                d.chromeItem = it
                it.setState_(1 if use_chrome() else 0)
                it.setEnabled_(os.path.isdir(CHROME))
            sub.addItem_(it)
        top.setSubmenu_(sub)
        bar.addItem_(top)
    bar = NSMenu.alloc().init()
    menu("Digger", [("Open Digger", "openDigger:", "o"), ("Open in Browser", "openBrowser:", ""),
                    ("Use Chrome Window", "toggleChrome:", ""), ("Restart Digger", "restart:", ""), (None, None, None),
                    ("Hide Digger", "hide:", "h"), (None, None, None), ("Quit Digger", "terminate:", "q")])
    menu("Edit", [("Undo", "undo:", "z"), ("Redo", "redo:", "Z"), (None, None, None), ("Cut", "cut:", "x"),
                  ("Copy", "copy:", "c"), ("Paste", "paste:", "v"), ("Select All", "selectAll:", "a")])
    menu("View", [("Reload", "reloadPage:", "r"), ("Enter Full Screen", "toggleFullScreen:", "")])
    menu("Window", [("Minimise", "performMiniaturize:", "m"), ("Close", "performClose:", "w"), (None, None, None),
                    ("Open Library Folder", "openLibrary:", ""), ("Show Log", "showLog:", "")])
    app.setMainMenu_(bar)
    d.build()
    d.startServer()
    # keep the Mac awake while Digger runs (downloads carry on, a phone can reach it)
    subprocess.Popen(["caffeinate", "-is", "-w", str(os.getpid())])
    threading.Thread(target=d.poll, daemon=True).start()
    signal.signal(signal.SIGTERM, lambda *_: AppHelper.callAfter(d.quit_, None))
    AppHelper.runEventLoop(installInterrupt=True)


if __name__ == "__main__":
    main()
