"""Simulate official asset withdrawal without downloading or running a slicer."""
import hashlib
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from urllib.error import HTTPError

from PySide6 import QtCore, QtWidgets

from UI.main import slicer_preferences as prefs
from UI.model import slicer_catalog as catalog
from test_slicer_catalog import bundle


def official_asset(version, payload, *, linux=False):
    name = (f'BambuStudio_ubuntu22.04-{version}-20261208150728.AppImage' if linux
            else f'Bambu_Studio_win-{version}-20261208150728.zip')
    return {'state': 'uploaded', 'name': name, 'size': len(payload),
            'digest': f'sha256:{hashlib.sha256(payload).hexdigest()}',
            'browser_download_url': f'https://github.com/bambulab/BambuStudio/releases/download/{version}/{name}'}


def official_releases(*pairs):
    return [{'tag_name': version, 'assets': [official_asset(version, payload, linux=True)]}
            for version, payload in pairs]


class OfficialReleaseStatusTest(TestCase):
    def test_only_asset_404_and_410_are_typed_and_leave_existing_install_untouched(self):
        payload = bundle([('Bambu/bambu-studio.exe', b'not actually executable')])
        old = 'v02.08.04.01'
        meta = [{'tag_name': old, 'assets': [official_asset(old, payload)]}]
        (release,) = catalog._parse_releases('bambu', meta, 'x64', 'win32')
        with TemporaryDirectory() as folder, patch.object(catalog, '_architecture', return_value='x64'):
            root = Path(folder)
            existing = root / 'bambu' / 'v02.08.03.01' / 'bambu-studio.exe'
            existing.parent.mkdir(parents=True)
            existing.write_bytes(b'installed binary')
            for code in (404, 410, 429, 503):
                with self.subTest(code=code):
                    response = HTTPError(release.download_url, code, 'test', {}, BytesIO(b'body'))
                    with patch.object(catalog, '_open_official', side_effect=response):
                        if code in (404, 410):
                            with self.assertRaises(catalog.OfficialReleaseUnavailable) as caught:
                                catalog.install_portable('bambu', release, root)
                            self.assertEqual((caught.exception.slicer_key, caught.exception.release), ('bambu', release))
                            self.assertTrue(response.fp.closed)
                        else:
                            with self.assertRaises(HTTPError) as caught:
                                catalog.install_portable('bambu', release, root)
                            self.assertEqual(caught.exception.code, code)
                            response.close()
                        self.assertEqual(list((root / 'bambu').iterdir()), [existing.parent])
                        self.assertEqual(existing.read_bytes(), b'installed binary')

    def test_catalog_http_failure_is_not_mislabeled_as_one_withdrawn_asset(self):
        response = HTTPError('https://api.github.com/repos/bambulab/BambuStudio/releases', 404, 'test', {}, None)
        with patch.object(catalog, '_open_official', side_effect=response), self.assertRaises(HTTPError):
            catalog.discover_releases('bambu')


class OfficialReleasePreferencesTest(TestCase):
    def setUp(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.slicer = self.root / 'bambu' / 'v02.08.03.01' / 'slicer.AppImage'
        self.slicer.parent.mkdir(parents=True)
        self.slicer.write_bytes(b'existing working choice')
        self.slicer.chmod(0o755)
        self.settings = QtCore.QSettings(str(self.root / 'prefs.ini'), QtCore.QSettings.IniFormat)
        self.settings.setValue('printing/slicer', 'bambu')
        self.settings.setValue('printing/selected/bambu', str(self.slicer))
        self.workspace = SimpleNamespace(active_process=object(), slicer_in_use=lambda path: path == str(self.slicer))
        owner = SimpleNamespace(settings=self.settings, printing_workspace=self.workspace)
        self.enterContext(patch.object(catalog, 'installation_root', return_value=self.root))
        self.enterContext(patch.object(catalog, '_architecture', return_value='x64'))
        self.enterContext(patch.object(prefs.sys, 'platform', 'linux'))
        self.page = prefs.SlicerPreferencesPage(owner)
        self.addCleanup(self.close_page)

    def close_page(self):
        self.page.deleteLater()
        QtCore.QCoreApplication.sendPostedEvents(self.page, QtCore.QEvent.DeferredDelete)

    def wait(self):
        deadline = monotonic() + 5.
        while self.page.task.pending is not None and monotonic() < deadline:
            sleep(.01)
            self.page.task.poll()
        self.assertIsNone(self.page.task.pending)

    def populate(self, old, current):
        data = official_releases((old, b'old asset'), (current, b'latest asset'))
        with patch.object(catalog, '_open_official', return_value=BytesIO(json.dumps(data).encode())):
            self.page.check.click()
            self.wait()
        self.assertEqual(self.page.releases.currentData().version, old)
        self.assertTrue(self.page.install.isEnabled())

    def test_stale_selection_is_removed_explicit_refresh_does_not_install_or_detach(self):
        old, still, new = 'v02.08.04.01', 'v02.09.02.65', 'v02.09.03.01'
        self.populate(old, still)
        stale = self.page.releases.currentData()
        process = self.workspace.active_process
        with patch.object(catalog, '_open_official', side_effect=HTTPError(stale.download_url, 410, 'Gone', {}, None)) as request:
            self.page.install.click()
            self.wait()
            request.assert_called_once_with(stale.download_url)
        self.assertEqual(self.page.status.text(), prefs.OFFICIAL_RELEASE_UNAVAILABLE)
        self.assertEqual(self.page.check.text(), 'Refresh official versions')
        self.assertIsNone(self.page.releases.currentData())
        self.assertFalse(self.page.install.isEnabled())
        self.assertEqual([self.page.releases.itemData(i).version for i in range(self.page.releases.count())], [still])
        self.assertEqual(self.page.installed.currentData(), str(self.slicer))
        self.assertIs(self.workspace.active_process, process)
        self.assertEqual(self.slicer.read_bytes(), b'existing working choice')
        data = official_releases((new, b'newest asset'), (still, b'latest asset'))
        with patch.object(catalog, '_open_official', return_value=BytesIO(json.dumps(data).encode())) as refresh:
            self.page.check.click()
            self.wait()
            refresh.assert_called_once_with('https://api.github.com/repos/bambulab/BambuStudio/releases?per_page=30')
        self.assertEqual(self.page.releases.currentData().version, new)
        self.assertEqual(self.page.check.text(), 'Find official versions')
        self.assertEqual(self.settings.value('printing/selected/bambu', type=str), str(self.slicer))
        self.assertEqual(self.page.installed.currentData(), str(self.slicer))
        self.assertIs(self.workspace.active_process, process)
        self.assertEqual(list((self.root / 'bambu').iterdir()), [self.slicer.parent])

    def test_server_failure_leaves_selected_download_for_retry(self):
        old, still = 'v02.08.04.01', 'v02.09.02.65'
        self.populate(old, still)
        stale = self.page.releases.currentData()
        with patch.object(catalog, '_open_official', side_effect=HTTPError(stale.download_url, 503, 'Retry later', {}, None)):
            self.page.install.click()
            self.wait()
        self.assertEqual(self.page.releases.currentData(), stale)
        self.assertEqual(self.page.releases.count(), 2)
        self.assertEqual(self.page.check.text(), 'Find official versions')
        self.assertTrue(self.page.install.isEnabled())
        self.assertIn('503', self.page.status.text())
        self.assertEqual(self.page.installed.currentData(), str(self.slicer))
