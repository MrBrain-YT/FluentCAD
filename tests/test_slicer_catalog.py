"""Offline regression tests for the managed Windows slicer backend."""

import hashlib
from io import BytesIO
from pathlib import Path
import tempfile
import sys
import unittest
from unittest.mock import patch
from zipfile import ZipFile, ZipInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from UI.model import slicer_catalog as catalog


def asset(filename, *, version='v2.5.3', digest='sha256:' + '0' * 64):
    origin = 'https://github.com/OrcaSlicer/OrcaSlicer/releases/download/'
    return {'state': 'uploaded', 'name': filename, 'browser_download_url': origin + version + '/' + filename,
            'digest': digest, 'size': 512}


def release(version, assets, **kwargs):
    return {'tag_name': version, 'assets': assets, **kwargs}


def bundle(members):
    output = BytesIO()
    with ZipFile(output, 'w') as archive:
        for name, contents in members:
            archive.writestr(name, contents)
    return output.getvalue()


def orca(payload, *, sha=None):
    item = asset('OrcaSlicer_Windows_V2.5.3_x64_portable.zip')
    return catalog.Release('v2.5.3', item['browser_download_url'], True, item['name'],
                           sha or hashlib.sha256(payload).hexdigest(), len(payload))


class SlicerCatalogTest(unittest.TestCase):
    def test_selects_matching_verified_portable_versions_and_installer_fallback(self):
        items = [release('v2.5.4', [], prerelease=True),
                 release('v2.5.3', [asset('OrcaSlicer_Windows_V2.5.3_arm64_portable.zip'),
                                    asset('OrcaSlicer_Windows_Installer_V2.5.3_x64.exe'),
                                    asset('OrcaSlicer_Windows_V2.5.3_x64_portable.zip')]),
                 release('v2.5.2', [asset('OrcaSlicer_Windows_V2.5.2_x64_portable.zip', version='v2.5.2', digest=None),
                                    asset('OrcaSlicer_Windows_Installer_V2.5.2_x64.exe', version='v2.5.2')])]
        versions = catalog._parse_releases('orca', items, 'x64')
        self.assertEqual([(v.version, v.is_portable) for v in versions], [('v2.5.3', True), ('v2.5.2', False)])
        self.assertTrue(versions[1].filename.endswith('.exe'))
        native_arm = catalog._parse_releases('orca', items, 'arm64')
        self.assertEqual(len(native_arm), 1)
        self.assertIn('arm64', native_arm[0].filename)

    def test_wrong_repository_version_and_redirect_are_rejected(self):
        candidate = asset('OrcaSlicer_Windows_V2.5.3_x64_portable.zip')
        valid_url = candidate['browser_download_url']
        for target in ('http://github.com/', 'https://github.com.example.com/', 'https://github.com@evil.example/'):
            bad = dict(candidate, browser_download_url=valid_url.replace('https://github.com/', target))
            self.assertEqual(catalog._parse_releases('orca', [release('v2.5.3', [bad])], 'x64'), ())
        wrong_version = dict(candidate, browser_download_url=valid_url.replace('/download/v2.5.3/', '/download/v2.4.0/'))
        self.assertEqual(catalog._parse_releases('orca', [release('v2.5.3', [wrong_version])], 'x64'), ())
        with self.assertRaisesRegex(ValueError, 'official HTTPS host'):
            catalog._OfficialRedirects().redirect_request(None, None, 302, '', {}, 'https://evil.example/portable.zip')

    def test_installs_atomically_lists_and_reuses_version_without_running_binary(self):
        payload = bundle([('Orca/Resources/settings.json', b'{}'), ('Orca/orca-slicer.exe', b'fixture, never executed')])
        with tempfile.TemporaryDirectory() as tmp, patch.object(catalog, '_architecture', return_value='x64'), \
                patch.object(catalog, '_open_official', return_value=BytesIO(payload)) as download:
            root = Path(tmp).resolve()
            reports = []
            installed = catalog.install_portable('orca', orca(payload), root,
                                                 progress=lambda *args: reports.append(args))
            self.assertEqual(reports, [('download', 0, len(payload)),
                                       ('download', len(payload), len(payload)),
                                       ('verify',), ('install',)])
            self.assertEqual(installed, root / 'orca' / 'v2.5.3' / 'Orca' / 'orca-slicer.exe')
            self.assertEqual(installed.read_bytes(), b'fixture, never executed')
            self.assertEqual(catalog.installed_slicers(root, 'orca'), (('v2.5.3', installed),))
            self.assertEqual(catalog.install_portable('orca', orca(payload), root), installed)
            download.assert_called_once()

    def test_checksum_failure_cleans_staging_and_keeps_other_versions(self):
        payload = bundle([('Orca/orca-slicer.exe', b'fixture')])
        with tempfile.TemporaryDirectory() as tmp, patch.object(catalog, '_architecture', return_value='x64'), \
                patch.object(catalog, '_open_official', return_value=BytesIO(payload)):
            root = Path(tmp).resolve()
            old = root / 'orca' / 'v2.5.2'
            old.mkdir(parents=True)
            (old / 'orca-slicer.exe').write_bytes(b'preserve this')
            with self.assertRaisesRegex(ValueError, 'SHA-256'):
                catalog.install_portable('orca', orca(payload, sha='0' * 64), root)
            self.assertEqual(list((root / 'orca').iterdir()), [old])

    def test_cancelled_download_leaves_no_managed_or_partial_installation(self):
        payload = bundle([('Orca/orca-slicer.exe', b'fixture')])
        cancel = False

        def progress(stage, done=0, total=0):
            nonlocal cancel
            if stage == 'download' and done:
                cancel = True

        with tempfile.TemporaryDirectory() as tmp, patch.object(catalog, '_architecture', return_value='x64'), \
                patch.object(catalog, '_open_official', return_value=BytesIO(payload)):
            root = Path(tmp).resolve()
            with self.assertRaises(catalog.InstallCancelled):
                catalog.install_portable('orca', orca(payload), root, progress=progress, cancelled=lambda: cancel)
            self.assertEqual(list((root / 'orca').iterdir()), [])

    def test_archive_cannot_escape_or_alias_windows_paths(self):
        link = ZipInfo('Orca/link')
        link.create_system = 3
        link.external_attr = 0o120777 << 16
        for members in ([('../escaped.exe', b'bad')], [('/absolute.exe', b'bad')],
                        [('C:/outside.exe', b'bad')], [('dir\\..\\escaped.exe', b'bad')],
                        [('dir/CON.txt', b'bad')], [('dir/file:stream', b'bad')],
                        [('dir/file.', b'bad')], [(link, b'outside')],
                        [('DIR/first', b'a'), ('dir/second', b'b')],
                        [('dir', b'a'), ('dir/file', b'b')]):
            with self.subTest(members=members), tempfile.TemporaryDirectory() as tmp:
                target = Path(tmp)
                with self.assertRaisesRegex(ValueError, 'unsafe|conflicting'):
                    catalog._extract_portable(BytesIO(bundle(members)), target)
                self.assertEqual(list(target.iterdir()), [])

    def test_bambu_and_anycubic_do_not_unpack_windows_installers(self):
        with patch.object(catalog, '_open_official') as request:
            self.assertEqual(catalog.discover_releases('anycubic'), ())
            request.assert_not_called()
        filename = 'Bambu_Studio_win-v02.09.01.70-20261103183404.exe'
        version = 'v02.09.01.70'
        vendor_url = f'https://github.com/bambulab/BambuStudio/releases/download/{version}/{filename}'
        meta = dict(asset(filename), browser_download_url=vendor_url)
        result, = catalog._parse_releases('bambu', [release(version, [meta])], 'x64')
        self.assertFalse(result.is_portable)
        self.assertEqual(result.download_url, vendor_url)

    def test_linux_only_offers_matching_official_appimages(self):
        orca_file = 'OrcaSlicer_Linux_AppImage_Ubuntu2404_V2.5.3.AppImage'
        data = [release('v2.5.3', [asset(orca_file), asset('OrcaSlicer_Windows_V2.5.3_x64_portable.zip')])]
        selected, = catalog._parse_releases('orca', data, 'x64', 'linux')
        self.assertEqual(selected.filename, orca_file)
        self.assertTrue(selected.is_portable)
        self.assertEqual(catalog._parse_releases('orca', data, 'arm64', 'linux'), ())

        version = 'v02.09.02.65'
        filename = 'BambuStudio_ubuntu22.04-v02.09.02.65-20261208150728.AppImage'
        origin = f'https://github.com/bambulab/BambuStudio/releases/download/{version}/'
        meta = dict(asset(filename), browser_download_url=origin + filename)
        bam, = catalog._parse_releases('bambu', [release(version, [meta])], 'x64', 'linux')
        self.assertTrue(bam.is_portable)
        self.assertEqual(bam.filename, filename)
        current_win = 'Bambu_Studio_v02.09.02.65-20261207204539.exe'
        win = dict(asset(current_win), browser_download_url=origin + current_win)
        win_release, = catalog._parse_releases('bambu', [release(version, [win])], 'x64', 'win32')
        self.assertFalse(win_release.is_portable)

    @unittest.skipIf(sys.platform == 'win32', 'Linux executable permissions')
    def test_linux_appimage_is_verified_and_installed_without_executing(self):
        payload = b'\x7fELF\x02\x01\x01\x00AI\x02' + b'fixture'
        filename = 'OrcaSlicer_Linux_AppImage_Ubuntu2404_V2.5.3.AppImage'
        meta = asset(filename, digest='sha256:' + hashlib.sha256(payload).hexdigest())
        meta['size'] = len(payload)
        selected, = catalog._parse_releases('orca', [release('v2.5.3', [meta])], 'x64', 'linux')
        with tempfile.TemporaryDirectory() as tmp, patch.object(catalog, '_architecture', return_value='x64'), \
                patch.object(catalog, '_open_official', return_value=BytesIO(payload)):
            root = Path(tmp).resolve()
            image = catalog.install_portable('orca', selected, root, platform_name='linux')
            self.assertEqual(image.read_bytes(), payload)
            self.assertTrue(image.stat().st_mode & 0o111)
            self.assertEqual(catalog.installed_slicers(root, 'orca', platform_name='linux'), (('v2.5.3', image),))
            self.assertEqual(catalog.installed_slicers(root, 'orca', platform_name='win32'), ())

    def test_bambu_prefers_verified_official_windows_zip(self):
        version = 'v02.09.02.65'
        origin = f'https://github.com/bambulab/BambuStudio/releases/download/{version}/'
        payload = bundle([('install-dir/bambu-studio.exe', b'fixture')])
        archive = 'Bambu_Studio_v02.09.02.65-20261207204539.zip'
        data = dict(asset(archive, digest='sha256:' + hashlib.sha256(payload).hexdigest()),
                    size=len(payload), browser_download_url=origin + archive)
        installer = 'Bambu_Studio_v02.09.02.65-20261207204539.exe'
        items = [release(version, [dict(asset(installer), browser_download_url=origin + installer), data])]
        candidate, = catalog._parse_releases('bambu', items, 'x64', 'win32')
        self.assertTrue(candidate.is_portable)
        with tempfile.TemporaryDirectory() as tmp, patch.object(catalog, '_architecture', return_value='x64'), \
                patch.object(catalog, '_open_official', return_value=BytesIO(payload)):
            path = catalog.install_portable('bambu', candidate, tmp, platform_name='win32')
            self.assertEqual(path.name, 'bambu-studio.exe')
            self.assertEqual(path.read_bytes(), b'fixture')
