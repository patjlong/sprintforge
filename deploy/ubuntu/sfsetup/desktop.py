"""Team desktop shortcuts. Credentials stay in the team's private browser handoff."""
import os
import shutil
import subprocess


def exec_arg(value):
    # Desktop Entry Exec quoting, followed by string-value backslash escaping.
    value = str(value).replace("%", "%%")
    for char in ("\\", '"', "`", "$"):
        value = value.replace(char, "\\" + char)
    return '"' + value.replace("\\", "\\\\") + '"'


def desktop_dir():
    tool = shutil.which("xdg-user-dir")
    if tool:
        try:
            result = subprocess.run([tool, "DESKTOP"], capture_output=True, text=True, timeout=5)
            path = result.stdout.strip()
            if result.returncode == 0 and os.path.isabs(path) and path != os.path.expanduser("~"):
                return path
        except (OSError, subprocess.SubprocessError):
            pass
    return os.path.join(os.path.expanduser("~"), "Desktop")


def install(ctx):
    if ctx.opts.no_systemd or not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        return []
    appdir = os.path.join(os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share"), "applications")
    folders = [appdir, desktop_dir()]
    paths = []
    entry_py = os.path.join(ctx.paths.app_current, "controller", "app_window.py")
    if ctx.dry:
        ctx.dry_note("install SprintForge app-grid entry with its Professor action")
    elif os.path.isfile(entry_py):
        import importlib.util
        import sys
        from pathlib import Path
        spec = importlib.util.spec_from_file_location("sprintforge_app_entry", entry_py)
        module = importlib.util.module_from_spec(spec)
        sys.path.insert(0, os.path.dirname(entry_py))
        try:
            spec.loader.exec_module(module)
        finally:
            sys.path.pop(0)
        paths.append(str(module.install_entry(Path(ctx.paths.root), Path(appdir))))
    for view in ("student", "professor"):
        text = ("[Desktop Entry]\nType=Application\nVersion=1.0\n"
                "Name=SprintForge %s\nComment=Open SprintForge %s View\n"
                "Exec=%s app --%s\nIcon=%s\nTerminal=false\nStartupWMClass=SprintForge-%s\n"
                "Categories=Education;\nStartupNotify=false\n" %
                (view.title(), view.title(), exec_arg(os.path.join(ctx.paths.bin, "sfctl")), view,
                 os.path.join(ctx.paths.root, "share", "sprintforge.png"), view.title()))
        for folder in folders:
            ctx.mkdir(folder)
            path = os.path.join(folder, "sprintforge-%s.desktop" % view)
            ctx.write(path, text, 0o755, what="desktop shortcut")
            paths.append(path)
            gio = shutil.which("gio")
            if not ctx.dry and gio:
                try:
                    subprocess.run([gio, "set", path, "metadata::trusted", "true"], timeout=5,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                except (OSError, subprocess.SubprocessError):
                    pass
    ctx.report.step("install", "desktop-shortcuts", "dry-run" if ctx.dry else "done",
                    "SprintForge Student and SprintForge Professor (one shared professor sign-in)")
    return paths
