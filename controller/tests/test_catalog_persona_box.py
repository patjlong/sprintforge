"""Professor Duke's availability, the disclosure flags in the student setup, and the box's image route (2026-10-14).

    py -3.12 controller/tests/test_catalog_persona_box.py

- prof_duke (render lipsync, backend_avatar_id prof_duke_mt) is listed, choosable and found only on box-like profiles
  or when upstream/data/avatars/prof_duke_mt exists in the app folder. On a laptop without it, picking it is impossible.
- interview.setup() forwards "synthetic" and an explicit "disclosure": false (and a disclosure string) to the student
  page, and nothing for an avatar whose entry carries none of them.
- On box-like profiles /catalog/avatar/image never serves the photo a custom avatar was made from: a generated
  preview or a preset's picture, else 404.

No network: the image route is served by the real Handler on an ephemeral loopback port with a stub gateway.
"""

from __future__ import annotations

import json
import sys
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from sfenv import FakeRoute, SFTestCase, make_root  # noqa: E402

import gateway  # noqa: E402
import interview  # noqa: E402
from catalog import Catalog  # noqa: E402
from decision import DecisionModel  # noqa: E402

BOX_LIKE = ("box", "laptop8g")
PHOTO = b"\xff\xd8\xff\xe0 the uploaded photo of a real person"
PREVIEW = b"\x89PNG\r\n\x1a\n the drawn preview"


def with_duke_folder(root: Path) -> Path:
    (root / "upstream" / "data" / "avatars" / "prof_duke_mt").mkdir(parents=True)
    return root


def make_engine(root: Path):
    quiet = lambda *a, **k: None  # noqa: E731
    catalog = Catalog(root, quiet)
    engine = interview.InterviewEngine(root, DecisionModel(route=FakeRoute()), lambda system, user, tokens: "", quiet, quiet, quiet, catalog,
                                       moves={"enabled": False})
    return engine, catalog


def ids(catalog: Catalog) -> list[str]:
    return [avatar["id"] for avatar in catalog.avatars()]


class DukeAvailabilityTests(SFTestCase):
    def test_a_laptop_without_his_folder_does_not_offer_him(self):
        engine, catalog = make_engine(make_root(self.tmp))
        self.assertEqual(ids(catalog), ["duke-dog", "duke-dog-pixel", "shadow"])   # the other presets are untouched
        with self.assertRaises(ValueError):
            catalog.avatar("prof_duke")
        with self.assertRaises(ValueError):
            engine.set_config({"avatar_id": "prof_duke"})        # picking him is impossible
        self.assertEqual(engine.get_config()["avatar_id"], "shadow")

    def test_a_laptop_with_his_folder_offers_him(self):
        engine, catalog = make_engine(with_duke_folder(make_root(self.tmp)))
        self.assertEqual(ids(catalog), ["duke-dog", "duke-dog-pixel", "shadow", "prof_duke"])
        self.assertEqual(catalog.avatar("prof_duke")["backend_avatar_id"], "prof_duke_mt")
        self.assertEqual(engine.set_config({"avatar_id": "prof_duke"})["avatar_id"], "prof_duke")
        self.assertEqual(engine.setup()["avatar"]["id"], "prof_duke")

    def test_a_file_named_prof_duke_is_not_the_folder(self):
        root = make_root(self.tmp)
        (root / "upstream" / "data" / "avatars").mkdir(parents=True)
        (root / "upstream" / "data" / "avatars" / "prof_duke_mt").write_text("not a folder", encoding="utf-8")
        self.assertNotIn("prof_duke", ids(Catalog(root, lambda *a: None)))

    def test_box_like_profiles_offer_him_without_the_folder(self):
        for profile in BOX_LIKE:
            with self.subTest(profile=profile):
                self.set_env(SF_PROFILE=profile)
                engine, catalog = make_engine(make_root(self.tmp / profile))
                self.assertIn("prof_duke", ids(catalog))
                self.assertEqual(engine.get_config()["avatar_id"], "prof_duke")   # the box default (contract section 8)
                self.assertEqual(engine.set_config({"avatar_id": "prof_duke"})["avatar_id"], "prof_duke")

    def test_a_stored_choice_he_cannot_serve_falls_back(self):
        """A config saved on the box and copied to a laptop must not break the student page."""
        root = make_root(self.tmp)
        (root / "runtime" / "interview-config.json").write_text(json.dumps({"course_id": "cis-999", "exam_id": "oral", "questions": 3,
                                                                           "avatar_id": "prof_duke"}), encoding="utf-8")
        engine, _ = make_engine(root)
        self.assertEqual(engine.get_config()["avatar_id"], "shadow")
        self.assertEqual(engine.setup()["avatar"]["id"], "shadow")
        with_duke_folder(root)
        self.assertEqual(engine.get_config()["avatar_id"], "prof_duke")   # back when his folder is there

    def test_a_deleted_custom_avatar_falls_back_too(self):
        root = make_root(self.tmp)
        (root / "runtime" / "interview-config.json").write_text(json.dumps({"course_id": "cis-999", "exam_id": "oral", "avatar_id": "gone"}), encoding="utf-8")
        engine, _ = make_engine(root)
        self.assertEqual(engine.get_config()["avatar_id"], "shadow")

    def test_a_custom_avatar_is_listed_as_before(self):
        _, catalog = make_engine(make_root(self.tmp))
        catalog.create_avatar({"consent": True, "name": "Jane Pixel", "kind": "pixel"})
        self.assertIn("jane-pixel", ids(catalog))

    def test_the_preset_check_is_generic_but_only_for_lipsync_presets(self):
        _, catalog = make_engine(make_root(self.tmp))
        self.assertTrue(catalog.preset_offered({"id": "x", "render": "pixel", "backend_avatar_id": "nowhere"}))
        self.assertTrue(catalog.preset_offered({"id": "x", "render": "lipsync"}))
        self.assertFalse(catalog.preset_offered({"id": "x", "render": "lipsync", "backend_avatar_id": "nowhere"}))
        self.assertFalse(catalog.preset_offered({"id": "x", "render": "lipsync", "backend_avatar_id": "../nowhere"}))


class SetupFlagsTests(SFTestCase):
    def setup_avatar(self, entry: dict | None = None, avatar_id: str = "shadow") -> dict:
        root = with_duke_folder(make_root(self.tmp))
        if entry is not None:
            path = root / "config" / "avatars.json"
            data = json.loads(path.read_text(encoding="utf-8"))
            data["avatars"].append({"kind": "preset", "render": "static", "image": "config/avatars/shadow.svg", "voice": "af_heart", "status": "ready", **entry})
            path.write_text(json.dumps(data), encoding="utf-8")
            avatar_id = entry["id"]
        engine, _ = make_engine(root)
        engine.set_config({"avatar_id": avatar_id})
        return engine.setup()["avatar"]

    def test_duke_forwards_his_label_and_the_synthetic_flag(self):
        avatar = self.setup_avatar(avatar_id="prof_duke")
        self.assertEqual(avatar["disclosure"], "AI-generated persona, not a real person")
        self.assertIs(avatar["synthetic"], True)
        self.assertEqual(avatar["backend_avatar_id"], "prof_duke_mt")

    def test_an_explicit_false_reaches_the_student_page(self):
        avatar = self.setup_avatar({"id": "quiet", "name": "Quiet", "synthetic": True, "disclosure": False})
        self.assertIs(avatar["disclosure"], False)
        self.assertIs(avatar["synthetic"], True)

    def test_synthetic_alone_is_forwarded(self):
        avatar = self.setup_avatar({"id": "synth", "name": "Synth", "synthetic": True})
        self.assertIs(avatar["synthetic"], True)
        self.assertNotIn("disclosure", avatar)

    def test_synthetic_false_is_forwarded_as_false(self):
        avatar = self.setup_avatar({"id": "real", "name": "Real", "synthetic": False})
        self.assertIs(avatar["synthetic"], False)

    def test_an_avatar_with_no_flags_gets_none(self):
        avatar = self.setup_avatar()   # the guest examiner: the setup is what it always was
        self.assertEqual(set(avatar), {"id", "name", "render", "backend_avatar_id", "image_url", "status", "cutout"})
        for odd in (True, "", "   ", None):
            self.assertNotIn("disclosure", interview.InterviewEngine._disclosure_flags({"disclosure": odd}), repr(odd))
        self.assertEqual(interview.InterviewEngine._disclosure_flags({"disclosure": " text ", "synthetic": "yes"}),
                         {"disclosure": " text ", "synthetic": False})   # only a real true counts as synthetic


class ImageRouteTests(SFTestCase):
    def root_with_custom_avatar(self, base: Path | None = None) -> tuple[Path, Catalog]:
        root = make_root(base or self.tmp)
        (root / "config" / "avatars" / "duke-dog.jpg").write_bytes(b"\xff\xd8 the preset picture")
        catalog = Catalog(root, lambda *a: None)
        made = catalog.create_avatar({"consent": True, "name": "Jane Pixel", "kind": "pixel"})
        photo = root / "runtime" / "avatars" / made["id"] / "photo.jpg"
        photo.write_bytes(PHOTO)
        made.setdefault("files", {})["photo"] = "photo.jpg"
        catalog._save_avatar(made)
        return root, catalog

    def test_the_laptop_still_serves_the_photo_when_there_is_no_preview(self):
        _, catalog = self.root_with_custom_avatar()
        self.assertEqual(catalog.avatar_image("jane-pixel"), (PHOTO, "image/jpeg"))

    def test_box_like_never_serves_the_uploaded_photo(self):
        for profile in BOX_LIKE:
            with self.subTest(profile=profile):
                self.set_env(SF_PROFILE=profile)
                root, catalog = self.root_with_custom_avatar(self.tmp / profile)
                with self.assertRaises(FileNotFoundError):    # a pixel avatar with no preview: 404, not the photo
                    catalog.avatar_image("jane-pixel")
                preview = root / "runtime" / "avatars" / "jane-pixel" / "pixel" / "preview.png"
                preview.parent.mkdir(parents=True)
                preview.write_bytes(PREVIEW)
                self.assertEqual(catalog.avatar_image("jane-pixel"), (PREVIEW, "image/png"))   # the drawn preview is fine

    def test_box_like_serves_preset_pictures_and_the_silhouette(self):
        self.set_env(SF_PROFILE="box")
        _, catalog = self.root_with_custom_avatar()
        self.assertEqual(catalog.avatar_image("duke-dog"), (b"\xff\xd8 the preset picture", "image/jpeg"))
        body, content_type = catalog.avatar_image("prof_duke")   # no portrait in this folder: the silhouette
        self.assertEqual(content_type, "image/svg+xml")
        body, content_type = catalog.avatar_image("shadow")
        self.assertEqual(content_type, "image/svg+xml")

    def test_box_like_never_serves_a_lipsync_custom_photo_either(self):
        self.set_env(SF_PROFILE="laptop8g")
        _, catalog = self.root_with_custom_avatar()
        # a lip-sync custom avatar written by hand (the box neither builds nor lists one, but its folder could exist)
        folder = catalog.custom_dir / "jane-lipsync"
        folder.mkdir()
        (folder / "photo.jpg").write_bytes(PHOTO)
        (folder / "avatar.json").write_text(json.dumps({"id": "jane-lipsync", "name": "Jane", "kind": "custom", "render": "lipsync",
                                                        "files": {"photo": "photo.jpg"}}), encoding="utf-8")
        with self.assertRaises(FileNotFoundError):
            catalog.avatar_image("jane-lipsync")

    def test_the_route_answers_404_on_the_box(self):
        self.set_env(SF_PROFILE="box")
        _, catalog = self.root_with_custom_avatar()

        class Stub:
            internal = gateway.InternalSecret(enabled=False)   # this test is about the route, not the secret

        stub = Stub()
        stub.catalog, stub.interview = catalog, None   # do_GET reads the interview engine first; this route never uses it
        handler = type("TestHandler", (gateway.Handler,), {"gateway": stub})
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(lambda: (server.shutdown(), server.server_close(), thread.join(5)))
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        base = f"http://127.0.0.1:{server.server_address[1]}"
        with self.assertRaises(urllib.error.HTTPError) as caught:
            opener.open(base + "/catalog/avatar/image?id=jane-pixel", timeout=10)
        self.assertEqual(caught.exception.code, 404)
        self.assertNotIn(PHOTO, caught.exception.read())
        with opener.open(base + "/catalog/avatar/image?id=duke-dog", timeout=10) as response:
            self.assertEqual(response.status, 200)


if __name__ == "__main__":
    unittest.main(verbosity=2)
