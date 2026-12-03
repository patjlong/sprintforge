"""Teammate data survives release switches and uses the Ubuntu data directory."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from catalog import Catalog
from identity import ClassLists, Attempts
from recordings import recording_root


class BoxFeaturePaths(unittest.TestCase):
    def test_new_release_reuses_rosters_attempts_recordings_avatars_and_backgrounds(self):
        with tempfile.TemporaryDirectory() as tmp:
            # Resolve so a Windows 8.3 temp path (RUNNER~1) compares equal to the code's resolved paths.
            base=Path(tmp).resolve()
            data=base/'data'
            with mock.patch.dict(os.environ,{'SF_DATA_DIR':str(data),'SF_PROFILE':'box'}):
                first=Catalog(base/'release-one',lambda *args:None)
                avatar=first.create_avatar({'name':'Synthetic Avatar','kind':'sprite','consent':True})
                rosters=ClassLists(base/'release-one')
                rosters.import_csv('sample','test.csv',b'first_name,last_name,jac_number\nSynthetic,Student,000000001\n')
                attempts=Attempts(base/'release-one')
                second=Catalog(base/'release-two',lambda *args:None)
                self.assertEqual(second.avatar(avatar['id'])['name'],'Synthetic Avatar')
                self.assertEqual(ClassLists(base/'release-two').folder,rosters.folder)
                self.assertEqual(Attempts(base/'release-two').folder,attempts.folder)
                self.assertEqual(first.bg_custom_dir,second.bg_custom_dir)
                self.assertEqual(recording_root(base/'release-one'),recording_root(base/'release-two'))
                for path in (rosters.folder,attempts.folder,second.bg_custom_dir,recording_root(base/'release-two')):
                    self.assertTrue(path.is_relative_to(data))


if __name__=='__main__':
    unittest.main()
