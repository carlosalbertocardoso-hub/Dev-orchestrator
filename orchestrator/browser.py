"""Load one page of a local folder in headless Chrome, with no route to any other host.

Standard library only: Chrome is driven through its debugging pipe. The folder is read once into
memory and served on a loopback port; everything else goes to a proxy that does not exist. Page
scripts do run, so use synthetic pages and never a machine whose files matter.
"""

import http.server
import json
import mimetypes
import os
import select
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from hashlib import sha256
from pathlib import Path
from urllib.parse import unquote, urlsplit

NAMES = ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser")
START_TIMEOUT = 60  # a busy machine may need long to start Chrome; that says nothing about the page
HOLD = 5  # at most this long is an answer held back
MAX_FILES, MAX_BYTES = 2000, 100_000_000
EXCUSED = {"Script", "XHR", "Fetch", "Ping"}  # a style, a font or an image that is missing always changes the page
STALLED = 3  # an answer that began and brought nothing for so long was abandoned by the page
MOBILE = {"width": 360, "height": 800, "deviceScaleFactor": 1, "mobile": True}
DESKTOP = {"width": 1280, "height": 800, "deviceScaleFactor": 1, "mobile": False}
# Chrome reads commands on descriptor 3 and answers on 4; pipes may already use those numbers.
_LAUNCH = ("import os,sys;r,w=(os.dup(int(a)) for a in sys.argv[1:3]);r,w=os.dup(r),os.dup(w);"
           "os.dup2(r,3);os.dup2(w,4);os.execv(sys.argv[3],sys.argv[3:])")
_FLAGS = ("--headless=new", "--remote-debugging-pipe", "--no-first-run", "--disable-extensions",
          "--disable-background-networking", "--disable-component-update", "--disable-sync", "--disable-default-apps",
          "--disable-gpu", "--disable-dev-shm-usage", "--hide-scrollbars", "--mute-audio", "--lang=es",
          "--force-color-profile=srgb", "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
          "--proxy-server=http://127.0.0.1:9")


class Unavailable(Exception):
    """The browser could not give an answer: the result is unknown, not good or bad."""


def find():
    return next((path for path in map(shutil.which, NAMES) if path), None)


def read_site(folder):
    """{"/path": bytes} of the regular files; links and oversized folders are refused."""
    root, site, total = Path(folder), {}, 0
    if not root.is_dir():
        raise ValueError("site_is_not_a_folder")
    for path in sorted(root.rglob("*")):
        if path.is_symlink():
            raise ValueError("site_has_links")
        if path.is_file():
            total += path.stat().st_size
            if len(site) >= MAX_FILES or total > MAX_BYTES:
                raise ValueError("site_too_large")
            site["/" + path.relative_to(root).as_posix()] = path.read_bytes()
    return site


def _server(site, answering, refusing):
    class Handler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_POST(self):
            """A form is answered as if it had been received, or refused; nothing is stored or sent on."""
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            answering.wait(HOLD)
            refused = refusing.is_set()
            if not refused and unquote(urlsplit(self.path).path) in site:
                return self.do_GET()
            body = b'{"ok": false}' if refused else b'{"ok": true}'
            self.send_response(500 if refused else 200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            answering.wait(HOLD)
            path = unquote(urlsplit(self.path).path)
            path += "index.html" if path.endswith("/") else ""
            body = site.get(path, site.get(path + "/index.html"))  # many servers publish /a/index.html as /a
            query = self.path.partition("?")[2]
            # An answer saved with its query by capture.cjs, which names it in this same way.
            saved = f"{unquote(urlsplit(self.path).path)}?{sha256(f'?{query}'.encode()).hexdigest()[:32]}"
            if query and saved in site:
                path, body = saved, site[saved]
            kind = mimetypes.guess_type(path.split("?")[0])[0] or (
                "application/octet-stream" if path in site else "text/html")
            self.send_response(404 if body is None else 200)
            if kind.startswith("text/"):
                kind += "; charset=utf-8"
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body or b"")))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body or b"")

        def log_message(self, *arguments):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    server.handle_error = lambda *arguments: None  # Chrome drops connections when it closes
    return server


class Browser:
    """with Browser(site) as browser: page = browser.open("/index.html", MOBILE)"""

    def __init__(self, site, executable=None, timeout=30, without=()):
        """`without`: hosts whose scripts may be missing, such as a visit counter. Anything else that lacks spoils the page."""
        self.site, self.timeout, self.without = site, timeout, frozenset(without)
        self.answering = threading.Event()  # cleared for a moment, it makes the local server slow to answer
        self.answering.set()
        self.refusing = threading.Event()  # set, the local server answers every form with an error
        self.executable = executable or find()
        self.next_id, self.replies, self.events, self.buffer = 0, {}, [], b""
        self.process = self.server = self.profile = None

    def __enter__(self):
        if not self.executable:
            raise Unavailable("no_browser")
        try:
            self._start()
        except BaseException as error:
            self.__exit__()
            if isinstance(error, OSError):
                raise Unavailable("browser_not_started") from None
            raise
        return self

    def _start(self):
        self.server = _server(self.site, self.answering, self.refusing)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        port = self.server.server_address[1]
        self.origin = f"http://127.0.0.1:{port}"
        self.profile = tempfile.mkdtemp(prefix="dvs-browser-")
        read, self.write = os.pipe()
        self.read, write = os.pipe()
        flags = [*_FLAGS, f"--proxy-bypass-list=<-loopback>;127.0.0.1:{port}", f"--user-data-dir={self.profile}"]
        if hasattr(os, "geteuid") and os.geteuid() == 0:
            flags.append("--no-sandbox")  # Chrome refuses its own sandbox as root
        try:
            # No inherited environment: a page must not sit next to a credential.
            self.process = subprocess.Popen(
                [sys.executable, "-I", "-c", _LAUNCH, str(read), str(write), self.executable, *flags, "about:blank"],
                pass_fds=(read, write), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, start_new_session=True,
                env={"PATH": os.environ.get("PATH", os.defpath), "HOME": self.profile, "LANG": "C.UTF-8"})
        finally:
            os.close(read)
            os.close(write)
        self.version = self.send("Browser.getVersion", timeout=START_TIMEOUT)["product"]

    def __exit__(self, *_):
        if self.process:
            try:
                os.killpg(self.process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            self.process.wait()
            os.close(self.read)
            os.close(self.write)
        if self.server:
            self.server.shutdown()
            self.server.server_close()
        if self.profile:
            shutil.rmtree(self.profile, ignore_errors=True)

    # --- protocol ---

    def _pump(self, deadline):
        """Read what Chrome says until `deadline`; False when time is over."""
        left = deadline - time.monotonic()
        if left <= 0 or not select.select([self.read], [], [], left)[0]:
            return False
        chunk = os.read(self.read, 1 << 20)
        if not chunk:
            raise Unavailable("browser_closed")
        *messages, self.buffer = (self.buffer + chunk).split(b"\0")
        for raw in messages:
            message = json.loads(raw)
            if "id" in message:
                self.replies[message["id"]] = message
            elif message["method"] == "Page.javascriptDialogOpening":
                self._post("Page.handleJavaScriptDialog", {"accept": False}, message.get("sessionId"))
            else:
                self.events.append(message)
        return True

    def _post(self, method, params, session):
        self.next_id += 1
        message = {"id": self.next_id, "method": method, "params": params}
        if session:
            message["sessionId"] = session
        try:
            os.write(self.write, json.dumps(message).encode() + b"\0")
        except OSError:
            raise Unavailable("browser_closed") from None
        return self.next_id

    def send(self, method, params=None, session=None, timeout=None):
        number, deadline = self._post(method, params or {}, session), time.monotonic() + (timeout or self.timeout)
        while number not in self.replies:
            if not self._pump(deadline):
                raise Unavailable("browser_timeout")
        reply = self.replies.pop(number)
        if "error" in reply:
            raise Unavailable(f"browser_refused: {method}")
        return reply["result"]

    def open(self, path, screen, script=None, slow=None):
        return Page(self, path, screen, script, slow)


class Page:
    """One load in a fresh context: no cache, cookies or storage from an earlier one."""

    def __init__(self, browser, path, screen, script, slow):
        """`script` runs before the page's own; it can report with dvsSay(text), kept in `said`."""
        if path not in browser.site:
            raise ValueError("page_not_in_site")
        self.browser, self.url = browser, browser.origin + path
        self.context = browser.send("Target.createBrowserContext")["browserContextId"]
        target = browser.send("Target.createTarget", {"url": "about:blank", "browserContextId": self.context})
        self.session = browser.send("Target.attachToTarget", {"targetId": target["targetId"], "flatten": True})["sessionId"]
        for domain in ("Page", "Network", "DOM", "CSS", "Accessibility"):
            self.send(domain + ".enable")
        self.send("Emulation.setDeviceMetricsOverride", screen)
        self.send("Emulation.setEmulatedMedia", {"features": [{"name": "prefers-reduced-motion", "value": "reduce"}]})
        if script:
            self.send("Runtime.enable")
            self.send("Runtime.addBinding", {"name": "dvsSay"})
            self.send("Page.addScriptToEvaluateOnNewDocument", {"source": script})
        if slow:
            self.send("Emulation.setCPUThrottlingRate", {"rate": slow["cpu"]})
            self.send("Network.emulateNetworkConditions", {
                "offline": False, "latency": slow["latency_ms"], "downloadThroughput": slow["bytes_per_second"],
                "uploadThroughput": slow["bytes_per_second"]})
        self.requests, self.said = {}, []
        self.send("Page.navigate", {"url": self.url})
        self._wait_for_load()

    def send(self, method, params=None):
        return self.browser.send(method, params, self.session)

    def _collect(self):
        """Take this page's network events; True once it fired `load`."""
        loaded = False
        for event in self.browser.events:
            if event.get("sessionId") != self.session:
                continue
            params, name = event["params"], event["method"]
            if name == "Page.loadEventFired":
                loaded = True
            elif name == "Runtime.bindingCalled":
                self.said.append(params["payload"])
            elif name == "Network.requestWillBeSent":
                self.requests[params["requestId"]] = {
                    "url": params["request"]["url"], "status": None, "bytes": None, "so_far": 0, "type": params.get("type"),
                    "seen": time.monotonic(),
                    "method": params["request"]["method"], "body": params["request"].get("postData", "")}
            elif params.get("requestId") in self.requests:
                request = self.requests[params["requestId"]]
                request["seen"] = time.monotonic()
                if name == "Network.responseReceived":
                    request["status"] = params["response"]["status"]
                elif name == "Network.dataReceived":
                    request["so_far"] += params["encodedDataLength"]
                elif name == "Network.loadingFinished":
                    request["bytes"] = params["encodedDataLength"]
                elif name == "Network.loadingFailed":
                    request["bytes"] = 0
        self.browser.events = []
        return loaded

    def _wait_for_load(self):
        deadline = time.monotonic() + self.browser.timeout
        while not self._collect():
            if not self.browser._pump(deadline):
                raise Unavailable("page_did_not_load")
        self.settle(0.3)

    def settle(self, quiet):
        """Wait until nothing is being downloaded for `quiet` seconds."""
        deadline = time.monotonic() + self.browser.timeout
        since = time.monotonic()
        while time.monotonic() - since < quiet:
            if time.monotonic() > deadline:
                raise Unavailable("page_never_settled")
            self.browser._pump(time.monotonic() + 0.05)
            before = len(self.requests)
            self._collect()
            for request in self.http():
                # A page may drop an answer half read, and then Chrome never says that it ended.
                if request["bytes"] is None and request["status"] and time.monotonic() - request["seen"] > STALLED:
                    request["bytes"] = request["so_far"]
            if len(self.requests) != before or any(r["bytes"] is None for r in self.http()):
                since = time.monotonic()

    def http(self):
        return [r for r in self.requests.values() if not r["url"].startswith(("data:", "blob:", "about:"))
                and not r["url"].endswith("/favicon.ico")]

    def incomplete(self):
        """How many resources were outside the folder or missing: the page is then not the real one."""
        def lacks(request):
            if request["url"].startswith(self.browser.origin + "/"):
                return request["status"] != 200
            return request["type"] not in EXCUSED or urlsplit(request["url"]).hostname not in self.browser.without
        return sum(map(lacks, self.http()))

    def moved(self):
        return self.evaluate("location.href.split('#')[0]") != self.url

    def evaluate(self, expression):
        reply = self.send("Runtime.evaluate", {"expression": expression, "returnByValue": True, "awaitPromise": True})
        if "exceptionDetails" in reply:
            raise Unavailable("page_script_error")
        return reply["result"].get("value")

    def call(self, node, function):
        """Run a function on one DOM node; `node` is {"nodeId": …} or {"backendNodeId": …}."""
        target = self.send("DOM.resolveNode", node)["object"]["objectId"]
        reply = self.send("Runtime.callFunctionOn", {"objectId": target, "functionDeclaration": function,
                                                     "returnByValue": True})
        if "exceptionDetails" in reply:
            raise Unavailable("page_script_error")
        return reply["result"].get("value")

    def close(self):
        self.browser.send("Target.disposeBrowserContext", {"browserContextId": self.context})
