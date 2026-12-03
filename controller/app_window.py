"""One independent SprintForge window per role and SF_HOME. Stdlib broker; optional system WebKitGTK.

Chromium is controlled through private DevTools pipes, never a listening debug port.
The local control socket carries only the requested view. Professor tokens reach
the edge through navigation, never argv or browser logs. The kiosk fallback uses
a private local bootstrap file, removed when its window closes.
"""
from __future__ import annotations

import json
import os
import select
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from station_runtime import browser_log

CHROME = ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser")
AUTOPLAY = "--autoplay-policy=no-user-gesture-required"  # same policy as sfctl kiosk
GST_ELEMENTS = ("webrtcbin", "nicesrc", "nicesink", "dtlssrtpenc", "opusenc", "opusdec", "vp8dec")


def desktop_exec(path: Path) -> str:
    # Desktop Exec has both string escaping and field codes; it is not shell syntax.
    value = str(path).replace("%", "%%")
    for char in ("\\", '"', "`", "$"):
        value = value.replace(char, "\\" + char)
    return '"' + value.replace("\\", "\\\\") + '"'


def install_entry(home: Path, apps: Path | None = None) -> Path:
    root = Path(__file__).resolve().parents[1]
    sources = (home / "tools/sfsetup.d/sfsetup/sprintforge.png",
               root / "deploy/ubuntu/sfsetup/sprintforge.png")
    source = next((p for p in sources if p.is_file()), None)
    if source is None:
        raise RuntimeError("the Duke Dog icon is missing; run setup again")
    icon = home / "share/sprintforge.png"
    icon.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, icon)
    apps = apps or Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "applications"
    apps.mkdir(parents=True, exist_ok=True)
    entry = apps / "sprintforge.desktop"
    launcher = desktop_exec(home / "bin/sfctl")
    if "%" in str(home):
        # GIO validates the executable before expanding %% field codes in its path.
        launcher = "/usr/bin/env " + launcher
    command = launcher + " app"
    text = "\n".join(("[Desktop Entry]", "Type=Application", "Name=SprintForge",
                      "Comment=Open SprintForge on this box", "Icon=" + str(icon).replace("\\", "\\\\"),
                      "Exec=" + command, "Terminal=false", "StartupWMClass=SprintForge",
                      "Categories=Education;", "Actions=Professor;Restart;Stop;", "", "[Desktop Action Professor]",
                      "Name=Professor", "Exec=" + command + " --professor", "",
                      "[Desktop Action Restart]", "Name=Restart SprintForge",
                      "Exec=" + launcher + " restart", "",
                      "[Desktop Action Stop]", "Name=Stop SprintForge",
                      "Exec=" + launcher + " stop", ""))
    temp = entry.with_suffix(".desktop.tmp")
    temp.write_text(text, encoding="utf-8")
    os.chmod(temp, 0o644)
    os.replace(temp, entry)
    return entry


def local_url(port: int, professor: bool) -> str:
    base = f"http://127.0.0.1:{port}"
    if professor:
        from urllib.parse import quote
        token_file = Path(os.environ["SF_PROF_TOKEN_FILE"])
        token = token_file.read_text(encoding="ascii").strip()
        if not token:
            raise RuntimeError("the professor token is missing; run sprintforge start")
        return base + "/prof?token=" + quote(token, safe="")
    return base + "/?mode=live#/student"


def window_dir(home: Path, professor: bool) -> Path:
    return home / "app-window" / ("professor" if professor else "student")


def window_class(professor: bool) -> str:
    return "SprintForge-Professor" if professor else "SprintForge-Student"


def socket_path(home: Path, professor: bool = False) -> Path:
    return window_dir(home, professor) / "control.sock"


def request_window(home: Path, professor: bool) -> bool:
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(25)
        client.connect(str(socket_path(home, professor)))
        client.sendall(json.dumps({"professor": professor}).encode("ascii") + b"\n")
        answer = client.recv(1024)
    if answer != b"ok\n":
        raise RuntimeError("the app window could not open; check the desktop session")
    return True


def open_window(home: Path, port: int, professor: bool) -> int:
    try:
        try:
            request_window(home, professor)
            print("app: reused the SprintForge window")
            return 0
        except (ConnectionRefusedError, FileNotFoundError):
            pass
        python = shutil.which("python3") or sys.executable
        with browser_log(home, "window") as log:
            child = subprocess.Popen([python, "-B", str(Path(__file__).resolve()), "--serve", str(home), str(port),
                                      "professor" if professor else "student"],
                                     stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
        deadline = time.monotonic() + 75
        while time.monotonic() < deadline:
            try:
                request_window(home, professor)
                print("app: opened SprintForge (close with Alt+F4)")
                return 0
            except (ConnectionRefusedError, FileNotFoundError):
                if child.poll() is not None:
                    break
                time.sleep(0.1)
        child.terminate() if child.poll() is None else None
        raise RuntimeError("no app window could open; check the installed browser and desktop session")
    except (OSError, RuntimeError) as exc:
        print(f"app: {exc}")
        return 1


def chrome_command(browser: str, home: Path, port: int, professor: bool = False) -> list[str]:
    return [browser, "--app=" + ("about:blank" if professor else local_url(port, False)), "--class=" + window_class(professor),
            "--user-data-dir=" + str(window_dir(home, professor) / "chromium"), "--no-first-run",
            "--no-default-browser-check", AUTOPLAY, "--disable-background-networking", "--disable-component-update",
            "--disable-sync", "--no-pings", "--enable-logging=stderr", "--log-level=0", "--remote-debugging-pipe"]


def chrome_exec(argv: list[str]) -> None:
    # A tiny exec helper avoids preexec_fn and fd 3/4 collisions in the parent.
    read_fd, write_fd = os.dup(int(argv[0])), os.dup(int(argv[1]))
    os.dup2(read_fd, 3, inheritable=True)
    os.dup2(write_fd, 4, inheritable=True)
    for fd in {read_fd, write_fd, int(argv[0]), int(argv[1])} - {3, 4}:
        os.close(fd)
    env = {k: v for k, v in os.environ.items() if not k.startswith("SF_")}
    os.execve(argv[2], argv[2:], env)


class ChromeWindow:
    def __init__(self, browser: str, home: Path, port: int, professor: bool = False):
        self.professor = professor
        self.port, self.url = port, None
        self.buffer, self.serial = b"", 0
        to_read, self.writer = os.pipe()
        self.reader, from_write = os.pipe()
        try:
            with browser_log(home, "chromium") as log:
                self.proc = subprocess.Popen([sys.executable, "-B", __file__, "--chrome", str(to_read), str(from_write),
                                              *chrome_command(browser, home, port, professor)], pass_fds=(to_read, from_write),
                                             stdin=subprocess.DEVNULL, stdout=log, stderr=log)
        finally:
            os.close(to_read)
            os.close(from_write)
        try:
            deadline = time.monotonic() + 15
            while True:
                pages = [t for t in self.call("Target.getTargets")["targetInfos"] if t["type"] == "page"]
                if pages:
                    break
                if time.monotonic() >= deadline:
                    raise RuntimeError("browser did not create a page")
                time.sleep(0.1)
            self.target = pages[0]["targetId"]
            self.session = self.call("Target.attachToTarget", targetId=self.target, flatten=True)["sessionId"]
        except Exception:
            self.close()
            raise

    def call(self, method: str, session: bool = False, **params) -> dict:
        self.serial += 1
        command = {"id": self.serial, "method": method, "params": params}
        if session:
            command["sessionId"] = self.session
        os.write(self.writer, json.dumps(command).encode("utf-8") + b"\0")
        deadline = time.monotonic() + 15
        while True:
            if b"\0" not in self.buffer:
                left = deadline - time.monotonic()
                if left <= 0 or not select.select([self.reader], [], [], left)[0]:
                    raise RuntimeError("browser did not answer")
                chunk = os.read(self.reader, 65536)
                if not chunk:
                    raise RuntimeError("browser closed")
                self.buffer += chunk
                continue
            raw, self.buffer = self.buffer.split(b"\0", 1)
            reply = json.loads(raw)
            if reply.get("id") == self.serial:
                if "error" in reply:
                    raise RuntimeError("browser could not change the app view")
                return reply.get("result", {})

    def show(self, professor: bool) -> None:
        if professor != self.professor:
            raise RuntimeError("This window is locked to its original role. Open the other role's shortcut.")
        if self.url is None:
            url = local_url(self.port, professor)
            if not professor:
                self.call("Network.deleteCookies", session=True, name="sf_prof", url=f"http://127.0.0.1:{self.port}/")
            self.call("Page.navigate", session=True, url=url)
            self.url = url
        self.call("Target.activateTarget", targetId=self.target)

    def alive(self) -> bool:
        if self.proc.poll() is not None:
            return False
        return any(t["targetId"] == self.target for t in self.call("Target.getTargets")["targetInfos"])

    def close(self) -> None:
        self.proc.terminate() if self.proc.poll() is None else None
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()
        os.close(self.writer)
        os.close(self.reader)


def webkit_modules():
    import gi
    try:
        gi.require_version("WebKit", "6.0")
        gi.require_version("Gtk", "4.0")
        from gi.repository import WebKit
    except (ImportError, ValueError):
        gi.require_version("Gtk", "3.0")
        gi.require_version("WebKit2", "4.1")
        from gi.repository import WebKit2 as WebKit
    gi.require_version("Gst", "1.0")
    from gi.repository import GLib, Gst, Gtk
    Gst.init(None)
    if not all(Gst.ElementFactory.find(name) for name in GST_ELEMENTS):
        raise RuntimeError("GStreamer WebRTC is not installed")
    return GLib, Gtk, WebKit


def run_webkit(listener: socket.socket, home: Path, port: int, professor: bool = False) -> None:
    GLib, Gtk, WebKit = webkit_modules()
    GLib.set_prgname("sprintforge")
    initialized = Gtk.init_check()
    if not (initialized[0] if isinstance(initialized, tuple) else initialized):
        raise RuntimeError("GTK could not reach the desktop")
    gtk4 = Gtk.get_major_version() == 4
    data, cache = str(window_dir(home, professor) / "webkit/data"), str(window_dir(home, professor) / "webkit/cache")
    if gtk4:
        session = WebKit.NetworkSession.new(data, cache)
        view = WebKit.WebView(network_session=session)
        cookies = session.get_cookie_manager()
    else:
        manager = WebKit.WebsiteDataManager(base_data_directory=data, base_cache_directory=cache)
        context = WebKit.WebContext.new_with_website_data_manager(manager)
        view = WebKit.WebView.new_with_context(context)
        cookies = context.get_cookie_manager()
    settings = view.get_settings()
    if settings.find_property("enable-webrtc"):
        settings.set_property("enable-webrtc", True)
    settings.set_property("enable-media-stream", True)
    settings.set_property("media-playback-requires-user-gesture", False)
    window = Gtk.Window(title="SprintForge - " + ("Professor" if professor else "Student"))
    window.set_default_size(1100, 800)
    loop = GLib.MainLoop()
    if gtk4:
        window.set_child(view)
        window.connect("close-request", lambda *a: loop.quit() or False)
    else:
        window.set_wmclass(window_class(professor), window_class(professor))
        if (home / "share/sprintforge.png").is_file():
            window.set_icon_from_file(str(home / "share/sprintforge.png"))
        window.add(view)
        window.connect("destroy", lambda *a: loop.quit())
    current = [None]

    def permission(_view, request):
        from urllib.parse import urlsplit
        uri = urlsplit(view.get_uri() or "")
        if isinstance(request, WebKit.UserMediaPermissionRequest) and uri.hostname == "127.0.0.1" and uri.port == port:
            request.allow()
            return True
        return False

    view.connect("permission-request", permission)

    def show(requested_role, done, result):
        try:
            if requested_role != professor:
                return False
            if current[0] is None:
                url = local_url(port, professor)
                if not professor:
                    cookies.delete_all_cookies()
                view.load_uri(url)
                current[0] = url
            if not gtk4:
                window.show_all()
            window.present()
            result.append(True)
        finally:
            done.set()
        return False

    def requests():
        while True:
            try:
                client, _ = listener.accept()
                with client:
                    client.settimeout(20)
                    requested_role = read_request(client)
                    done, result = threading.Event(), []
                    GLib.idle_add(show, requested_role, done, result)
                    done.wait(15)
                    client.sendall(b"ok\n" if result else b"failed\n")
            except OSError:
                return

    threading.Thread(target=requests, daemon=True).start()
    loop.run()


class KioskWindow:
    def __init__(self, home: Path, port: int, professor: bool = False):
        import sfctl
        found = sfctl.find_browser()
        if not found or found[0] == "xdg-open":
            raise RuntimeError("no kiosk browser is installed")
        self.home, self.port, self.found, self.proc, self.url = home, port, found, None, None
        self.professor = professor
        self.bootstrap = window_dir(home, professor) / "kiosk/professor.html"

    def show(self, professor: bool) -> None:
        import sfctl
        if professor != self.professor:
            raise RuntimeError("This window is locked to its original role. Open the other role's shortcut.")
        if self.proc is None:
            url = local_url(self.port, professor)
            name, path = self.found
            profile = window_dir(self.home, professor) / "kiosk" / name
            profile.mkdir(parents=True, exist_ok=True)
            if name == "firefox":
                (profile / "user.js").write_text(sfctl.FIREFOX_PREFS, encoding="ascii")
            landing = url
            if professor:
                from html import escape
                sfctl.tls_ca.write_private(self.bootstrap, ('<!doctype html><meta http-equiv="refresh" content="0;url='
                                                           + escape(url, quote=True) + '">').encode("ascii"))
                landing = self.bootstrap.resolve().as_uri()
            argv = sfctl.kiosk_command(name, path, landing, profile.parent)
            if name == "firefox":
                argv[1:1] = ["--class", window_class(professor)]
            else:
                argv.insert(1, "--class=" + window_class(professor))
            env = {k: v for k, v in os.environ.items() if not k.startswith("SF_")}
            with browser_log(self.home, name) as log:
                self.proc = subprocess.Popen(argv, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=log)
            self.url = url
        focus = shutil.which("wmctrl")
        if focus:
            subprocess.run([focus, "-xa", window_class(professor)], timeout=3, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def alive(self) -> bool:
        return self.proc is None or self.proc.poll() is None

    def close(self) -> None:
        if self.proc is not None and self.proc.poll() is None:
            self.proc.terminate()
            self.proc.wait(timeout=5)
        self.bootstrap.unlink(missing_ok=True)


def read_request(client: socket.socket) -> bool:
    with client.makefile("rb") as stream:
        data = stream.readline(1024)
    request = json.loads(data)
    if not isinstance(request.get("professor"), bool):
        raise ValueError("invalid view")
    return request["professor"]


def serve(home: Path, port: int, professor: bool = False) -> int:
    import fcntl
    def stop(_signal, _frame):
        raise SystemExit(0)
    signal.signal(signal.SIGTERM, stop)
    for key, folder_name in (("XDG_CACHE_HOME", "cache"), ("XDG_DATA_HOME", "data"), ("XDG_CONFIG_HOME", "config")):
        os.environ[key] = str(window_dir(home, professor) / folder_name)
    folder = socket_path(home, professor).parent
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(folder, 0o700)
    with open(folder / "server.lock", "a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return 0
        window = None
        try:
            for name in CHROME:
                browser = shutil.which(name) or (f"/snap/bin/{name}" if Path(f"/snap/bin/{name}").is_file() else None)
                if browser:
                    try:
                        window = ChromeWindow(browser, home, port, professor)
                        break
                    except (OSError, RuntimeError):
                        pass
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
                socket_path(home, professor).unlink(missing_ok=True)
                listener.bind(str(socket_path(home, professor)))
                os.chmod(socket_path(home, professor), 0o600)
                listener.listen(4)
                if window is None:
                    try:
                        webkit_modules()
                        run_webkit(listener, home, port, professor)
                        return 0
                    except (ImportError, ValueError, RuntimeError):
                        window = KioskWindow(home, port, professor)
                listener.settimeout(1)
                while window.alive():
                    try:
                        client, _ = listener.accept()
                    except socket.timeout:
                        continue
                    with client:
                        client.settimeout(20)
                        try:
                            window.show(read_request(client))
                            client.sendall(b"ok\n")
                        except (OSError, ValueError, RuntimeError):
                            client.sendall(b"failed\n")
            return 0
        finally:
            if window is not None:
                window.close()
            socket_path(home, professor).unlink(missing_ok=True)


if __name__ == "__main__":
    if sys.argv[1] == "--install-entry":
        print(install_entry(Path(os.environ["SF_HOME"])))
    elif sys.argv[1] == "--chrome":
        chrome_exec(sys.argv[2:])
    else:
        raise SystemExit(serve(Path(sys.argv[2]), int(sys.argv[3]), sys.argv[4] == "professor"))
