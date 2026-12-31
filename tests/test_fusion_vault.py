"""Use only synthetic credentials in a private, temporary LOCALAPPDATA."""
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch

from UI.model import fusion_vault as vault


_CLIENT = 'desktop-client'
_TOKEN = 'synthetic.refresh-token~1+/='


class FusionVaultTest(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, LOCALAPPDATA=str(self.root)))
        # Exercise the filesystem and error handling on non-Windows CI as well.
        if sys.platform != 'win32':
            self.enterContext(patch.object(vault, 'sys', platform='win32'))

    def files(self):
        return [path for path in self.root.rglob('*') if path.is_file()]

    def assert_unavailable(self, client=_CLIENT):
        for action, args in ((vault.load, (client,)), (vault.clear, (client,)),
                             (vault.save, (client, _TOKEN))):
            with self.subTest(action=action.__name__):
                with self.assertRaises(vault.VaultError) as error:
                    action(*args)
                self.assertNotIn(_TOKEN, str(error.exception))
        self.assertEqual(self.files(), [])

    def test_missing_entry_and_repeated_clear_create_nothing(self):
        self.assertIsNone(vault.load(_CLIENT))
        self.assertIsNone(vault.clear(_CLIENT))
        self.assertIsNone(vault.clear(_CLIENT))
        self.assertEqual(list(self.root.iterdir()), [])

    @skipUnless(sys.platform == 'win32', 'requires Windows DPAPI')
    def test_windows_dpapi_round_trip_rotation_and_client_binding(self):
        vault.save(_CLIENT, _TOKEN)
        first, = self.files()
        self.assertTrue(first.is_relative_to(self.root / 'FluentCAD'))
        self.assertNotIn(_CLIENT, first.name)
        blob = first.read_bytes()
        self.assertNotIn(_TOKEN.encode(), blob)
        self.assertEqual(vault.load(_CLIENT), _TOKEN)

        other = _CLIENT.upper()
        self.assertIsNone(vault.load(other))
        vault.save(other, 'synthetic.other')
        vault.save(_CLIENT, 'synthetic.rotated')
        self.assertEqual(vault.load(_CLIENT), 'synthetic.rotated')
        self.assertEqual(vault.load(other), 'synthetic.other')
        self.assertEqual(len(self.files()), 2)

        second, = set(self.files()) - {first}
        first.write_bytes(second.read_bytes())
        with self.assertRaises(vault.VaultError):
            vault.load(_CLIENT)
        vault.clear(_CLIENT)
        self.assertIsNone(vault.load(_CLIENT))
        self.assertEqual(vault.load(other), 'synthetic.other')

    def test_only_encrypted_token_is_staged_and_settings_are_preserved(self):
        settings = self.root / 'FluentCAD' / 'settings.json'
        settings.parent.mkdir()
        settings.write_bytes(b'{"theme":"dark"}')
        with patch.object(vault, '_dpapi', side_effect=[b'opaque', _TOKEN.encode()]) as dpapi:
            vault.save(_CLIENT, _TOKEN)
            entry, = set(self.files()) - {settings}
            self.assertEqual(entry.read_bytes(), b'opaque')
            self.assertEqual(vault.load(_CLIENT), _TOKEN)
            encrypt, decrypt = dpapi.call_args_list
            self.assertEqual(encrypt.args[0], _TOKEN.encode())
            self.assertEqual(decrypt.args[0], b'opaque')
            self.assertEqual(encrypt.args[1], decrypt.args[1])
        vault.clear(_CLIENT)
        self.assertEqual(self.files(), [settings])
        self.assertEqual(settings.read_bytes(), b'{"theme":"dark"}')

    def test_failed_replace_keeps_previous_entry_and_cleans_up(self):
        staged = []

        def fail(source, target):
            staged.append((Path(source).parent, Path(source).read_bytes(), target))
            raise PermissionError(_TOKEN)

        with patch.object(vault, '_dpapi', side_effect=[b'previous', b'replacement']):
            vault.save(_CLIENT, 'synthetic.previous')
            entry, = self.files()
            with patch.object(os, 'replace', side_effect=fail), self.assertRaises(vault.VaultError) as error:
                vault.save(_CLIENT, _TOKEN)
        self.assertNotIn(_TOKEN, str(error.exception))
        self.assertIsNone(error.exception.__context__)
        self.assertEqual(staged, [(entry.parent, b'replacement', entry)])
        self.assertEqual(self.files(), [entry])
        self.assertEqual(entry.read_bytes(), b'previous')

    def test_corrupt_entry_is_an_error_and_can_be_cleared(self):
        with patch.object(vault, '_dpapi', return_value=b'opaque'):
            vault.save(_CLIENT, _TOKEN)
        entry, = self.files()
        for broken in (b'', b'x' * (vault._MAX_BLOB + 1), b'not-a-dpapi-blob'):
            entry.write_bytes(broken)
            with self.assertRaises(vault.VaultError) as error:
                vault.load(_CLIENT)
            self.assertNotIn(_TOKEN, str(error.exception))
        vault.clear(_CLIENT)
        self.assertEqual(self.files(), [])

    def test_invalid_plaintext_is_rejected_before_save_and_after_decryption(self):
        with patch.object(vault, '_dpapi', return_value=b'opaque') as dpapi:
            for value in (None, b'token', '', '  ', _TOKEN + '\n', 'x\x00y', 'x' * 65537):
                with self.assertRaises(vault.VaultError):
                    vault.save(_CLIENT, value)
            dpapi.assert_not_called()
            self.assertEqual(self.files(), [])
            vault.save(_CLIENT, _TOKEN)
            for decrypted in (b'', b'\xff', b'x\r\ny'):
                dpapi.return_value = decrypted
                with self.assertRaises(vault.VaultError):
                    vault.load(_CLIENT)

    def test_unavailable_dpapi_never_writes_plaintext(self):
        with patch.object(vault.ctypes, 'WinDLL', create=True, side_effect=OSError(_TOKEN)):
            with self.assertRaises(vault.VaultError) as error:
                vault.save(_CLIENT, _TOKEN)
        self.assertNotIn(_TOKEN, str(error.exception))
        self.assertIsNone(error.exception.__context__)
        self.assertEqual(self.files(), [])

    def test_denied_read_or_delete_is_redacted_and_distinct_from_missing(self):
        for action, method in ((vault.load, 'open'), (vault.clear, 'unlink')):
            with patch.object(Path, method, side_effect=PermissionError(_TOKEN)):
                with self.assertRaises(vault.VaultError) as error:
                    action(_CLIENT)
            self.assertNotIn(_TOKEN, str(error.exception))
            self.assertIsNone(error.exception.__context__)

    def test_unsupported_system_and_missing_or_relative_profile_fail_closed(self):
        with patch.object(vault, 'sys', platform='linux'):
            self.assert_unavailable()
        del os.environ['LOCALAPPDATA']
        self.assert_unavailable()
        os.environ['LOCALAPPDATA'] = 'relative'
        self.assert_unavailable()

    def test_invalid_clients_cannot_select_a_path(self):
        for client in (None, '', '  ', '../settings', 'x' * 257):
            self.assert_unavailable(client)
