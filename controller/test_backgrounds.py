import io
import json
import tempfile
import unittest
import threading
from pathlib import Path

from PIL import Image

from catalog import Catalog
from interview import InterviewEngine


def png_bytes(size=(64, 36), color=(90, 40, 120)):
    out = io.BytesIO()
    Image.new('RGB', size, color).save(out, format='PNG')
    return out.getvalue()


class BackgroundCatalogTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / 'config/backgrounds').mkdir(parents=True)
        (self.root / 'config/backgrounds/room.jpg').write_bytes(b'jpeg')
        (self.root / 'config/backgrounds.json').write_text(json.dumps({'backgrounds': [
            {'id': 'room', 'name': 'Room', 'kind': 'preset', 'image': 'config/backgrounds/room.jpg'}]}))
        (self.root / 'config/avatars.json').write_text(json.dumps({'avatars': [
            {'id': 'pix', 'name': 'Pix', 'kind': 'preset', 'render': 'pixel'},
            {'id': 'photo', 'name': 'Photo', 'kind': 'preset', 'render': 'static'}]}))
        self.catalog = Catalog(self.root, lambda *args: None)

    def test_presets_and_uploads_are_listed_with_image_urls(self):
        made = self.catalog.create_background('My Office', png_bytes())
        rows = {row['id']: row for row in self.catalog.backgrounds()}
        self.assertEqual(set(rows), {'room', made['id']})
        self.assertTrue(rows['room']['image_url'].startswith('/gw/catalog/background/image?id=room'))
        body, kind = self.catalog.background_image(made['id'])
        self.assertEqual(kind, 'image/jpeg')
        self.assertEqual(Image.open(io.BytesIO(body)).format, 'JPEG')  # PNG upload saved as an upright JPEG

    def test_names_do_not_collide_with_presets(self):
        self.assertEqual(self.catalog.create_background('Room', png_bytes())['id'], 'room-2')

    def test_delete_custom_only(self):
        made = self.catalog.create_background('Temp', png_bytes())
        self.catalog.delete_background(made['id'])
        self.assertNotIn(made['id'], [row['id'] for row in self.catalog.backgrounds()])
        for value in ('room', '../config', '', 'missing'):
            with self.assertRaises(ValueError):
                self.catalog.delete_background(value)

    def test_public_background_falls_back_to_plain_stage(self):
        self.assertIsNone(self.catalog.background_public('none'))
        self.assertIsNone(self.catalog.background_public('deleted-upload'))
        self.assertEqual(self.catalog.background_public('room')['name'], 'Room')

    def test_station_switch_for_the_browser_key(self):
        from unittest import mock
        for value, expected in (('', True), ('1', True), ('0', False), ('off', False), (' False ', False), ('no', False)):
            with mock.patch.dict('os.environ', {'SF_BACKDROP_KEY': value}):
                self.assertIs(self.catalog.background_public('room')['key'], expected, value)
                self.assertIs({r['id']: r for r in self.catalog.backgrounds()}['room']['key'], expected, value)
        with mock.patch.dict('os.environ', {}, clear=False):
            import os
            os.environ.pop('SF_BACKDROP_KEY', None)
            self.assertIs(self.catalog.background_public('room')['key'], True)  # unset: on

    def test_cutout_flags(self):
        self.assertTrue(self.catalog.has_cutout({'id': 'pix', 'render': 'pixel'}))
        self.assertFalse(self.catalog.has_cutout({'id': 'photo', 'render': 'static'}))
        rig = self.root / 'upstream/web/public/avatars/dog-puppet'
        rig.mkdir(parents=True)
        (rig / 'puppet.json').write_text(json.dumps({'files': {}}))
        self.assertFalse(self.catalog.has_cutout({'id': 'dog', 'render': 'puppet'}))
        (rig / 'puppet.json').write_text(json.dumps({'files': {}, 'files_cutout': {'base': 'base-cutout.png'}}))
        self.assertTrue(self.catalog.has_cutout({'id': 'dog', 'render': 'puppet'}))

    def test_see_through_still_is_a_cutout_only_for_presets(self):
        self.assertTrue(self.catalog.has_cutout({'id': 'shadow', 'kind': 'preset', 'render': 'static', 'cutout': True}))
        self.assertFalse(self.catalog.has_cutout({'id': 'up', 'kind': 'custom', 'render': 'static', 'cutout': True}))
        self.assertFalse(self.catalog.has_cutout({'id': 'photo', 'kind': 'preset', 'render': 'static', 'cutout': 'yes'}))


class ShippedGuestExaminerTests(unittest.TestCase):
    """The Guest examiner silhouette stands in the exam room instead of an oval cut from its own box."""
    ROOT = Path(__file__).resolve().parents[1]

    def test_guest_examiner_is_drawn_see_through(self):
        presets = json.loads((self.ROOT / 'config/avatars.json').read_text(encoding='utf-8'))['avatars']
        shadow = next(a for a in presets if a['id'] == 'shadow')
        self.assertTrue(Catalog(self.ROOT, lambda *args: None).has_cutout(shadow))
        svg = (self.ROOT / shadow['image']).read_text(encoding='utf-8')
        self.assertNotIn('<rect', svg)  # no opaque full-frame backdrop
        self.assertIn('stop-opacity="0"', svg)  # the glow behind the figure fades out to nothing


class BackgroundConfigTests(unittest.TestCase):
    def test_config_saves_and_validates_background(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        (root / 'config/backgrounds').mkdir(parents=True)
        (root / 'config/backgrounds.json').write_text(json.dumps({'backgrounds': [
            {'id': 'room', 'name': 'Room', 'kind': 'preset', 'image': 'config/backgrounds/room.jpg'}]}))
        catalog = Catalog(root, lambda *args: None)
        engine = InterviewEngine.__new__(InterviewEngine)
        engine.lock = threading.RLock()
        engine.catalog = catalog
        engine.config_path = root / 'interview-config.json'
        self.assertEqual(engine.get_config()['background_id'], 'none')
        saved = engine.set_config({'background_id': 'room', 'background_soft': True})
        self.assertEqual((saved['background_id'], saved['background_soft']), ('room', True))
        self.assertEqual(json.loads(engine.config_path.read_text())['background_id'], 'room')  # survives a restart
        with self.assertRaises(ValueError):
            engine.set_config({'background_id': 'nope'})
        self.assertEqual(engine.set_config({'background_id': None})['background_id'], 'none')


if __name__ == '__main__':
    unittest.main()
