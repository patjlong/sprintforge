"""Small system-GTK role chooser and visible startup log. No browser or model dependencies."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import queue
import shutil
import subprocess
import sys
import threading


def worker_command(python: str, controller: str, role: str, wait: float) -> list[str]:
    if role not in ("student", "professor"):
        raise ValueError("Choose Student or Professor first.")
    return [python, "-u", "-B", controller, "app", "--" + role, "--startup-worker", "--wait", str(wait)]


def launch(home: Path, role: str | None, wait: float) -> int:
    args = ["--home", str(home), "--python", sys.executable, "--controller", str(Path(__file__).with_name("sfctl.py")),
            "--wait", str(wait)]
    if role:
        args += ["--role", role]
    system_python = "/usr/bin/python3" if Path("/usr/bin/python3").is_file() else (shutil.which("python3") or sys.executable)
    command = [system_python, "-B", str(Path(__file__).resolve()), *args]
    result = subprocess.run(command, check=False)
    if result.returncode != 78:
        return result.returncode
    # GTK is optional. A terminal still shows both the chooser and every startup error.
    terminal_command = [system_python, "-B", str(Path(__file__).resolve()), "--terminal", *args]
    for name, prefix in (("ptyxis", ["--new-window", "--"]), ("gnome-terminal", ["--wait", "--"]),
                         ("x-terminal-emulator", ["-e"])):
        executable = shutil.which(name)
        if executable:
            return subprocess.call([executable, *prefix, *terminal_command])
    message = "SprintForge could not open its startup window. Open a terminal and run sprintforge app."
    print(message, flush=True)
    notify = shutil.which("notify-send")
    if notify:
        subprocess.run([notify, "--urgency=critical", "--expire-time=0", "SprintForge", message], check=False)
    return 1


def terminal(args) -> int:
    role = args.role
    if role is None:
        print("SprintForge: choose a window\n1. Student\n2. Professor", flush=True)
        selected = input("Enter 1 or 2 (anything else closes): ").strip()
        role = {"1": "student", "2": "professor"}.get(selected)
        if role is None:
            return 0
    print("Opening SprintForge " + role.title() + ". Models can take several minutes to load.", flush=True)
    result = subprocess.call(worker_command(args.python, args.controller, role, args.wait))
    if result:
        input("SprintForge could not start. Read the error above. Press Enter to close. ")
    return result


def gtk_window(args) -> int:
    try:
        import gi
        gi.require_version("Gtk", "3.0")
        gi.require_version("Gdk", "3.0")
        from gi.repository import Gdk, GdkPixbuf, GLib, Gtk
        initialized = Gtk.init_check()
        if not (initialized[0] if isinstance(initialized, tuple) else initialized):
            return 78
    except (ImportError, ValueError):
        return 78
    css = Gtk.CssProvider()
    css.load_from_data(b"""
        window { background: #450084; color: #ffffff; }
        label { color: #ffffff; }
        .heading { font-size: 30px; font-weight: bold; }
        .role { background: #CBB677; color: #450084; border: 2px solid #CBB677;
                border-radius: 8px; padding: 26px 38px; font-size: 24px; font-weight: bold; }
        .role label { color: #450084; }
        .role:hover { background: #e2d4ae; }
        .close-button { background: #450084; border: 1px solid #CBB677; color: #ffffff; padding: 8px; }
        .close-button label { color: #ffffff; }
        .close-button:disabled { opacity: 0.55; }
        button:focus { outline: 3px solid #ffffff; outline-offset: 3px; }
        textview text { background: #ffffff; color: #251735; }
    """)
    Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
    window = Gtk.Window(title="SprintForge")
    window.set_wmclass("SprintForge", "SprintForge")
    window.set_default_size(640, 440)
    window.set_position(Gtk.WindowPosition.CENTER)
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=20)
    box.set_border_width(32)
    window.add(box)
    icon = Path(args.home) / "share/sprintforge.png"
    if not icon.is_file():
        icon = Path(__file__).resolve().parents[1] / "deploy/ubuntu/sfsetup/sprintforge.png"
    if icon.is_file():
        window.set_icon_from_file(str(icon))
        box.pack_start(Gtk.Image.new_from_pixbuf(GdkPixbuf.Pixbuf.new_from_file_at_scale(str(icon), 96, 96, True)), False, False, 0)
    heading = Gtk.Label(label="SprintForge")
    heading.get_style_context().add_class("heading")
    box.pack_start(heading, False, False, 0)
    status = Gtk.Label(label="Choose your window")
    status.set_line_wrap(True)
    box.pack_start(status, False, False, 0)
    choices = Gtk.Box(spacing=24, homogeneous=True)
    box.pack_start(choices, False, False, 0)
    spin = Gtk.Spinner()
    box.pack_start(spin, False, False, 0)
    log = Gtk.TextView(editable=False, cursor_visible=False)
    log.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
    scroll = Gtk.ScrolledWindow()
    scroll.set_min_content_height(180)
    scroll.set_no_show_all(True)
    scroll.add(log)
    box.pack_start(scroll, True, True, 0)
    close = Gtk.Button(label="Close")
    close.get_style_context().add_class("close-button")
    close.connect("clicked", lambda *_: window.destroy())
    box.pack_start(close, False, False, 0)
    events = queue.Queue()
    running, result = [False], [0]

    def poll():
        while not events.empty():
            kind, value = events.get_nowait()
            if kind == "line":
                buffer = log.get_buffer()
                buffer.insert(buffer.get_end_iter(), value)
                log.scroll_to_iter(buffer.get_end_iter(), 0, False, 0, 0)
            else:
                running[0], result[0] = False, value
                spin.stop()
                close.set_sensitive(True)
                if value == 0:
                    window.destroy()
                else:
                    status.set_text("SprintForge could not open. Read the error below, then close this window.")
                return False
        return True

    def start(_button, role):
        if running[0]:
            return
        running[0] = True
        choices.hide()
        scroll.set_no_show_all(False)
        scroll.show_all()
        close.set_sensitive(False)
        status.set_text("Opening " + role.title() + ". Loading models can take several minutes. Keep this window open.")
        spin.start()

        def work():
            try:
                proc = subprocess.Popen(worker_command(args.python, args.controller, role, args.wait),
                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                    text=True, encoding="utf-8", errors="replace")
                for line in proc.stdout:
                    events.put(("line", line))
                proc.stdout.close()
                events.put(("exit", proc.wait()))
            except OSError as exc:
                events.put(("line", str(exc) + "\n"))
                events.put(("exit", 1))
        threading.Thread(target=work, daemon=True).start()
        GLib.timeout_add(100, poll)

    for role in ("student", "professor"):
        button = Gtk.Button(label=role.title())
        button.get_style_context().add_class("role")
        button.connect("clicked", start, role)
        choices.pack_start(button, True, True, 0)
    window.connect("delete-event", lambda *_: running[0])
    window.connect("destroy", lambda *_: Gtk.main_quit())
    window.show_all()
    scroll.hide()
    if args.role:
        GLib.idle_add(start, None, args.role)
    Gtk.main()
    return result[0]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--home", required=True)
    parser.add_argument("--python", required=True)
    parser.add_argument("--controller", required=True)
    parser.add_argument("--role", choices=("student", "professor"))
    parser.add_argument("--wait", type=float, default=300)
    parser.add_argument("--terminal", action="store_true")
    args = parser.parse_args()
    return terminal(args) if args.terminal else gtk_window(args)


if __name__ == "__main__":
    raise SystemExit(main())
