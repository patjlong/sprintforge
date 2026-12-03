import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock
from catalog import Catalog

class AvatarDeleteTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / 'config').mkdir()
        (self.root / 'config/avatars.json').write_text(json.dumps({'avatars': [{'id': 'preset', 'kind': 'preset'}]}))
        self.catalog = Catalog(self.root, lambda *args: None)

    def test_custom_files_removed_other_avatars_preserved(self):
        a = self.catalog.create_avatar({'name': 'Test', 'consent': True})
        b = self.catalog.create_avatar({'name': 'Other', 'consent': True})
        folder = self.catalog.custom_dir / a['id']
        (folder / 'photo.jpg').write_bytes(b'photo')
        generated = self.root / 'upstream/data/avatars' / ('custom-' + a['id'])
        generated.mkdir(parents=True)
        (generated / 'frame').write_bytes(b'frame')
        self.catalog.delete_avatar(a['id'])
        self.assertFalse(folder.exists())
        self.assertFalse(generated.exists())
        self.assertEqual(self.catalog.avatar(b['id'])['name'], 'Other')
        self.assertEqual(self.catalog.avatar('preset')['kind'], 'preset')

    def test_preset_and_invalid_paths_rejected(self):
        before = self.catalog.presets_path.read_bytes()
        for value in ('preset', '../config', ''):
            with self.assertRaises(ValueError):
                self.catalog.delete_avatar(value)
        self.assertEqual(before, self.catalog.presets_path.read_bytes())

    def test_running_build_cannot_be_deleted(self):
        a = self.catalog.create_avatar({'name': 'Test', 'consent': True})
        self.catalog.builds[a['id']] = Mock(poll=Mock(return_value=None))
        with self.assertRaises(ValueError):
            self.catalog.delete_avatar(a['id'])
        self.assertTrue((self.catalog.custom_dir / a['id']).exists())

    def test_retry_after_partial_deletion(self):
        a = self.catalog.create_avatar({'name': 'Partial', 'consent': True})
        folder = self.catalog.custom_dir / a['id']
        (folder / 'avatar.json').unlink()
        self.catalog.delete_avatar(a['id'])
        self.assertFalse(folder.exists())
        self.catalog.delete_avatar(a['id'])

    def test_readonly_assets_can_be_deleted(self):
        import stat
        a = self.catalog.create_avatar({'name': 'Readonly', 'consent': True})
        folder = self.catalog.custom_dir / a['id']
        photo = folder / 'photo.jpg'
        photo.write_bytes(b'photo')
        photo.chmod(stat.S_IREAD)
        self.catalog.delete_avatar(a['id'])
        self.assertFalse(folder.exists())

if __name__ == '__main__':
    unittest.main()
