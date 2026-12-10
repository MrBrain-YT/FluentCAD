"""Mixed pane display settings remain stable through file and document changes."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.model.document_view import validate_document_view
from UI.model.viewport_display_state import ViewportDisplayState
from UI.model.viewport_layout import viewport_camera_defaults


class ViewportDisplayStateTest(unittest.TestCase):
    def setUp(self):
        self.state = ViewportDisplayState()
        pose = {'position': [5., 5., 5.], 'focal': [0., 0., 0.],
                'up': [0., 0., 1.], 'parallel': False, 'scale': 2., 'angle': 35.}
        self.layout = {'layout': 'quad', 'active': 'top', 'poses': viewport_camera_defaults('quad', pose)}

    def test_existing_four_view_files_inherit_shared_mode_and_hybrid_setting(self):
        old = validate_document_view({'display': 'wireframe', 'viewports': self.layout, 'projection': 'orthofaces'})
        self.state.restore(old['viewports'], old['display'], old['projection'] == 'orthofaces')
        self.assertEqual(self.state.style('right', 'shaded'), 'wireframe')
        self.assertTrue(self.state.uses_hybrid('right'))

    def test_saved_settings_have_ordered_stable_keys_and_explicit_empty_hybrid(self):
        self.state.initialize('edges', True)
        self.state.set('top', 'xray', False)
        for key in ('model', 'front', 'right'):
            self.state.set(key, 'edges', False)
        encoded = {**self.layout, **self.state.snapshot()}
        decoded = validate_document_view({'viewports': encoded, 'projection': 'orthofaces'})['viewports']
        self.assertIn('hybrid', decoded)
        self.assertEqual(decoded['hybrid'], [])
        self.state.clear()
        self.state.restore(decoded, 'shaded', True)
        self.assertFalse(self.state.uses_hybrid('right'))
        self.assertEqual(self.state.style('top', 'shaded'), 'xray')
        self.assertEqual(self.state.style('right', 'shaded'), 'edges')

    def test_malformed_display_choices_are_rejected_without_falling_back(self):
        for invalid in (
            {'styles': {'typo': 'shaded'}},
            {'styles': {'model': 'glow'}},
            {'styles': {'model': ['edges']}},
            {'styles': 'shaded'},
            {'hybrid': ['top', 'top']},
            {'hybrid': ['unknown']},
            {'hybrid': 'top'},
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                validate_document_view({'viewports': {**self.layout, **invalid}})

    def test_reopening_other_document_discards_previous_pane_choices(self):
        self.state.initialize('edges', True)
        self.state.set('front', 'wireframe_hidden', False)
        self.state.restore({}, 'xray', False)
        self.assertEqual(self.state.style('front', 'shaded'), 'xray')
        self.assertFalse(self.state.uses_hybrid('model'))


if __name__ == '__main__':
    unittest.main()
