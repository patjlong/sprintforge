"""Real GTK chooser/progress/error checks. Run on Linux under xvfb-run; no station is started."""
import argparse
import os
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app_launcher

try:
    import gi
    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")
    from gi.repository import Gdk, GLib, Gtk
    GTK = bool(os.environ.get("DISPLAY"))
except (ImportError, ValueError):
    GTK = False


@unittest.skipUnless(GTK, "GTK with a test display required (xvfb-run)")
class LauncherWindowTests(unittest.TestCase):
    def exercise(self, initial_role, chosen_role, failure):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            receipt = root / "called.txt"
            worker = root / "fake_controller.py"
            worker.write_text("import pathlib,sys,time\n"
                + f"pathlib.Path({str(receipt)!r}).write_text(' '.join(sys.argv[1:]))\n"
                + "print('Loading models: please wait', flush=True)\ntime.sleep(0.6)\n"
                + f"print({failure!r}, flush=True)\nraise SystemExit(1)\n")
            args = argparse.Namespace(home=str(root), python=sys.executable, controller=str(worker),
                                      role=initial_role, wait=5)
            failures, ticks = [], [0]
            observed = {"progress": False}

            def descendants(widget):
                yield widget
                if isinstance(widget, Gtk.Container):
                    for child in widget.get_children():
                        yield from descendants(child)

            def capture(window, name):
                destination = os.environ.get("SF_LAUNCHER_SCREENSHOTS")
                if destination:
                    folder = Path(destination)
                    folder.mkdir(parents=True, exist_ok=True)
                    width, height = window.get_size()
                    pixels = Gdk.pixbuf_get_from_window(window.get_window(), 0, 0, width, height)
                    pixels.savev(str(folder / (name + ".png")), "png", [], [])

            def inspect():
                ticks[0] += 1
                windows = [w for w in Gtk.Window.list_toplevels() if w.get_visible()]
                if not windows:
                    return ticks[0] < 50
                window = windows[0]
                try:
                    widgets = list(descendants(window))
                    buttons = {w.get_label(): w for w in widgets if isinstance(w, Gtk.Button)}
                    if ticks[0] == 1 and initial_role is None:
                        self.assertFalse(receipt.exists(), "chooser must not start services before a choice")
                        self.assertTrue(buttons["Student"].get_mapped())
                        self.assertTrue(buttons["Professor"].get_mapped())
                        capture(window, "chooser")
                        buttons[chosen_role.title()].emit("clicked")
                        return True
                    buffers = [w.get_buffer() for w in widgets if isinstance(w, Gtk.TextView)]
                    text = "".join(b.get_text(b.get_start_iter(), b.get_end_iter(), True) for b in buffers)
                    if "Loading models" in text and failure not in text:
                        observed["progress"] = True
                        capture(window, "startup-progress")
                    if failure in text and buttons["Close"].get_sensitive():
                        self.assertTrue(observed["progress"], "progress was visible before the failure")
                        self.assertIn("--" + chosen_role, receipt.read_text())
                        self.assertTrue(any(isinstance(w, Gtk.Label) and "could not open" in w.get_text() for w in widgets))
                        def finish():
                            capture(window, "startup-error-" + chosen_role)
                            window.destroy()
                            return False
                        GLib.timeout_add(150, finish)
                        return False
                    self.assertLess(ticks[0], 50, "startup did not produce a persistent error window")
                except Exception as exc:
                    failures.append(exc)
                    window.destroy()
                    return False
                return True

            GLib.timeout_add(100, inspect)
            self.assertEqual(app_launcher.gtk_window(args), 1)
            if failures:
                raise failures[0]
            self.assertTrue(receipt.exists())

    def test_chooser_student_shows_model_progress_then_port_error(self):
        self.exercise(None, "student", "FAIL: port 38110 belongs to another station")

    def test_chooser_professor_shows_model_progress_then_gpu_error(self):
        self.exercise(None, "professor", "FAIL: GPU busy or out of memory")

    def test_direct_shortcut_skips_chooser_and_keeps_model_failure_visible(self):
        self.exercise("student", "student", "FAIL: model did not finish loading")


if __name__ == "__main__":
    unittest.main()
