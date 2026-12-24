"""Appearance transactions, file identity, and VTK cell color integration."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np
from build123d import Box, Compound, Pos
import pyvista as pv
from PySide6 import QtCore, QtGui, QtTest, QtWidgets
import vtk

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.main.appearance_dialog import (
    ASSET_PREFIX, ASSET_ROLE, BUILTIN_NAME_ROLE, COLOR_MIME, COLOR_ROLE, DEFAULT_SWATCH, AppearanceDialog,
)
from UI.main.appearance_favorites import FAVORITES_KEY
from UI.main.appearance_swatch_dialog import AppearanceSwatchDialog
from UI.main.body_coloring import COLOR_ARRAY, body_face_owners, configure_body_coloring
from UI.main.content import LayoutManager
from UI.main.model_browser import ModelBrowser
from UI.main.shell_language import ShellLanguage
from UI.model.ActionManager import ActionManager
from UI.model.appearance_palette import edit_appearance_palette, remove_appearance_swatch, replace_applied_color
from UI.model.body_appearance import resolve_body_styles
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.body_appearance import edit_body_appearances, resolve_body_appearances, validate_body_appearances
from UI.model.body_visibility import describe_body
from UI.model.document_view import validate_document_view
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.snapshot import load_snapshot, save_snapshot


RED = '#ca3522'
BLUE = '#2367af'


def model():
    first = Feature.create('Bracket', 'primitive', {'type': 'box', 'dimensions': [3, 4, 5]})
    second = Feature.create('Handle', 'primitive', {
        'type': 'box', 'dimensions': [3, 4, 5], 'position': [8, 0, 0],
    }, first.id)
    graph = FeatureGraph([first, second])
    graph.rebuild()
    return graph, graph.results[second.id]


def actor_for(part):
    mapper = pv.DataSetMapper(dataset=b123d_to_pro_mesh(part))
    return pv.Actor(mapper=mapper)


class AppearanceDataTest(unittest.TestCase):
    def test_graph_identity_survives_reordering_and_geometry_change(self):
        bodies = [Box(2, 2, 2), Pos(8, 0, 0) * Box(2, 2, 2)]
        entries = edit_body_appearances([], bodies, ['left', 'right'], {0}, RED.upper())
        entries = edit_body_appearances(entries, bodies, ['left', 'right'], {1}, BLUE)
        self.assertEqual(edit_body_appearances(entries, bodies, ['left', 'right'], {0}, RED), entries)
        modified = [Box(9, 2, 2), Box(6, 3, 4), Box(4, 2, 2)]
        self.assertEqual(resolve_body_appearances(entries, modified, ['right', 'fresh', 'left']), {0: BLUE, 2: RED})
        self.assertEqual(resolve_body_appearances(entries, modified, ['right', 'left', 'left']), {0: BLUE})
        self.assertEqual(resolve_body_appearances(entries, modified, ['new', 'newer', None]), {})
        self.assertEqual(resolve_body_appearances(entries, bodies, ['left', 'right']), {0: RED, 1: BLUE})
        self.assertEqual(edit_body_appearances(entries, bodies, ['left', 'right'], {0}, None),
                         [{'body': 'right', 'color': BLUE}])

    def test_legacy_identity_does_not_guess_at_coincident_bodies(self):
        first, second = Box(2, 2, 2), Pos(8, 0, 0) * Box(2, 2, 2)
        entries = edit_body_appearances([], [first, second], [None, None], {0}, RED)
        self.assertEqual(resolve_body_appearances(entries, [second, first], [None, None]), {1: RED})
        self.assertEqual(resolve_body_appearances(entries, [first, Box(2, 2, 2)], [None, None]), {})
        with self.assertRaises(ValueError):
            edit_body_appearances(entries, [first, Box(2, 2, 2)], [None, None], {1}, BLUE)
        graph_state = edit_body_appearances(entries, [first, second], ['solid', 'other'], {0}, BLUE)
        self.assertEqual(graph_state, [{'body': 'solid', 'color': BLUE}])

    def test_legacy_descriptors_are_computed_once_and_named_only_styles_skip_them(self):
        bodies = [Pos(7 * i, 0, 0) * Box(2, 3, 4) for i in range(5)]
        entries = [{'body': describe_body(body), 'opacity': 55} for body in bodies]
        entries.append({'body': 'named', 'color': BLUE})
        names = [None, None, 'named', None, None]
        with patch('UI.model.body_appearance.describe_body', wraps=describe_body) as measure:
            self.assertEqual(resolve_body_styles(entries[-1:], bodies, names), {2: {'color': BLUE}})
            measure.assert_not_called()
            styles = resolve_body_styles(entries, bodies, names)
            self.assertEqual(measure.call_count, len(bodies))
            self.assertEqual(styles, {i: {'opacity': 55, **({'color': BLUE} if i == 2 else {})}
                                      for i in range(len(bodies))})

    def test_document_schema_validates_ids_rgb_shape_and_duplicate_references(self):
        self.assertNotIn('body_appearances', validate_document_view({}))
        cases = [None, {}, [None], [{'body': ' ', 'color': RED}], [{'body': 'id', 'color': '#a0b'}],
                 [{'body': 'x' * 181, 'color': RED}], [{'body': {'index': 0}, 'color': RED}],
                 [{'body': 'id', 'color': RED, 'opacity': 0.5}],
                 [{'body': 'id', 'color': RED}, {'body': 'id', 'color': BLUE}]]
        for entries in cases:
            with self.subTest(entries=entries):
                with self.assertRaises(ValueError):
                    validate_document_view({'body_appearances': entries})
        legacy = describe_body(Box(4, 5, 6))
        values = [{'body': legacy, 'color': '#C341E0'}]
        self.assertEqual(validate_body_appearances(values), [{'body': legacy, 'color': '#c341e0'}])
        normalized = validate_body_appearances(values)
        normalized[0]['body']['center'][0] = 77
        self.assertNotEqual(values, normalized)

    def test_snapshot_round_trip_with_two_appearances_and_unchanged_volume(self):
        graph, part = model()
        bodies = list(part.solids())
        ids = graph.body_names[graph.features[-1].id]
        colors = edit_body_appearances([], bodies, ids, {0}, RED)
        colors = edit_body_appearances(colors, bodies, ids, {1}, BLUE, opacity=50)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'colored.fcad'
            palette = [{'name': 'Safety orange', 'color': RED}, {'name': 'Ocean', 'color': BLUE}]
            save_snapshot(path, part, [], [], feature_graph=graph,
                          view={'body_appearances': colors, 'appearance_palette': palette})
            current, _, _, reopened, view = load_snapshot(path, include_feature_graph=True, include_view=True)
        self.assertAlmostEqual(current.volume, part.volume)
        self.assertEqual(view['body_appearances'], colors)
        self.assertEqual(view['appearance_palette'], palette)
        recalculated = reopened.results[reopened.features[-1].id]
        reopened_bodies = list(recalculated.solids())
        reopened_ids = reopened.body_names[reopened.features[-1].id]
        self.assertEqual(resolve_body_appearances(view['body_appearances'], reopened_bodies, reopened_ids),
                         {0: RED, 1: BLUE})
        self.assertEqual(resolve_body_styles(view['body_appearances'], reopened_bodies, reopened_ids),
                         {0: {'color': RED}, 1: {'color': BLUE, 'opacity': 50}})

    def test_palettes_validate_duplicate_names_and_keep_unused_colors(self):
        palette = edit_appearance_palette([], ' Accent ', RED)
        self.assertEqual(palette, [{'name': 'Accent', 'color': RED}])
        for invalid in ('Accent', 'aCCent', 'Ａccent', 'bad\nname', '\x00', ''):
            with self.subTest(invalid=invalid):
                with self.assertRaises(ValueError):
                    edit_appearance_palette(palette, invalid, BLUE)
        with self.assertRaises(ValueError):
            edit_appearance_palette(palette, 'Rose', RED.upper())
        edited = edit_appearance_palette(palette, 'Rose', BLUE, replaces=RED)
        self.assertEqual(edited, [{'name': 'Rose', 'color': BLUE}])
        self.assertEqual(remove_appearance_swatch(edited, BLUE), [])
        self.assertEqual(palette, [{'name': 'Accent', 'color': RED}])
        entries = [{'body': 'one', 'color': RED, 'opacity': 50}, {'body': 'suppressed', 'color': RED},
                   {'body': 'uncolored', 'opacity': 25}]
        recolored = replace_applied_color(entries, RED, BLUE)
        self.assertEqual(recolored, [{'body': 'one', 'color': BLUE, 'opacity': 50},
                                     {'body': 'suppressed', 'color': BLUE}, {'body': 'uncolored', 'opacity': 25}])
        self.assertEqual(entries[0]['color'], RED)

    def test_opacity_and_rgb_updates_are_independent(self):
        bodies = [Box(2, 2, 2)]
        entries = edit_body_appearances([], bodies, ['body'], [0], opacity=25)
        self.assertEqual(entries, [{'body': 'body', 'opacity': 25}])
        entries = edit_body_appearances(entries, bodies, ['body'], [0], RED)
        self.assertEqual(resolve_body_styles(entries, bodies, ['body']), {0: {'color': RED, 'opacity': 25}})
        self.assertEqual(edit_body_appearances(entries, bodies, ['body'], [0], opacity=100),
                         [{'body': 'body', 'color': RED}])
        self.assertEqual(edit_body_appearances(entries, bodies, ['body'], [0], None),
                         [{'body': 'body', 'opacity': 25}])
        for invalid in (False, 1, 0, 101, 33.3, '50', float('nan')):
            with self.assertRaises(ValueError):
                edit_body_appearances(entries, bodies, ['body'], [0], opacity=invalid)

    def test_vtk_rgba_preserves_actor_opacity_and_reports_translucency(self):
        part = Compound([Box(3, 4, 5), Pos(8, 0, 0) * Box(3, 4, 5)])
        owners = body_face_owners(part, list(part.solids()))
        actor = actor_for(part)
        self.assertEqual(actor.GetProperty().GetOpacity(), 1.)
        configure_body_coloring(actor, owners, {0: RED}, opacities={1: 50})
        data = np.unique(actor.mapper.dataset.cell_data[COLOR_ARRAY], axis=0).tolist()
        self.assertCountEqual(data, [[202, 53, 34, 255], [209, 216, 226, 128]])
        self.assertEqual(actor.GetProperty().GetOpacity(), 1.)
        self.assertTrue(actor.HasTranslucentPolygonalGeometry())
        configure_body_coloring(actor, owners, {0: RED})
        self.assertFalse(actor.HasTranslucentPolygonalGeometry())

    def test_vtk_direct_rgb_leaves_cell_and_active_scalar_identity_unchanged(self):
        part = Compound([Box(3, 4, 5), Pos(8, 0, 0) * Box(3, 4, 5)])
        owners = body_face_owners(part, list(part.solids()))
        self.assertEqual(set(owners), {0, 1})
        actor = actor_for(part)
        mesh = actor.mapper.dataset
        face_ids = mesh.cell_data['face_id'].copy()
        original_ids = mesh.cell_data['original_cell_ids'].copy()
        active = mesh.active_scalars_name
        configure_body_coloring(actor, owners, {0: RED, 1: BLUE})
        np.testing.assert_array_equal(mesh.cell_data['face_id'], face_ids)
        np.testing.assert_array_equal(mesh.cell_data['original_cell_ids'], original_ids)
        self.assertEqual(mesh.active_scalars_name, active)
        np.testing.assert_array_equal(np.unique(mesh.cell_data[COLOR_ARRAY][owners[face_ids] == 0], axis=0),
                                      [[202, 53, 34]])
        np.testing.assert_array_equal(np.unique(mesh.cell_data[COLOR_ARRAY][owners[face_ids] == 1], axis=0),
                                      [[35, 103, 175]])
        self.assertTrue(actor.GetMapper().GetScalarVisibility())
        self.assertEqual(actor.GetMapper().GetArrayName(), COLOR_ARRAY)
        configure_body_coloring(actor, owners, {})
        self.assertFalse(actor.GetMapper().GetScalarVisibility())
        self.assertNotIn(COLOR_ARRAY, mesh.cell_data)


class AppearancePanelTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        owner = self.owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        center = QtWidgets.QWidget(owner.window)
        owner.window.setCentralWidget(center)
        layout = QtWidgets.QHBoxLayout(center)
        owner.plotter = QtWidgets.QWidget(center)
        owner.plotter.setFocusPolicy(QtCore.Qt.StrongFocus)
        self.browser = owner.model_browser = ModelBrowser(center)
        layout.addWidget(self.browser)
        layout.addWidget(owner.plotter)
        self.graph, self.part = model()
        self.actor = actor_for(self.part)
        manager = self.manager = owner.action_manager = ActionManager(None)
        manager.parametric_graph = self.graph
        manager.current_part = self.part
        manager.plotter = SimpleNamespace(actors={'main_part': self.actor}, render=Mock(),
                                          renderer=vtk.vtkRenderer())
        manager.highlight_renderer = manager.plotter.renderer
        self.browser.refresh(manager)
        owner.report_status = Mock()
        owner.show_scene_operation = Mock()
        self.addCleanup(self.close_dialog)

    def close_dialog(self):
        if self.owner.show_scene_operation.called:
            dialog = self.owner.show_scene_operation.call_args.args[0]
            if dialog.drop_surfaces:
                dialog.reject()

    def open(self, keys=None):
        self.assertTrue(self.owner.open_appearance(keys))
        dialog, title = self.owner.show_scene_operation.call_args.args
        self.assertEqual(title, 'Appearance')
        return dialog

    def assert_colors(self, expected):
        self.assertEqual(self.browser._rendered_body_colors, expected)

    def test_planar_pattern_preview_cancel_reapply_and_clear_without_changing_color(self):
        face = next(i for i, owner in enumerate(self.browser.body_topology().owners) if owner == 0)
        dialog = self.open([('face', face)])
        self.assertEqual(dialog.targets, {face})
        style = {'kind': 'stripes', 'pitch_mm': 4., 'angle_deg': 0., 'strength': 60}
        baseline = self.browser._body_mesh
        self.assertTrue(dialog._preview_pattern(style))
        self.assertIsNotNone(self.browser.appearance_albedo_texture)
        self.assertIsNotNone(self.actor.GetProperty().GetTexture('albedoTex'))
        self.browser.set_appearance_display(False)
        self.assertIsNone(self.actor.GetProperty().GetTexture('albedoTex'))
        self.browser.set_appearance_display(True)
        self.assertIsNotNone(self.actor.GetProperty().GetTexture('albedoTex'))
        self.assertFalse(dialog._preview_pattern({**style, 'pitch_mm': -2.}))
        self.assertEqual(self.browser.face_appearance_snapshot(), [])
        dialog.finish_preview(QtWidgets.QDialog.Rejected)
        self.assertIsNone(self.browser.appearance_albedo_texture)
        self.assertIs(self.actor.GetMapper().GetInput(), baseline)
        other = self.open([('face', face)])
        self.assertTrue(other._paint({face}, BLUE))
        self.assertTrue(other._preview_pattern({**style, 'angle_deg': 90.}))
        other.finish_preview(QtWidgets.QDialog.Accepted)
        styles = self.browser.face_appearance_snapshot()
        self.assertEqual(styles[0]['color'], BLUE)
        self.assertEqual(styles[0]['pattern']['angle_deg'], 90.)
        remove = self.open([('face', face)])
        self.assertTrue(remove._preview_pattern(None))
        remove.finish_preview(QtWidgets.QDialog.Accepted)
        self.assertIsNone(self.browser.appearance_albedo_texture)
        self.assertEqual(self.browser.face_appearance_snapshot(), [{key: value for key, value in styles[0].items()
                                                                    if key != 'pattern'}])

    def test_browser_shares_body_descriptors_between_labels_colors_and_visibility(self):
        refs = [describe_body(body) for body in self.part.solids()]
        self.browser.body_labels = [{'reference': refs[0], 'name': 'Legacy bracket'}]
        self.browser.hidden_body_refs = [refs[1]]
        with patch('UI.main.model_browser.describe_body', wraps=describe_body) as measure:
            self.browser.refresh(self.manager)
            self.browser.set_body_appearances([{'body': refs[0], 'color': RED}])
            self.browser._resolve_hidden_bodies()
            self.assertEqual(measure.call_count, len(refs))
            self.assert_colors({0: RED})
            self.assertEqual(self.browser.hidden_bodies, {1})
            self.assertEqual(self.browser.object_rows[('body', 0)].text(0), 'Legacy bracket')

            # A different actor for the same part may have been remeshed.
            self.manager.plotter.actors['main_part'] = actor_for(self.part)
            self.browser.refresh(self.manager)
            self.assertEqual(measure.call_count, len(refs) * 2)
            self.assert_colors({0: RED})

            # A new document must not inherit the previous body's appearance.
            part = Compound([Pos(20, 0, 0) * Box(2, 3, 4)])
            self.manager.parametric_graph = None
            self.manager.current_part = part
            self.manager.plotter.actors['main_part'] = actor_for(part)
            self.browser.refresh(self.manager)
            self.assertEqual(measure.call_count, len(refs) * 2 + 1)
            self.assert_colors({})
            self.assertEqual(self.browser.hidden_bodies, set())
            self.assertNotEqual(self.browser.object_rows[('body', 0)].text(0), 'Legacy bracket')

    def test_preview_cancel_and_confirm_do_not_edit_the_feature_graph(self):
        undo = self.manager.graph_undo.copy()
        timeline = list(self.manager.timeline.entries)
        volume = self.part.volume
        dialog = self.open({('body', 0)})
        self.assertEqual(dialog.targets, {0})
        dialog.color.setText(RED)
        dialog.apply_button.click()
        self.assert_colors({0: RED})
        self.assertEqual(self.browser.body_appearance_snapshot(), [])
        dialog.reject()
        self.assert_colors({})
        self.assertFalse(self.actor.GetMapper().GetScalarVisibility())
        dialog = self.open({('body', 0)})
        self.browser.object_rows[('body', 1)].setSelected(True)
        self.assertEqual(dialog.targets, {0, 1})
        dialog.color.setText(BLUE)
        dialog.apply_button.click()
        dialog.accept()
        self.assert_colors({0: BLUE, 1: BLUE})
        self.assertEqual(len(self.browser.body_appearance_snapshot()), 2)
        self.assertIs(self.manager.parametric_graph, self.graph)
        self.assertIs(self.manager.current_part, self.part)
        self.assertEqual(self.manager.graph_undo, undo)
        self.assertEqual(self.manager.timeline.entries, timeline)
        self.assertAlmostEqual(self.part.volume, volume)
        self.assertIsNone(self.browser.body_target_picker)

    def test_named_finish_edit_preview_duplicate_and_favorites_keep_full_style(self):
        with tempfile.TemporaryDirectory() as folder:
            self.owner.settings = QtCore.QSettings(str(Path(folder) / 'settings.ini'), QtCore.QSettings.IniFormat)
            dialog = self.open({('body', 0)})
            finish = {'roughness': 22, 'metalness': 79}

            def customize(editor):
                self.assertFalse(editor.roughness.isEnabled())
                editor.finish_enabled.setChecked(True)
                editor.roughness.setValue(finish['roughness'])
                editor.metalness.setValue(finish['metalness'])
                return QtWidgets.QDialog.Accepted

            with patch.object(AppearanceSwatchDialog, 'exec', customize):
                self.assertTrue(dialog._new_asset(RED, 'Satin copper'))
            first = dialog.selected_swatch
            self.assertTrue(dialog.apply_color())
            self.assertIsNotNone(self.actor.GetProperty().GetTexture('materialTex'))
            self.assertEqual(self.browser.body_appearance_snapshot(), [])

            def inherited_properties(editor):
                self.assertTrue(editor.finish_enabled.isChecked())
                self.assertEqual(editor.roughness.value(), finish['roughness'])
                self.assertEqual(editor.metalness.value(), finish['metalness'])
                return QtWidgets.QDialog.Accepted

            with patch.object(AppearanceSwatchDialog, 'exec', inherited_properties):
                self.assertTrue(dialog._new_asset(RED, 'Satin copper', duplicate=True, finish=finish))
            second = dialog.selected_swatch
            self.assertNotEqual(first, second)
            self.assertEqual(dialog._asset(second)['finish'], finish)
            self.assertTrue(dialog._manage_favorite('Satin copper', RED, finish=finish))
            self.assertEqual(dialog.favorites.load(), [{'name': 'Satin copper', 'color': RED, 'finish': finish}])
            self.assertEqual(dialog.draft[0]['swatch'], first)
            dialog._remove_asset(first)
            self.assertEqual(dialog.draft[0]['finish'], finish)
            self.assertNotIn('swatch', dialog.draft[0])
            dialog.reject()
            self.assertIsNone(self.actor.GetProperty().GetTexture('materialTex'))
            self.assertEqual(self.browser.body_appearance_snapshot(), [])
            self.assertEqual(self.browser.appearance_palette_snapshot(), [])
            self.assertEqual(dialog.favorites.load()[0]['finish'], finish)

    def test_canvas_click_uses_body_not_face_and_invalid_color_is_ignored(self):
        dialog = self.open()
        self.assertFalse(dialog.apply_button.isEnabled())
        face1 = int(np.flatnonzero(dialog.face_owners == 1)[0])
        face0 = int(np.flatnonzero(dialog.face_owners == 0)[-1])
        with patch.object(self.manager, '_get_face_under_mouse', return_value=(face1, None)):
            dialog.scene_click()
        self.assertEqual(dialog.targets, {1})
        self.assertEqual(self.browser.selected_object_keys(), [('body', 1)])
        dialog.color.setText('#xyz000')
        self.assertFalse(dialog.apply_button.isEnabled())
        self.assertFalse(dialog.apply_color())
        self.assert_colors({})
        dialog.color.setText(RED)
        dialog.apply_button.click()
        with patch.object(self.manager, '_get_face_under_mouse', return_value=(face0, None)):
            dialog.scene_click()
        dialog.color.setText(BLUE)
        dialog.apply_button.click()
        dialog.accept()
        self.assert_colors({1: RED, 0: BLUE})

    def test_visibility_filter_and_wireframe_do_not_mutate_saved_appearances(self):
        dialog = self.open({('body', 0)})
        dialog.color.setText(RED)
        dialog.apply_button.click()
        dialog.accept()
        saved = self.browser.body_appearance_snapshot()
        self.browser.set_object_visibility({('body', 0): False})
        self.assertEqual(self.browser.hidden_bodies, {0})
        self.assertEqual(self.browser.body_appearance_snapshot(), saved)
        self.assertNotIn([202, 53, 34], self.actor.mapper.dataset.cell_data[COLOR_ARRAY].tolist())
        hidden = self.open({('body', 0)})
        hidden.color.setText(BLUE)
        hidden.apply_button.click()
        hidden.accept()
        self.assertNotIn([35, 103, 175], self.actor.mapper.dataset.cell_data[COLOR_ARRAY].tolist())
        self.browser.set_object_visibility({('body', 0): True})
        self.assertIn([35, 103, 175], self.actor.mapper.dataset.cell_data[COLOR_ARRAY].tolist())
        self.browser.set_appearance_display(False)
        self.assertFalse(self.actor.GetMapper().GetScalarVisibility())
        self.browser.set_appearance_display(True)
        self.assertTrue(self.actor.GetMapper().GetScalarVisibility())
        dialog = self.open({('body', 0)})
        self.assertTrue(dialog.reset_button.isEnabled())
        dialog.reset_button.click()
        dialog.accept()
        self.assertEqual(self.browser.body_appearance_snapshot(), [])
        self.assertNotIn(COLOR_ARRAY, self.actor.mapper.dataset.cell_data)

    def test_face_scope_draws_native_boundary_and_only_previews_specific_cells(self):
        dialog = self.open({('body', 0)})
        dialog.color.setText(RED)
        dialog.apply_button.click()
        self.browser.apply_body_opacity({0}, 50)
        dialog.browser.preview_body_appearances(dialog.draft)
        face = int(np.flatnonzero(dialog.face_owners == 0)[0])
        self.assertEqual(dialog.scope.currentIndex(), 0)
        dialog.scope.setCurrentIndex(1)
        self.assertEqual(dialog.targets, set())
        with patch.object(self.manager, '_get_face_under_mouse', return_value=(face, None)):
            dialog.scene_click()
        outline = dialog.face_outline
        self.assertIsNotNone(outline)
        self.assertFalse(outline.GetPickable())
        self.assertEqual(outline.GetMapper().GetInput().GetNumberOfLines(), 4)
        self.assertEqual(dialog.targets, {face})
        dialog.color.setText(BLUE)
        self.assertTrue(dialog.apply_color())
        colors = self.actor.mapper.dataset.cell_data[COLOR_ARRAY]
        ids = self.actor.mapper.dataset.cell_data['face_id']
        np.testing.assert_array_equal(np.unique(colors[ids == face, :3], axis=0), [[35, 103, 175]])
        self.assertEqual(self.browser.face_appearance_snapshot(), [])
        dialog.scope.setCurrentIndex(0)
        self.assertEqual(dialog.targets, {0})
        self.assertIsNone(dialog.face_outline)
        dialog.scope.setCurrentIndex(1)
        self.assertEqual(dialog.targets, {face})
        dialog.reject()
        self.assertIsNone(dialog.face_outline)
        self.assertEqual(self.browser.face_appearance_snapshot(), [])
        self.assertEqual(self.browser.body_opacity(0), 50)
        self.assertNotIn([35, 103, 175, 128], self.actor.mapper.dataset.cell_data[COLOR_ARRAY].tolist())

    def test_face_commit_inherits_opacity_and_reset_reveals_body_color(self):
        initial = self.open({('body', 0)})
        initial.color.setText(RED)
        initial.apply_button.click()
        initial.accept()
        self.browser.apply_body_opacity({0}, 50)
        face = int(np.flatnonzero(self.browser.body_topology().owners == 0)[0])
        dialog = self.open({('face', face)})
        self.assertEqual(dialog.scope.currentIndex(), 1)
        dialog.color.setText(BLUE)
        dialog.apply_button.click()
        dialog.accept()
        saved = self.browser.face_appearance_snapshot()
        mesh = self.actor.mapper.dataset
        is_face = mesh.cell_data['face_id'] == face
        np.testing.assert_array_equal(np.unique(mesh.cell_data[COLOR_ARRAY][is_face], axis=0), [[35, 103, 175, 128]])
        self.assertEqual(len(saved), 1)
        self.browser.set_object_visibility({('body', 0): False})
        self.assertNotIn([35, 103, 175, 128], self.actor.mapper.dataset.cell_data[COLOR_ARRAY].tolist())
        self.browser.set_object_visibility({('body', 0): True})
        self.assertEqual(self.browser.face_appearance_snapshot(), saved)
        dialog = self.open({('face', face)})
        self.assertTrue(dialog.reset_button.isEnabled())
        dialog.reset_button.click()
        dialog.accept()
        self.assertEqual(self.browser.face_appearance_snapshot(), [])
        self.assertIn([202, 53, 34, 128], self.actor.mapper.dataset.cell_data[COLOR_ARRAY].tolist())
        self.assertNotIn([35, 103, 175, 128], self.actor.mapper.dataset.cell_data[COLOR_ARRAY].tolist())

    def test_repainting_body_preserves_child_colors_unless_explicitly_cleared(self):
        owners = self.browser.body_topology().owners
        faces = {int(np.flatnonzero(owners == owner)[0]) for owner in (0, 1)}
        dialog = self.open({('face', face) for face in faces})
        dialog.color.setText(BLUE)
        dialog.apply_button.click()
        dialog.accept()
        before = self.browser.face_appearance_snapshot()
        self.assertEqual(len(before), 2)
        dialog = self.open({('body', 0)})
        dialog.color.setText(RED)
        dialog.apply_button.click()
        self.assertEqual(dialog.faces, before)
        dialog.clear_faces.setChecked(True)
        dialog.apply_button.click()
        self.assertEqual(len(dialog.faces), 1)
        self.assertEqual(self.browser.face_appearance_snapshot(), before)
        dialog.reject()
        self.assertEqual(self.browser.face_appearance_snapshot(), before)
        dialog = self.open({('body', 0)})
        dialog.color.setText(RED)
        dialog.clear_faces.setChecked(True)
        dialog.apply_button.click()
        dialog.accept()
        self.assert_colors({0: RED})
        remaining = self.browser.face_appearance_snapshot()
        self.assertEqual(len(remaining), 1)
        self.assertEqual(remaining[0]['body'], self.browser._current_body_ids()[1])

    def test_face_palette_drag_updates_usage_and_explicit_saved_swatch_recolor(self):
        face = int(np.flatnonzero(self.browser.body_topology().owners == 0)[0])
        dialog = self.open({('face', face)})

        class PaletteDrop(QtGui.QDropEvent):
            def __init__(self, source):
                self.origin = source
                self.payload = QtCore.QMimeData()
                self.payload.setData(COLOR_MIME, RED.encode('ascii'))
                super().__init__(QtCore.QPointF(5, 5), QtCore.Qt.CopyAction, self.payload,
                                 QtCore.Qt.LeftButton, QtCore.Qt.NoModifier)

            def source(self):
                return self.origin

        with patch.object(dialog, '_drop_target', wraps=lambda surface, point: dialog._target_from_face(face)):
            paint = PaletteDrop(dialog.library)
            self.assertTrue(dialog.eventFilter(self.owner.plotter, paint))
            self.assertTrue(paint.isAccepted())
        dialog.accept()
        self.browser.set_appearance_palette([{'name': 'Stripe', 'color': RED}])
        dialog = self.open({('face', face)})
        self.assertIn('Faces: 1', dialog.in_design.item(1).toolTip())

        def rename_and_recolor(prompt):
            prompt.name.setText('Stripe blue')
            prompt.hex.setText(BLUE)
            prompt.update_bodies.setChecked(True)
            return QtWidgets.QDialog.Accepted

        with patch.object(AppearanceSwatchDialog, 'exec', rename_and_recolor):
            self.assertTrue(dialog._edit_swatch(RED, 'Stripe', replaces=RED))
        self.assertEqual(self.browser.face_appearance_snapshot()[0]['color'], RED)
        dialog.accept()
        self.assertEqual(self.browser.face_appearance_snapshot()[0]['color'], BLUE)
        self.assertEqual(self.browser.appearance_palette_snapshot(), [{'name': 'Stripe blue', 'color': BLUE}])

    def test_graph_rebuild_attaches_new_actor_to_saved_colors(self):
        dialog = self.open({('body', 0)})
        dialog.color.setText(RED)
        dialog.apply_button.click()
        dialog.accept()
        graph = FeatureGraph.from_data(self.graph.to_data())
        graph.rebuild()
        new_part = graph.results[graph.features[-1].id]
        actor = actor_for(new_part)
        self.manager.parametric_graph = graph
        self.manager.current_part = new_part
        self.manager.plotter.actors['main_part'] = actor
        self.browser.refresh(self.manager)
        self.assertIn([202, 53, 34], actor.mapper.dataset.cell_data[COLOR_ARRAY].tolist())
        self.assert_colors({0: RED})
        self.browser.set_body_appearances([])
        self.assertFalse(actor.GetMapper().GetScalarVisibility())

    def test_body_eye_drops_hidden_picks_but_keeps_unrelated_exact_face_and_edge(self):
        manager = self.manager
        manager._cache_body_topology()
        manager._canonical_body_mesh = self.actor.mapper.dataset
        a, b = self.part.solids()
        face_a = manager._body_faces.index(a.faces()[0])
        face_b = manager._body_faces.index(b.faces()[0])
        edge_a = manager._body_edges.index(a.edges()[0])
        edge_b = manager._body_edges.index(b.edges()[0])
        point_a, point_b = tuple(a.vertices()[0].center()), tuple(b.vertices()[0].center())
        manager.selected_face_ids.update((face_a, face_b))
        manager.selected_edge_indices.update((edge_a, edge_b))
        manager._toggle_vertex(point_a, render=False)
        manager._toggle_vertex(point_b, render=False)
        self.browser.set_object_visibility({('body', 1): False})
        self.assertEqual(manager.selected_face_ids, {face_a})
        self.assertEqual(manager.selected_edge_indices, {edge_a})
        self.assertEqual(set(manager.selected_vertices), {point_a})
        self.browser.set_object_visibility({('body', 0): False})
        self.assertFalse(manager.selected_face_ids or manager.selected_edge_indices or manager.selected_vertices)

    def test_filter_and_explicit_browser_context_action(self):
        self.browser.object_command_requested.connect(self.owner.run_browser_object_command)
        row = self.browser.object_rows[('body', 1)]
        action = next(a for a in self.browser._object_menu(row).actions() if a.text() == 'Appearance…')
        action.trigger()
        dialog = self.owner.show_scene_operation.call_args.args[0]
        self.assertEqual(dialog.targets, {1})
        dialog.search.setText('metal brass')
        visible = [dialog.library.item(i).text() for i in range(dialog.library.count())
                   if not dialog.library.item(i).isHidden()]
        self.assertEqual(visible, ['Brass'])
        dialog.search.setText('unrecognized paint')
        self.assertFalse(dialog.empty_library.isHidden())
        dialog.reject()

    def test_builtin_swatch_search_is_bilingual_but_favorites_keep_canonical_name(self):
        language = ShellLanguage(self.owner)
        self.addCleanup(self.app.removeEventFilter, language)
        language.locale = 'Russian'
        self.owner.shell_language = language
        case_settings = self.enterContext(tempfile.TemporaryDirectory())
        self.owner.settings = QtCore.QSettings(str(Path(case_settings, 'appearance.ini')), QtCore.QSettings.IniFormat)
        dialog = self.open({('body', 0)})
        for query in ('металл латунь', 'metal brass', 'metal латунь', '#bf9e59'):
            with self.subTest(query=query):
                dialog.search.setText(query)
                match, = [dialog.library.item(i) for i in range(dialog.library.count())
                          if not dialog.library.item(i).isHidden()]
                self.assertEqual(match.text(), 'Латунь')
                self.assertEqual(match.data(COLOR_ROLE), '#bf9e59')
                self.assertEqual(match.data(BUILTIN_NAME_ROLE), 'Brass')
        chosen = []

        def favorite():
            menu = self.app.activePopupWidget()
            if not isinstance(menu, QtWidgets.QMenu):
                return
            try:
                action = next((action for action in menu.actions()
                               if action.text() in ('Copy to Favorites', 'Копировать в избранное')), None)
                if action is not None:
                    chosen.append(action.text())
                    action.trigger()
            finally:
                menu.close()

        with patch.object(dialog.library, 'itemAt', return_value=match):
            QtCore.QTimer.singleShot(0, favorite)
            dialog._show_swatch_menu(QtCore.QPoint(), library=True)
        self.assertEqual(len(chosen), 1)
        self.assertEqual(dialog.favorites.load(), [{'name': 'Brass', 'color': '#bf9e59'}])
        self.owner.settings.sync()
        dialog.reject()

    def test_custom_appearance_menu_and_checked_opacity_follow_multiselection(self):
        self.open({('body', 0)}).reject()
        self.browser.object_command_requested.connect(self.owner.run_browser_object_command)
        self.browser.setCurrentItem(self.browser.object_rows[('body', 0)])
        self.browser.object_rows[('body', 1)].setSelected(True)
        self.owner.panel_inputs = Mock()
        self.owner.panel_inputs.getInt.return_value = (64, True)

        def menu():
            body = self.browser.object_rows[('body', 0)]
            root = self.browser._object_menu(body)
            self.addCleanup(lambda: root.hide())
            return next(child for child in root.findChildren(QtWidgets.QMenu) if child.title() == 'Opacity Control')

        self.assertTrue(menu().actions()[0].isChecked())
        next(a for a in menu().actions() if a.text() == '50%').trigger()
        self.assertEqual([self.browser.body_opacity(i) for i in range(2)], [50, 50])
        self.assertTrue(next(a for a in menu().actions() if a.text() == '50%').isChecked())
        next(a for a in menu().actions() if a.text() == 'Custom Opacity…').trigger()
        self.assertEqual([self.browser.body_opacity(i) for i in range(2)], [64, 64])
        self.owner.panel_inputs.getInt.assert_called_once_with(self.owner.window, 'Custom Opacity',
                                                                'Opacity (%)', 50, 10, 100, 1)
        self.owner.panel_inputs.getInt.return_value = (22, False)
        next(a for a in menu().actions() if a.text() == 'Custom Opacity…').trigger()
        self.assertEqual([self.browser.body_opacity(i) for i in range(2)], [64, 64])

    def test_saved_swatches_and_explicit_recolor_are_part_of_the_same_transaction(self):
        def choose(prompt, name, color, update):
            prompt.name.setText(name)
            prompt.hex.setText(color)
            prompt.update_bodies.setChecked(update)
            self.assertTrue(prompt.buttons.button(QtWidgets.QDialogButtonBox.Save).isEnabled())
            return QtWidgets.QDialog.Accepted

        dialog = self.open({('body', 0)})
        dialog.color.setText(RED)
        dialog.apply_color()
        with patch.object(AppearanceSwatchDialog, 'exec', lambda prompt: choose(prompt, 'Housing', RED, False)):
            self.assertTrue(dialog._edit_swatch(RED, RED))
        self.assertEqual(self.browser.appearance_palette_snapshot(), [])
        dialog.accept()
        self.assertEqual(self.browser.appearance_palette_snapshot(), [{'name': 'Housing', 'color': RED}])
        dialog = self.open()
        with patch.object(AppearanceSwatchDialog, 'exec', lambda prompt: choose(prompt, 'Housing blue', BLUE, True)):
            self.assertTrue(dialog._edit_swatch(RED, 'Housing', replaces=RED))
        self.assert_colors({0: BLUE})
        self.assertEqual(self.browser.appearance_palette_snapshot(), [{'name': 'Housing', 'color': RED}])
        dialog.reject()
        self.assert_colors({0: RED})
        dialog = self.open()
        dialog._remove_swatch(RED)
        dialog.accept()
        self.assertEqual(self.browser.appearance_palette_snapshot(), [])
        self.assert_colors({0: RED})

    def test_appearance_drop_accepts_only_its_palette_and_default_resets(self):
        dialog = self.open({('body', 0), ('body', 1)})
        row = self.browser.object_rows[('body', 1)]

        class PaletteDrop(QtGui.QDropEvent):
            def __init__(self, value, source):
                self.origin = source
                self.payload = QtCore.QMimeData()
                self.payload.setData(COLOR_MIME, value)
                super().__init__(QtCore.QPointF(5, 5), QtCore.Qt.CopyAction, self.payload,
                                 QtCore.Qt.LeftButton, QtCore.Qt.NoModifier)

            def source(self):
                return self.origin

        surface = self.browser.viewport()
        with patch.object(self.browser, 'itemAt', return_value=row):
            bad = PaletteDrop(RED.encode('ascii'), self.browser)
            self.assertFalse(dialog.eventFilter(surface, bad))
            self.assertFalse(bad.isAccepted())
            paint = PaletteDrop(RED.encode('ascii'), dialog.library)
            self.assertTrue(dialog.eventFilter(surface, paint))
            self.assertTrue(paint.isAccepted())
            self.assert_colors({0: RED, 1: RED})
            reset = PaletteDrop(DEFAULT_SWATCH, dialog.in_design)
            self.assertTrue(dialog.eventFilter(surface, reset))
            self.assert_colors({})
        dialog.reject()
        self.assertEqual(self.browser.body_appearance_snapshot(), [])

    def test_duplicate_swatch_rename_recolor_and_freeze_use_identity_not_rgb(self):
        def choose(prompt, name, color):
            prompt.name.setText(name)
            prompt.hex.setText(color)
            self.assertTrue(prompt.buttons.button(QtWidgets.QDialogButtonBox.Save).isEnabled())
            return QtWidgets.QDialog.Accepted

        palette = self.open({('body', 0)})
        with patch.object(AppearanceSwatchDialog, 'exec', lambda prompt: choose(prompt, 'Main', RED)):
            self.assertTrue(palette._new_asset(RED, 'Main'))
        original = palette.palette[0]['id']
        with patch.object(AppearanceSwatchDialog, 'exec', lambda prompt: choose(prompt, 'Trim', RED)):
            self.assertTrue(palette._new_asset(RED, 'Main', duplicate=True))
        trim = palette.palette[1]['id']
        self.assertNotEqual(original, trim)
        self.assertEqual(palette.in_design.item(1).data(ASSET_ROLE), original)
        self.assertTrue(palette._apply_swatch(palette.in_design.item(1)))
        palette.targets = {1}
        palette.color.setText(BLUE)
        palette.color.setText(RED)
        self.assertIsNone(palette.selected_swatch)
        self.assertTrue(palette.apply_color())
        face = int(np.flatnonzero(palette.face_owners == 0)[0])
        palette.scope.setCurrentIndex(1)
        palette.targets = {face}
        self.assertTrue(palette._apply_swatch(palette.in_design.item(2)))
        self.assertIn('Faces: 1', palette.in_design.item(2).toolTip())
        palette.accept()

        dialog = self.open()
        with patch.object(AppearanceSwatchDialog, 'exec', lambda prompt: choose(prompt, 'Primary', BLUE)):
            self.assertTrue(dialog._edit_asset(original, RED, 'Main'))
        self.assertEqual([(item['color'], item.get('swatch')) for item in dialog.draft],
                         [(BLUE, original), (RED, None)])
        self.assertEqual(dialog.faces[0]['color'], RED)
        self.assertEqual(dialog.faces[0]['swatch'], trim)
        self.assertEqual(self.browser.body_appearance_snapshot()[0]['color'], RED)
        dialog.reject()
        self.assertEqual(self.browser.body_appearance_snapshot()[0]['color'], RED)

        dialog = self.open()
        with patch.object(AppearanceSwatchDialog, 'exec', lambda prompt: choose(prompt, 'Primary', BLUE)):
            self.assertTrue(dialog._edit_asset(original, RED, 'Main'))
        dialog._remove_asset(original)
        dialog.accept()
        self.assertEqual(self.browser.body_appearance_snapshot()[0]['color'], BLUE)
        self.assertNotIn('swatch', self.browser.body_appearance_snapshot()[0])
        self.assertEqual(self.browser.face_appearance_snapshot()[0]['swatch'], trim)
        self.assertEqual(self.browser.appearance_palette_snapshot(), [{'id': trim, 'name': 'Trim', 'color': RED}])

    def test_drag_accepts_only_live_design_swatch_id_and_favorites_remain_local(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.owner.settings = QtCore.QSettings(str(Path(directory.name) / 'favorites.ini'), QtCore.QSettings.IniFormat)
        self.owner.settings.setValue(FAVORITES_KEY, 'bad JSON')
        dialog = self.open({('body', 0)})
        with patch.object(AppearanceSwatchDialog, 'exec', lambda _dialog: QtWidgets.QDialog.Accepted):
            self.assertTrue(dialog._new_asset(RED, 'Shared'))
        identity = dialog.palette[0]['id']
        row = self.browser.object_rows[('body', 0)]

        class PaletteDrop(QtGui.QDropEvent):
            def __init__(self, value, source):
                self.origin = source
                self.payload = QtCore.QMimeData()
                self.payload.setData(COLOR_MIME, value)
                super().__init__(QtCore.QPointF(5, 5), QtCore.Qt.CopyAction, self.payload,
                                 QtCore.Qt.LeftButton, QtCore.Qt.NoModifier)

            def source(self):
                return self.origin

        with patch.object(self.browser, 'itemAt', return_value=row):
            surface = self.browser.viewport()
            payload = ASSET_PREFIX + identity.encode('ascii')
            for value, source in ((payload, dialog.library), (ASSET_PREFIX + b'a' * 32, dialog.in_design)):
                invalid = PaletteDrop(value, source)
                self.assertFalse(dialog.eventFilter(surface, invalid))
                self.assertFalse(invalid.isAccepted())
            valid = PaletteDrop(payload, dialog.in_design)
            self.assertTrue(dialog.eventFilter(surface, valid))
            self.assertEqual(dialog.draft[0]['swatch'], identity)
        self.assertTrue(dialog._manage_favorite('Shared', RED))
        dialog.reject()
        self.assertEqual(self.browser.body_appearance_snapshot(), [])
        self.assertEqual(self.browser.appearance_palette_snapshot(), [])
        other = self.open({('body', 0)})
        other.library_source.setCurrentIndex(1)
        self.assertEqual(other.library.count(), 1)
        item = other.library.item(0)
        self.assertEqual(item.text(), 'Shared')
        self.assertIsNone(item.data(ASSET_ROLE))
        self.assertTrue(other._apply_swatch(item))
        self.assertEqual(other.draft[0]['color'], RED)
        self.assertNotIn('swatch', other.draft[0])
        other.search.setText('invalid filter')
        self.assertTrue(other.library.item(0).isHidden())
        other.search.clear()
        self.assertTrue(other._manage_favorite('Shared', RED, remove=True))
        self.assertEqual(other.library.count(), 0)
        other.reject()

    def test_shortcut_on_canvas_is_a_regular_letter_in_a_text_field(self):
        owner = self.owner
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        settings = QtCore.QSettings(str(Path(directory.name) / 'settings.ini'), QtCore.QSettings.IniFormat)
        owner.settings = settings
        owner.shortcuts, owner.shortcut_registry = [], {}
        owner.command_actions = {key: QtGui.QAction(owner.window)
                                 for key in ('extrude', 'hole', 'press_pull', 'inspect', 'fit', 'appearance')}
        owner.register_design_shortcuts()
        text = QtWidgets.QLineEdit(owner.window.centralWidget())
        owner.window.centralWidget().layout().addWidget(text)
        owner.window.show()
        owner.window.activateWindow()
        text.setFocus()
        self.app.processEvents()
        QtTest.QTest.keyClick(text, QtCore.Qt.Key_A)
        self.assertEqual(text.text(), 'a')
        self.assertFalse(owner.show_scene_operation.called)
        owner.plotter.setFocus()
        self.app.processEvents()
        QtTest.QTest.keyClick(owner.plotter, QtCore.Qt.Key_A)
        self.assertIsInstance(owner.show_scene_operation.call_args.args[0], AppearanceDialog)
        self.assertEqual(owner.command_actions['appearance'].property('shortcutLabel'), 'A')

    def test_selection_highlights_and_drop_flags_restored_on_cancel(self):
        self.manager.highlight_actor = vtk.vtkActor()
        self.manager.highlight_actor.VisibilityOn()
        self.assertFalse(self.owner.plotter.acceptDrops())
        dialog = self.open({('body', 0)})
        self.assertFalse(self.manager.highlight_actor.GetVisibility())
        self.assertTrue(self.owner.plotter.acceptDrops())
        dialog.reject()
        self.assertTrue(self.manager.highlight_actor.GetVisibility())
        self.assertFalse(self.owner.plotter.acceptDrops())


if __name__ == '__main__':
    unittest.main()
