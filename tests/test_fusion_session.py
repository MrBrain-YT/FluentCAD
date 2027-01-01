"""Exercise token lifetime and APS requests without credentials or network access."""
import os
from unittest import TestCase
from unittest.mock import Mock, patch

from UI.model import fusion_oauth as oauth, fusion_session, fusion_vault
from UI.model.fusion_team import FusionError, FusionTeam
from test_fusion_team import SIGNED, response


class FusionSessionTest(TestCase):
    def setUp(self):
        self.saved = {}
        self.vault = self.enterContext(patch.object(fusion_session, 'fusion_vault', spec=fusion_vault))
        self.vault.VaultError = fusion_vault.VaultError
        self.vault.UnreadableEntry = fusion_vault.UnreadableEntry
        self.vault.load.side_effect = self.saved.get
        self.vault.save.side_effect = self.saved.__setitem__
        self.vault.clear.side_effect = lambda key: self.saved.pop(key, None)
        self.login = self.enterContext(patch.object(oauth, 'login_tokens',
                                                   return_value=oauth.Tokens('access', 'first', 3600)))
        self.renew = self.enterContext(patch.object(oauth, 'refresh',
                                                   return_value=oauth.Tokens('next', 'second', 3600)))
        self.session = fusion_session.FusionSession('desktop')

    def test_build_configuration_and_migration(self):
        with patch.dict(os.environ, FLUENTCAD_APS_CLIENT_ID=''), \
                patch.object(fusion_session, 'APS_CLIENT_ID', ''):
            self.assertEqual(fusion_session.configured_client_id(' legacy '), 'legacy')
            self.assertEqual(fusion_session.configured_client_id('bad id'), '')
            with patch.object(fusion_session, 'APS_CLIENT_ID', 'bundled'):
                self.assertEqual(fusion_session.configured_client_id('legacy'), 'bundled')
                os.environ['FLUENTCAD_APS_CLIENT_ID'] = 'override'
                self.assertEqual(fusion_session.configured_client_id(), 'override')

    def test_renew_before_expiry_rotate_and_forget(self):
        with patch.object(fusion_session, 'monotonic', return_value=100) as clock:
            self.session.sign_in(Mock(), lambda: False)
            self.assertEqual(self.saved, {'desktop': 'first'})
            clock.return_value += 3539
            self.assertEqual(self.session.access_token(), 'access')
            self.renew.assert_not_called()
            clock.return_value += 1
            self.assertEqual(self.session.access_token(), 'next')
            self.assertEqual(self.renew.call_args.args[:2], ('desktop', 'first'))
            self.assertEqual(self.saved, {'desktop': 'second'})
            self.session.sign_out()
            self.assertFalse(self.session.connected)
            self.assertFalse(self.saved)
            with self.assertRaises(oauth.OAuthError):
                self.session.access_token()
            self.renew.assert_called_once()

    def test_background_previews_cannot_rotate_or_resume_a_session(self):
        self.session.sign_in(Mock(), lambda: False)
        self.assertEqual(self.session.preview_token(), 'access')
        with self.assertRaises(oauth.OAuthError):
            self.session.preview_token(renew=True)
        self.session.release()
        with self.assertRaises(oauth.OAuthError):
            self.session.preview_token()
        self.renew.assert_not_called()
        self.assertEqual(self.saved, {'desktop': 'first'})

    def test_cancelled_browser_result_is_not_saved(self):
        self.session.sign_in(Mock(), lambda: True)
        self.assertFalse(self.session.connected)
        self.vault.save.assert_not_called()

    def test_unreadable_saved_entry_can_be_removed_without_a_network_call(self):
        self.vault.load.side_effect = fusion_vault.UnreadableEntry('sensitive')
        self.assertFalse(self.session.restore(lambda: False))
        self.assertFalse(self.session.can_resume)
        self.assertTrue(self.session.saved)
        self.assertNotIn('sensitive', self.session.notice)
        self.session.sign_out()
        self.vault.clear.assert_called_once_with('desktop')
        self.renew.assert_not_called()

    def test_rotation_storage_failure_does_not_leave_stale_grant_or_lose_current_access(self):
        self.saved['desktop'] = 'first'
        self.vault.save.side_effect = fusion_vault.VaultError('sensitive')
        self.assertTrue(self.session.restore(lambda: False))
        self.assertEqual(self.session.access_token(), 'next')
        self.assertFalse(self.session.saved)
        self.assertFalse(self.saved)
        self.assertIn('only in this window', self.session.notice)

    def test_unchanged_token_is_not_written_again_and_release_preserves_it(self):
        self.saved['desktop'] = 'second'
        self.assertTrue(self.session.restore(lambda: False))
        self.vault.save.assert_not_called()
        self.session.release()
        self.assertFalse(self.session.can_resume)
        self.assertEqual(self.saved, {'desktop': 'second'})

    def test_session_only_if_secure_storage_is_unavailable(self):
        self.vault.save.side_effect = fusion_vault.VaultError('sensitive')
        self.session.sign_in(Mock(), lambda: False)
        self.assertTrue(self.session.connected)
        self.assertFalse(self.session.saved)
        self.assertIn('only in this window', self.session.notice)
        self.assertNotIn('sensitive', self.session.notice)
        self.assertFalse(self.saved)
        self.session.sign_out()
        self.assertFalse(self.session.connected)

    def test_no_refresh_grant_allows_current_use_then_needs_interactive_sign_in(self):
        self.login.return_value = oauth.Tokens('access', '', 3600)
        self.session.sign_in(Mock(), lambda: False)
        self.assertEqual(self.session.access_token(), 'access')
        self.vault.save.assert_not_called()
        with self.assertRaisesRegex(oauth.OAuthError, 'Sign in again'):
            self.session.access_token(renew=True)
        self.assertFalse(self.session.connected)
        self.renew.assert_not_called()

    def test_failed_logout_is_visible_and_retryable(self):
        self.session.sign_in(Mock(), lambda: False)
        self.vault.clear.side_effect = fusion_vault.VaultError('sensitive')
        with self.assertRaisesRegex(oauth.OAuthError, 'signing out again'):
            self.session.sign_out()
        self.assertFalse(self.session.connected)
        self.assertTrue(self.session.saved)
        self.assertNotIn('sensitive', self.session.notice)
        self.vault.clear.side_effect = self.saved.pop
        self.session.sign_out()
        self.assertFalse(self.saved)

    def test_get_unauthorized_retries_once_with_new_token(self):
        self.session.sign_in(Mock(), lambda: False)
        wire = Mock(side_effect=map(response, [401, {'data': []}, 401, 401]))
        team = FusionTeam(self.session.access_token, request=wire)
        self.assertFalse(team.hubs())
        self.assertEqual([call.kwargs['headers']['Authorization'] for call in wire.call_args_list],
                         ['Bearer access', 'Bearer next'])
        self.assertEqual(self.saved, {'desktop': 'second'})
        with self.assertRaises(FusionError):
            team.hubs()
        self.assertEqual(wire.call_count, 4)
        self.assertEqual(self.renew.call_count, 2)

    def test_never_retry_mutations_forbidden_or_signed_traffic(self):
        self.session.sign_in(Mock(), lambda: False)
        wire = Mock(side_effect=map(response, [403, 401, 401]))
        team = FusionTeam(self.session.access_token, request=wire)
        with self.assertRaises(FusionError):
            team.hubs()
        with self.assertRaises(FusionError):
            team._api('/data/v1/projects/p/versions', {'data': {}})
        with self.assertRaises(FusionError):
            team._send('GET', SIGNED, signed=True)
        self.assertNotIn('Authorization', wire.call_args.kwargs['headers'])
        self.assertEqual(wire.call_count, 3)
        self.renew.assert_not_called()
