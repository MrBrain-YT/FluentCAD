"""Boundary Fill reviews analytic sides independently of ambiguous old keys."""

import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import zipfile

import build123d as cad
from PySide6 import QtCore, QtWidgets
from shiboken6 import isValid

import test_fusion_fillet_flow as flow_fixture
from test_round_face_modifications import _frozen
from test_sketch_scene_constraints import dispose_viewport_test_widget
from UI.model.boundary_fill import boundary_cells, cell_records, resolve_cells
from UI.model.boundary_fill_analytic import (
    BOUNDARY_ANALYTIC_REVIEW, BOUNDARY_ANALYTIC_VERSION, boundary_cells_with_sides, verify_boundary_analytic_review,
)
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.geometry_references import make_reference
from UI.model.snapshot import load_snapshot, save_snapshot


def stock_and_sheet(radius=2.):
    return (cad.Solid.make_box(20., 16., 12., cad.Plane(origin=(-10., -8., -6.))),
            cad.Solid.make_sphere(radius).faces()[0])


class BoundaryAnalyticTest(unittest.TestCase):
    def test_sphere_creates_an_exact_replayable_inside_and_outside_key(self):
        stock, sphere = stock_and_sheet()
        base = boundary_cells((stock,), sheets=(sphere,))
        self.assertEqual(len(base), 2)
        self.assertEqual(len({cell.key for cell in base}), 1)
        cells, signature = boundary_cells_with_sides((stock,), sheets=(sphere,))
        inside, = (i for i, cell in enumerate(cells) if cell.sides == (-1,))
        self.assertAlmostEqual(cells[inside].solid.volume, 4.*math.pi*8./3.)
        recipe = cell_records(cells, [inside])
        self.assertNotIn('witness', recipe[0])
        stock, edited = stock_and_sheet(3.)
        updated, next_signature = boundary_cells_with_sides((stock,), sheets=(edited,))
        verify_boundary_analytic_review(signature, next_signature)
        selected, = resolve_cells(updated, recipe)
        self.assertAlmostEqual(updated[selected].solid.volume, 4.*math.pi*27./3., places=6)

    def test_sheet_flip_and_changed_partition_are_never_silently_reused(self):
        stock, _ = stock_and_sheet()
        divider = cad.Face.make_rect(30., 30., cad.Plane(origin=(0., 0., 0.)))
        _, recipe = boundary_cells_with_sides((stock,), sheets=(divider,))
        _, reversed_signature = boundary_cells_with_sides((stock,), sheets=(-divider,))
        with self.assertRaisesRegex(ValueError, 'reversed its side'):
            verify_boundary_analytic_review(recipe, reversed_signature)
        outside = divider.translate((0., 0., 12.))
        with self.assertRaisesRegex(ValueError, 'bound at least one'):
            boundary_cells_with_sides((stock,), sheets=(outside,))
        forged = dict(recipe, keys=recipe['keys'][:-1])
        with self.assertRaisesRegex(ValueError, 'partition changed'):
            verify_boundary_analytic_review(forged, recipe)

    def test_graph_and_snapshot_keep_cell_link_when_spherical_tool_changes(self):
        stock, _ = stock_and_sheet()
        base = _frozen(stock)
        tool = Feature.create('Sphere tool', 'primitive', {'type': 'sphere', 'dimensions': ['r']}, base.id)
        graph = FeatureGraph([base, tool], {'r': 2.})
        source = graph.latest_solid
        names = graph.body_names[tool.id]
        i = next(i for i, f in enumerate(source.faces()) if f.geom_type == cad.GeomType.SPHERE)
        face = source.faces()[i]
        cells, signature = boundary_cells_with_sides((source.solids()[0],), sheets=(face,))
        inside, = (j for j, cell in enumerate(cells) if cell.sides == (-1,))
        args = {'base_id': tool.id, 'boundary_tools': [{'kind': 'body', 'reference': names[0]}, {'kind': 'face',
                'reference': make_reference(tool.id, source, 'face', i, names, body_frame=True)}],
                'boundary_cells': cell_records(cells, [inside]), 'operation': 'new_body', 'keep_tools': True,
                BOUNDARY_ANALYTIC_REVIEW: signature}
        step = Feature.create('Tracked inside cell', 'boundary_fill', args, tool.id)
        built = graph.inserting(len(graph.features), [step])
        self.assertEqual(feature_dependencies(step), {tool.id})
        self.assertEqual(built.body_names[step.id][:2], names)
        built.set_parameters({'r': 3.})
        self.assertAlmostEqual(built.latest_solid.solids()[-1].volume, 36.*math.pi, places=6)
        with TemporaryDirectory() as work:
            path = Path(work) / 'Analytic sides.fcad'
            save_snapshot(path, built.latest_solid, [], [], feature_graph=built)
            with zipfile.ZipFile(path) as archive:
                entries = {name: archive.read(name) for name in archive.namelist()}
            manifest = json.loads(entries['manifest.json'])
            self.assertEqual(manifest['version'], BOUNDARY_ANALYTIC_VERSION)
            rebuilt = load_snapshot(path, include_feature_graph=True)[-1]
            self.assertEqual(rebuilt.body_names[step.id], built.body_names[step.id])
            manifest['version'] -= 1
            entries['manifest.json'] = json.dumps(manifest)
            with zipfile.ZipFile(path, 'w') as archive:
                for name, value in entries.items():
                    archive.writestr(name, value)
            with self.assertRaisesRegex(ValueError, 'analytic-side archive'):
                load_snapshot(path, include_feature_graph=True)


class BoundaryAnalyticViewportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        flow_fixture.FusionModifyFlowTest.setUp(self)

    def close_dialog(self):
        flow_fixture.FusionModifyFlowTest.close_dialog(self)

    def close_owned(self, dialog):
        if isValid(dialog) and self.owner.active_operation_dialog is dialog:
            dialog.reject()
        dispose_viewport_test_widget(dialog)

    def test_select_reviewed_inside_cell_reopen_and_undo(self):
        stock, _ = stock_and_sheet()
        source = _frozen(stock, cad.Solid.make_sphere(2.))
        graph = FeatureGraph([source])
        owner, manager = self.owner, self.owner.action_manager
        manager.install_parametric_graph(graph, reset_history=True)
        original = manager.current_part
        names = graph.body_names[source.id]
        sphere = next(i for i, face in enumerate(original.faces()) if face.geom_type == cad.GeomType.SPHERE)
        dialog = owner.open_boundary_fill()
        self.addCleanup(self.close_owned, dialog)
        for i in range(dialog.tools.topLevelItemCount()):
            item = dialog.tools.topLevelItem(i)
            data = item.data(0, QtCore.Qt.UserRole)
            item.setCheckState(0, QtCore.Qt.Checked if data == {'kind':'body', 'reference':names[0]} else QtCore.Qt.Unchecked)
        dialog.toggle_face_pick()
        with patch.object(manager, '_get_face_under_mouse', return_value=(sphere, None)):
            dialog.scene_click()
        dialog.analytic_sides.setChecked(True)
        self.assertFalse(dialog.ok.isEnabled())
        dialog.find_cells()
        self.assertEqual(len(dialog.cells), 2)
        index, = (i for i, cell in enumerate(dialog.cells) if cell.sides == (-1,))
        self.assertEqual(dialog.side_tool.count(), 1)
        dialog.side_choice.setCurrentIndex(dialog.side_choice.findData(-1))
        dialog.side_select.click()
        self.assertEqual(dialog.cell_list.topLevelItem(index).checkState(0), QtCore.Qt.Checked)
        self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
        self.assertIs(manager.current_part, original)
        dialog.ok.click()
        step = manager.parametric_graph.features[-1]
        self.assertIn(BOUNDARY_ANALYTIC_REVIEW, step.parameters)
        self.assertNotIn('witness', step.parameters['boundary_cells'][0])
        edit = owner.open_boundary_fill(editing=step)
        self.addCleanup(self.close_owned, edit)
        self.assertTrue(edit.analytic_sides.isChecked())
        self.assertEqual(edit.cell_list.topLevelItem(index).checkState(0), QtCore.Qt.Checked)
        self.assertTrue(edit.ok.isEnabled(), edit.message.text())
        edit.reject()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
