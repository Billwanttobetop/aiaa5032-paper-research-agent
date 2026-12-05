import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from ui.settings import save_api_key


class SettingsTests(unittest.TestCase):
    def test_user_key_is_local_only_private_and_response_contains_no_key(self):
        with tempfile.TemporaryDirectory() as folder,patch.dict(os.environ,{},clear=False):
            path=Path(folder)/'.env'
            path.write_text('RESEARCH_PROVIDER=deepseek\nOTHER_SETTING=keep\n')
            result=save_api_key(path,'test-secret-for-settings-only')
            self.assertEqual(result,{'configured':True})
            self.assertNotIn('test-secret',str(result))
            self.assertEqual(path.stat().st_mode&0o777,0o600)
            self.assertIn('OTHER_SETTING=keep',path.read_text())
            self.assertEqual(save_api_key(path,''),{'configured':False})
            self.assertNotIn('test-secret',path.read_text())
    def test_key_cannot_inject_other_environment_variables(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(ValueError):save_api_key(Path(folder)/'.env','key\nOTHER=value')
