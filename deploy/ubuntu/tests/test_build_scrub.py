"""Unit tests for deploy/ubuntu/scrub.py (added 2026-10-13).

Run: py -3.12 -m unittest discover -s deploy/ubuntu/tests -p "test_build_*.py"
The private markers below are assembled from pieces so this file never carries them whole.
"""
import io
import sys
import tarfile
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import scrub  # noqa: E402

DRIVE = "C:" + "\\" + "Users"
MINI_IP = ".".join(["100", "64", "0", "99"])  # synthetic test address
PORT = "114" + "34"


def write(root: Path, rel: str, text: str = "", data: bytes | None = None) -> Path:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    if data is not None:
        p.write_bytes(data)
    else:
        p.write_text(text, encoding="utf-8", newline="\n")
    return p


def terms(findings):
    return sorted({f.term for f in findings})


class ScrubTermTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def scan(self, exceptions=None):
        return scrub.scan_paths([self.root], exceptions or [])

    def test_every_listed_term_is_caught_with_its_line(self):
        lines = [
            "clean line",
            "photo by patrick" + "-long here",
            "avatar_id: pat" + "_avatar_live",
            "author pat" + "-long",
            "custom-ja" + "xon-dart",
            "root = '" + DRIVE + "\\patri\\x'",
            'escaped = "C:' + '\\\\' + 'Users' + '\\\\' + 'x"',
            "forward = 'c:/users/x'",
            "wsl = '/mnt/c/" + "Users/x'",
            "host = 'pat@" + MINI_IP + "'",
            "sync = 'One" + "Drive'",
            "home = '~/." + "koda/x'",
            "url = 'http://127.0.0.1:" + PORT + "'",
            "file = 'mini" + "-token'",
            "key = 'id_ed" + "25519'",
            "-----BEGIN " + "OPENSSH PRIVATE KEY-----",
        ]
        write(self.root, "controller/x.py", "\n".join(lines) + "\n")
        found = self.scan()
        by_term = {}
        for f in found:
            by_term.setdefault(f.term, set()).add(int(f.where))
        expected = {"patrick-long": 2, "pat_avatar": 3, "pat-long": 4, "jaxon": 5, "/mnt/c/Users": 9,
                    "tailnet-address": 10, "OneDrive": 11, ".koda": 12, "11434": 13, "mini-token": 14,
                    "id_ed25519": 15, "BEGIN PRIVATE KEY": 16}
        for term, line in expected.items():
            self.assertIn(line, by_term.get(term, set()), term)
        self.assertEqual(by_term.get("C:\\Users"), {6, 7, 8})
        self.assertNotIn(1, {int(f.where) for f in found})

    def test_token_like_strings_next_to_token_or_key(self):
        write(self.root, "a.py", "\n".join([
            'api_key = "AbCdEf0123456789GhIjKlMnOpQrStUv"',  # gitleaks:allow synthetic test fixture
            '"token": "3f9a2c' + "7d" * 29 + '"',
            "x = 'ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2'",
            "max_tokens = 256",
            "key = hashlib.sha256(text.encode()).hexdigest()",
            'tokenizer = "Qwen/Qwen3-TTS-Tokenizer-12Hz"',
            'token_file = "~/.config/app/token"',
        ]) + "\n")
        hits = [int(f.where) for f in self.scan() if f.term == "token-like"]
        self.assertEqual(sorted(set(hits)), [1, 2, 3])
        for f in self.scan():  # the secret itself is never printed whole
            if f.term == "token-like":
                self.assertLessEqual(len(f.excerpt), 9)

    def test_binary_files_are_searched_and_reported_by_offset(self):
        write(self.root, "blob.bin", data=b"\x00\x01junk" + ("One" + "Drive").encode() + b"\x00")
        found = self.scan()
        self.assertEqual(terms(found), ["OneDrive"])
        self.assertTrue(found[0].where.startswith("@"))

    def test_face_like_binary_names(self):
        for name in ("IMG_4896.jpg", "pat_face.png", "selfie.heic", "x/patrick.mp4", "headshot-2.webp"):
            write(self.root, name, data=b"\x00\xff")
        for name in ("duke-dog.jpg", "shadow.svg", "face_imgs/00001.png", "compat-sheet.png"):
            write(self.root, name, data=b"\x00\xff")
        flagged = sorted(f.path for f in self.scan() if f.term == "face-name")
        self.assertEqual(flagged, ["IMG_4896.jpg", "headshot-2.webp", "pat_face.png", "selfie.heic", "x/patrick.mp4"])

    def test_models_json_default_port_is_the_only_builtin_exception(self):
        write(self.root, "config/models.json", '{\n  "ollama_url": "http://127.0.0.1:' + PORT + '",\n'
                                               '  "other": "http://127.0.0.1:' + PORT + '"\n}\n')
        write(self.root, "controller/gateway.py", 'URL = "http://127.0.0.1:' + PORT + '"\n')
        found = [(f.path, f.where) for f in self.scan() if f.term == "11434"]
        self.assertEqual(sorted(found), [("config/models.json", "3"), ("controller/gateway.py", "1")])

    def test_tar_members_are_scanned(self):
        inner = self.root / "inner.txt"
        inner.write_text("host " + MINI_IP + "\n", encoding="utf-8")
        tar_path = Path(self.tmp.name) / "app.tar"
        with tarfile.open(tar_path, "w") as tar:
            tar.add(inner, arcname="controller/inner.txt")
        inner.unlink()
        found = scrub.scan_paths([tar_path])
        self.assertEqual([(f.path, f.where, f.term) for f in found], [("app.tar!controller/inner.txt", "1", "tailnet-address")])

    def test_names_only_checks_payload_names(self):
        write(self.root, "payload/avatars/pat" + "_avatar/coords.pkl", data=b"\x00")
        write(self.root, "payload/models/kokoro/voices.bin", data=b"\x00" + ("One" + "Drive").encode())
        found = scrub.scan_paths([], [], names_only=[self.root / "payload"])
        self.assertEqual([f.term for f in found], ["pat_avatar"])  # names only: the content is not read


class ExceptionsFileTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "export"
        write(self.root, "deploy/ubuntu/CONTRACT.md", "laptop keeps " + PORT + "\nvault in One" + "Drive\n")
        self.exc = Path(self.tmp.name) / "scrub_exceptions.txt"

    def tearDown(self):
        self.tmp.cleanup()

    def test_exception_excuses_only_that_path_and_term(self):
        self.exc.write_text("# reviewed 2026-10-13\n"
                            "deploy/ubuntu/CONTRACT.md | 11434 | documents the laptop default port\n", encoding="utf-8")
        found = scrub.scan_paths([self.root], scrub.load_exceptions(self.exc))
        self.assertEqual(terms(found), ["OneDrive"])

    def test_glob_paths_work(self):
        self.exc.write_text("deploy/**/*.md | OneDrive | doc example\n", encoding="utf-8")
        found = scrub.scan_paths([self.root], scrub.load_exceptions(self.exc))
        self.assertEqual(terms(found), ["11434"])

    def test_dist_exception_holds_alone_and_inside_the_export(self):
        write(self.root, "dist/assets/a.js", "x='One" + "Drive'\n")
        self.exc.write_text("assets/*.js | OneDrive | bundled library string\n"
                            "deploy/ubuntu/CONTRACT.md | OneDrive | doc\n"
                            "deploy/ubuntu/CONTRACT.md | 11434 | doc\n", encoding="utf-8")
        exc = scrub.load_exceptions(self.exc)
        self.assertEqual(scrub.scan_paths([self.root], exc), [])               # inside the export
        self.assertEqual(scrub.scan_paths([self.root / "dist"], exc), [])      # the dist alone

    def test_missing_reason_or_unknown_term_is_rejected(self):
        for bad in ("deploy/ubuntu/CONTRACT.md | 11434 |\n", "deploy/ubuntu/CONTRACT.md | 11434\n",
                    "deploy/ubuntu/CONTRACT.md | port | why\n"):
            self.exc.write_text(bad, encoding="utf-8")
            with self.assertRaises(ValueError):
                scrub.load_exceptions(self.exc)

    def test_cli_exit_codes(self):
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(scrub.main([str(self.root), "--exceptions", str(self.exc)]), 1)
        self.assertIn("CONTRACT.md:1: 11434", out.getvalue())
        self.exc.write_text("deploy/ubuntu/CONTRACT.md | 11434 | port doc\n"
                            "deploy/ubuntu/CONTRACT.md | OneDrive | vault doc\n", encoding="utf-8")
        with redirect_stdout(io.StringIO()):
            self.assertEqual(scrub.main([str(self.root), "--exceptions", str(self.exc)]), 0)
        self.exc.write_text("nonsense line\n", encoding="utf-8")
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            self.assertEqual(scrub.main([str(self.root), "--exceptions", str(self.exc)]), 2)

    def test_contains_scope_excuses_only_the_reviewed_line(self):  # added 2026-10-14
        write(self.root, "controller/governor.py",
              'MODEL_DEFAULTS = {"ollama_url": "http://127.0.0.1:' + PORT + '"}\n'
              'URL = "http://127.0.0.1:' + PORT + '/api/chat"\n')
        self.exc.write_text('controller/governor.py | 11434 | contract 5 default | contains: MODEL_DEFAULTS = {"ollama_url"\n',
                            encoding="utf-8")
        found = [(f.path, f.where) for f in scrub.scan_paths([self.root], scrub.load_exceptions(self.exc))
                 if f.path.startswith("controller/")]
        self.assertEqual(found, [("controller/governor.py", "2")])  # the new hard-coded use still fails
        for bad in ("a.py | 11434 | why | contains:\n", "a.py | 11434 | why | match: x\n", "a.py | 11434 | why | c: x | y\n"):
            self.exc.write_text(bad, encoding="utf-8")
            with self.assertRaises(ValueError):
                scrub.load_exceptions(self.exc)

    def test_contains_scope_never_excuses_a_binary_hit_or_a_name(self):
        write(self.root, "x/blob.bin", data=b"\x00" + ("One" + "Drive").encode())
        write(self.root, "x/One" + "Drive.txt", "clean\n")
        self.exc.write_text("x/* | OneDrive | doc | contains: One" + "Drive\n", encoding="utf-8")
        found = scrub.scan_paths([self.root / "x"], scrub.load_exceptions(self.exc))
        self.assertEqual(sorted(f.where for f in found), ["@1", "name"])


class ReviewedExceptionsTests(unittest.TestCase):
    """The real deploy/ubuntu/scrub_exceptions.txt (added 2026-10-14)."""

    def setUp(self):
        self.exceptions = scrub.load_exceptions(scrub.DEFAULT_EXCEPTIONS)  # a malformed line raises here

    def test_only_port_exceptions_and_every_one_has_a_reason(self):
        self.assertTrue(self.exceptions, "scrub_exceptions.txt is missing or empty")
        for e in self.exceptions:
            self.assertEqual(e.term, "11434", f"{e.glob}: only the port may be excused, never a name, path or key")
            self.assertGreater(len(e.reason), 20, e.glob)
        raw = scrub.DEFAULT_EXCEPTIONS.read_bytes()
        self.assertTrue(raw.isascii())
        self.assertNotIn(b"\r\n", raw)

    def test_true_positives_survive_the_reviewed_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write(root, "controller/governor.py", 'x = "http://127.0.0.1:' + PORT + '/api/generate"\n')
            write(root, "controller/edge.py", 'ollama_url: str = "http://127.0.0.1:' + PORT + '"\n'
                                              "home = '" + DRIVE + "\\someone'\n")
            write(root, "deploy/ubuntu/CONTRACT.md", "plan at " + DRIVE + "\\someone\\plan.md\n")
            write(root, "probe.py", "x = 'mini" + "-token'\n")
            found = sorted((f.path, f.where, f.term) for f in scrub.scan_paths([root], self.exceptions))
        self.assertEqual(found, [("controller/edge.py", "2", "C:\\Users"), ("controller/governor.py", "1", "11434"),
                                 ("deploy/ubuntu/CONTRACT.md", "1", "C:\\Users"), ("probe.py", "1", "mini-token")])


if __name__ == "__main__":
    unittest.main()
