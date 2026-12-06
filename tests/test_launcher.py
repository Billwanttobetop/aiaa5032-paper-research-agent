"""Launcher boundaries: existing instance, occupied port and environment failure."""
import hashlib
from pathlib import Path
import socket
import subprocess
import tempfile
import unittest
from unittest.mock import patch, Mock
from scripts import launch

class LauncherTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.identity=hashlib.sha256(str(self.root.resolve()).encode()).hexdigest()[:12]
        p=patch.object(launch,'project_paths',return_value=(self.root,self.root))
        p.start();self.addCleanup(p.stop)

    def test_existing_instance_opens_browser_without_starting_child(self):
        with patch.object(launch,'status',return_value={'application':launch.APP,'instance':self.identity}), patch.object(launch.webbrowser,'open') as browser, patch.object(launch.subprocess,'Popen') as popen:
            self.assertEqual(launch.main([]),0)
            browser.assert_called_once_with('http://127.0.0.1:8770');popen.assert_not_called()

    def test_occupied_port_preserves_other_service(self):
        with socket.socket() as listener:
            listener.bind(('127.0.0.1',0));listener.listen()
            with patch.object(launch,'status',return_value={}),patch.object(launch.webbrowser,'open') as browser,patch.object(launch.subprocess,'Popen') as popen:
                self.assertEqual(launch.main(['--port',str(listener.getsockname()[1])]),1)
                browser.assert_not_called();popen.assert_not_called()

    def test_missing_dependencies_do_not_start_server(self):
        with patch.object(launch.subprocess,'run',return_value=Mock(returncode=1)),patch.object(launch.subprocess,'Popen') as popen:
            self.assertEqual(launch.main(['--check']),1);popen.assert_not_called()

    def test_copied_broken_environment_fails_clearly(self):
        with patch.object(launch.subprocess,'run',side_effect=OSError('bad interpreter')):
            self.assertEqual(launch.main(['--check']),1)

    def test_cleanup_terminates_own_child_and_handles_timeout(self):
        child=Mock();child.poll.return_value=None
        child.wait.side_effect=[subprocess.TimeoutExpired('server',5),0]
        launch.stop(child)
        child.terminate.assert_called_once();child.kill.assert_called_once()
