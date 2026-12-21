"""Independently adjusted Boundary Fill tools retain exact geometry and replay."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import zipfile

import build123d as cad
from PySide6 import QtCore

from test_round_face_modifications import _frozen
import test_zz_boundary_fill_analytic as analytic
from UI.model.boundary_fill import boundary_cells, cell_records
from UI.model.boundary_fill_analytic import BOUNDARY_ANALYTIC_REVIEW, boundary_cells_with_sides
from UI.model.boundary_fill_feature import boundary_tools, tool_records
from UI.model.boundary_fill_tool_options import (
    BOUNDARY_TOOL_OPTIONS, BOUNDARY_TOOL_OPTIONS_VERSION, adjust_sheet, extend_sheets,
)
from UI.model.expressions import evaluate_expression
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.geometry_references import make_reference
from UI.model.snapshot import load_snapshot, save_snapshot


def adjustment(offset=0., extend=False):
    return {BOUNDARY_TOOL_OPTIONS: {'offset': offset, 'extend': extend}}


class BoundaryToolOptionsTest(unittest.TestCase):
    def test_offset_work_plane_is_replayed_with_parameter_and_keeps_body_identity(self):
        stock, _ = analytic.stock_and_sheet()
        root = _frozen(stock)
        start = FeatureGraph([root], {'yshift': '2 mm'})
        names = start.body_names[root.id]
        params = {'base_id': root.id, 'boundary_tools': [{'kind':'body', 'reference':names[0]},
                    {'kind':'plane', 'origin':'XY', **adjustment('yshift')}],
                  'operation':'new_body', 'keep_tools':True}
        solids, planes, _, _ = boundary_tools(params, start.latest_solid, root.id, names, {},
                                               lambda value, dimension: evaluate_expression(value, start.values_for(),
                                                                                            expected=dimension))
        self.assertEqual(planes[0].origin.Z, 2.)
        cells = boundary_cells(solids, planes=planes)
        i, = (i for i, cell in enumerate(cells) if cell.sides == (1,))
        params['boundary_cells'] = cell_records(cells, [i])
        step = Feature.create('Offset stock cell', 'boundary_fill', params, root.id)
        graph = start.inserting(1, [step])
        out_names = graph.body_names[step.id]
        self.assertEqual(out_names[0], names[0])
        self.assertAlmostEqual(graph.latest_solid.solids()[-1].volume, 20.*16.*4.)
        graph.set_parameters({'yshift':'3 mm'})
        self.assertEqual(graph.body_names[step.id], out_names)
        self.assertAlmostEqual(graph.latest_solid.solids()[-1].volume, 20.*16.*3.)
        with TemporaryDirectory() as work:
            path = Path(work) / 'Adjusted tool.fcad'
            save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph)
            with zipfile.ZipFile(path) as archive:
                files = {name: archive.read(name) for name in archive.namelist()}
            manifest = json.loads(files['manifest.json'])
            self.assertEqual(manifest['version'], BOUNDARY_TOOL_OPTIONS_VERSION)
            restored = load_snapshot(path, include_feature_graph=True)[-1]
            self.assertEqual(restored.body_names[step.id], out_names)
            self.assertAlmostEqual(restored.latest_solid.solids()[-1].volume, 20.*16.*3.)
            manifest['version'] -= 1
            files['manifest.json'] = json.dumps(manifest)
            with zipfile.ZipFile(path, 'w') as archive:
                for name, value in files.items():
                    archive.writestr(name, value)
            with self.assertRaisesRegex(ValueError, 'tool options archive'):
                load_snapshot(path, include_feature_graph=True)

    def test_explicit_extend_removes_planar_trims_and_preserves_oriented_offset(self):
        stock, _ = analytic.stock_and_sheet()
        face = -cad.Face.make_rect(2., 2.)
        moved = adjust_sheet(face, False, 2.)
        self.assertAlmostEqual(moved.center().Z, -2.)
        self.assertEqual(len(boundary_cells((stock,), sheets=(moved,))), 1)
        extended, = extend_sheets((stock,), (), ((moved, True),))
        self.assertLess(extended.normal_at().Z, -.99)
        cells, _ = boundary_cells_with_sides((stock,), sheets=(extended,))
        self.assertEqual(len(cells), 2)
        volumes = {cell.sides[0]:cell.solid.volume for cell in cells}
        self.assertAlmostEqual(volumes[-1], 20.*16.*8.)
        self.assertAlmostEqual(volumes[1], 20.*16.*4.)

    def test_bounded_cylinder_extension_after_offset_splits_stock_at_exact_radius(self):
        stock, _ = analytic.stock_and_sheet()
        sleeve = cad.Solid.make_cylinder(2., 2., angle=160.)
        face, = (face for face in sleeve.faces() if face.geom_type == cad.GeomType.CYLINDER)
        offset = adjust_sheet(face, True, 1.)
        with self.assertRaisesRegex(ValueError, 'finite tools'):
            extend_sheets((), (), ((offset, True),))
        extended, = extend_sheets((stock,), (), ((offset, True),))
        cells, signature = boundary_cells_with_sides((stock,), sheets=(extended,))
        self.assertEqual(signature['marks'], [{'kind':'cylinder', 'direction':None}])
        inside, = (cell for cell in cells if cell.sides == (-1,))
        self.assertAlmostEqual(inside.solid.volume, math.pi*9.*12., places=6)

    def test_forged_records_and_unsupported_shell_edits_are_rejected(self):
        for row in (
            {'kind':'body', 'reference':'one', **adjustment(2.)},
            {'kind':'plane', 'origin':'XY', **adjustment(0., True)},
            {'kind':'plane', 'origin':'XY', **adjustment(float('inf'))},
            {'kind':'plane', 'origin':'XY', **adjustment(True)},
            {'kind':'plane', 'origin':'XY', **adjustment('  ')},
            {'kind':'plane', 'origin':'XY', BOUNDARY_TOOL_OPTIONS:{'extend':False}},
        ):
            with self.subTest(row=row), self.assertRaisesRegex(ValueError, 'Boundary Fill'):
                tool_records({'boundary_tools':[row]})
        with self.assertRaisesRegex(ValueError, 'one exact'):
            adjust_sheet(cad.Shell([cad.Face.make_rect(2., 3.)]), True, 0.)


class BoundaryToolOptionsViewportTest(analytic.BoundaryAnalyticViewportTest):
    # The inherited entry-point fixture also reruns the legacy analytic flow.
    def test_work_plane_expression_requires_new_cell_review_and_reopens(self):
        stock, _ = analytic.stock_and_sheet()
        source = _frozen(stock)
        graph = FeatureGraph([source], {'toolshift':'1 mm'})
        owner, manager = self.owner, self.owner.action_manager
        manager.install_parametric_graph(graph, reset_history=True)
        old = manager.current_part
        dialog = owner.open_boundary_fill()
        self.addCleanup(self.close_owned, dialog)
        originals = [dialog.tools.topLevelItem(i) for i in range(dialog.tools.topLevelItemCount())]
        body = next(item for item in originals if item.data(0, QtCore.Qt.UserRole)['kind'] == 'body')
        plane = next(item for item in originals if item.data(0, QtCore.Qt.UserRole).get('origin') == 'XY')
        body.setCheckState(0, QtCore.Qt.Checked)
        plane.setCheckState(0, QtCore.Qt.Checked)
        dialog.find_cells()
        self.assertEqual(len(dialog.cells), 2)
        dialog.cell_list.topLevelItem(0).setCheckState(0, QtCore.Qt.Checked)
        self.assertTrue(dialog.ok.isEnabled())
        dialog.tools.setCurrentItem(plane)
        self.assertFalse(dialog.extend_tool.isEnabled())
        self.assertTrue(dialog.tool_offset.apply_input('toolshift + 2 mm'))
        dialog.apply_tool_settings.click()
        self.assertEqual(dialog.cells, ())
        self.assertFalse(dialog.ok.isEnabled())
        self.assertIs(manager.current_part, old)
        dialog.find_cells()
        i, = (i for i, cell in enumerate(dialog.cells) if cell.sides == (1,))
        self.assertAlmostEqual(dialog.cells[i].solid.volume, 20.*16.*3.)
        dialog.cell_list.topLevelItem(i).setCheckState(0, QtCore.Qt.Checked)
        dialog.ok.click()
        step = manager.parametric_graph.features[-1]
        self.assertIn(BOUNDARY_TOOL_OPTIONS, step.parameters['boundary_tools'][1])
        edit = owner.open_boundary_fill(editing=step)
        self.addCleanup(self.close_owned, edit)
        row = edit.tools.topLevelItem(1)
        edit.tools.setCurrentItem(row)
        self.assertEqual(edit.tool_offset.stored_expression(), 'toolshift + 2 mm')
        self.assertTrue(edit.ok.isEnabled(), edit.message.text())
        edit.reject()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
