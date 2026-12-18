"""Exact cylindrical return and its app workflow, not a graphics-only bend."""
from dataclasses import replace
import math
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import build123d as cad
import pyvista as pv
from PySide6 import QtWidgets

from UI.main.content import LayoutManager
from UI.main.sheet_edge_flange_dialog import EdgeFlangeDialog
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sheet_base_flange import BASE_FLANGE_KIND, flange_parameters
from UI.model.sheet_edge_flange import EDGE_FLANGE_KIND, edge_flange_parameters
from UI.model.snapshot import load_snapshot, save_snapshot
from test_sheet_base_flange import annular_sketch, archive_version


def flat(orientation='center', *, rotated=False, stock_location=None, circles=False, rectangle=False):
    placement = {'origin': [3., 4., 7.]}
    if rotated:
        placement.update(normal=[0., 1., 1.], x_dir=[1., 0., 0.])
    plane = Feature.create('Plane', 'datum_plane', placement)
    points = {'a': [0, 0], 'b': [40, 0], 'c': [40, 20], 'd': [0, 20]}
    entities = [{'type': 'line', 'points': ['a', 'b', 'c', 'd', 'a']}]
    if circles:
        points.update({'e': [10, 8], 'f': [22, 9]})
        entities.extend([{'type': 'circle', 'center': 'e', 'radius': 1.5},
                         {'type': 'circle', 'center': 'f', 'radius': 2.5}])
    if rectangle:
        points.update({'g': [26, 12], 'h': [30, 15], 'i': [28.2, 17.4], 'j': [24.2, 14.4]})
        entities.append({'type': 'line', 'points': ['g', 'h', 'i', 'j', 'g']})
    rect = Feature.create('Sheet stock', 'planar_sketch', {'points': points, 'entities': entities}, plane.id)
    stock = [] if stock_location is None else [Feature.create('Stock', 'primitive', {
        'type': 'box', 'dimensions': [2, 2, 2], 'position': list(stock_location),
    })]
    first = FeatureGraph(stock + [plane, rect], {'gauge': 2., 'inside': 3., 'straight': 12., 'bend': 90.})
    profiles = first.results[rect.id]
    profile = max(zip(profiles.profiles, profiles.profile_keys), key=lambda entry: entry[0].area)[1]
    base = Feature.create('Base Flange', BASE_FLANGE_KIND,
                          flange_parameters(profile, first.latest_solid_id,
                                            {'name': 'Shop sheet', 'thickness': 'gauge'}, orientation), rect.id)
    return first.inserting(len(first.features), [base]), base


class SheetEdgeFlangeKernelTest(unittest.TestCase):
    def test_exact_cylinders_thickness_both_directions_and_parameter_rebuild(self):
        graph, base = flat()
        for side, direction, width in [('x-max', 'positive', 20), ('y-min', 'negative', 40)]:
            feature = Feature.create('Edge Flange', EDGE_FLANGE_KIND,
                                     edge_flange_parameters(side, direction, 'inside', 'straight', 'bend'), base.id)
            bent = graph.inserting(3, [feature])
            self.assertEqual(len(bent.latest_solid.solids()), 1)
            self.assertAlmostEqual(bent.latest_solid.volume, 1600 + 2 * width * (12 + 4 * math.pi / 2))
            self.assertEqual(bent.body_names[feature.id], graph.body_names[base.id])
            radii = [face.radius for face in bent.latest_solid.faces() if face.geom_type == cad.GeomType.CYLINDER]
            self.assertEqual(sorted(round(radius, 8) for radius in radii), [3., 5.])
            box = bent.latest_solid.bounding_box()
            self.assertTrue(box.max.Z > 18 if direction == 'positive' else box.min.Z < -3)
            bent.set_parameters({**graph.parameters, 'gauge': 1., 'bend': 45., 'inside': 4.})
            self.assertAlmostEqual(bent.latest_solid.volume, 800 + width * (12 + 4.5 * math.pi / 4))
            self.assertEqual(bent.body_names[feature.id], graph.body_names[base.id])

    def test_rotated_sketch_plane_bends_about_its_actual_edge(self):
        graph, base = flat('reverse', rotated=True)
        args = edge_flange_parameters('y-max', 'positive', 3., 8., 90.)
        feature = Feature.create('Edge Flange', EDGE_FLANGE_KIND, args, base.id)
        result = graph.inserting(3, [feature]).latest_solid
        plane = graph.results[base.input_id].plane
        relative = plane.to_local_coords(result).bounding_box()
        self.assertAlmostEqual(relative.max.Y, 25., places=6)
        self.assertAlmostEqual(relative.max.Z, 11., places=6)
        self.assertAlmostEqual(relative.min.Z, -2., places=6)
        self.assertAlmostEqual(result.volume, 1600 + 80 * (8 + 4 * math.pi / 2))

    def test_save_reopen_and_undo_only_gate_v34(self):
        source, base = flat()
        feature = Feature.create('Edge Flange', EDGE_FLANGE_KIND,
                                 edge_flange_parameters('y-max', 'positive', 4., 5., 100.), base.id)
        graph = source.inserting(3, [feature])
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'bend.fcad'
            save_snapshot(path, source.latest_solid, [], [], feature_graph=source)
            self.assertEqual(archive_version(path), 32)
            save_snapshot(path, source.latest_solid, [], [], feature_graph=source,
                          graph_history={'undo': [], 'redo': [graph.to_data()]})
            self.assertEqual(archive_version(path), 34)
            save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph)
            self.assertEqual(archive_version(path), 34)
            _, _, _, reopened = load_snapshot(path, include_feature_graph=True)
            self.assertAlmostEqual(reopened.latest_solid.volume, graph.latest_solid.volume)
            self.assertEqual(reopened.features[-1], feature)

    def test_other_body_is_unchanged_and_contact_is_rejected(self):
        for location in ((-50, 0, 0), (47, 10, 15)):
            graph, base = flat(stock_location=location)
            params = edge_flange_parameters('x-max', 'positive', 3., 12., 90.)
            feature = Feature.create('Edge Flange', EDGE_FLANGE_KIND, params, base.id)
            if location[0] < 0:
                bent = graph.inserting(len(graph.features), [feature])
                self.assertEqual(len(bent.latest_solid.solids()), 2)
                self.assertTrue(bent.latest_solid.solids()[0].is_same(graph.latest_solid.solids()[0]))
                self.assertEqual(bent.body_names[feature.id], graph.body_names[base.id])
            else:
                with self.assertRaisesRegex(ValueError, 'touches another body'):
                    graph.inserting(len(graph.features), [feature])

    def test_bad_geometry_and_angles_rejected_without_editing_source(self):
        source, base = flat()
        params = edge_flange_parameters('x-max', 'positive', 1., 8., 90.)
        feature = Feature.create('Edge Flange', EDGE_FLANGE_KIND, params, base.id)
        for changes in ({'angle': 180}, {'length': 0}, {'radius': -2}):
            with self.assertRaises(ValueError):
                source.inserting(3, [replace(feature, parameters={**params, **changes})])
        circular, sketch, index = annular_sketch()
        profile = circular.results[sketch.id].profile_keys[index]
        flange = Feature.create('Ring', BASE_FLANGE_KIND,
                                flange_parameters(profile, None, {'name': 'sheet', 'thickness': 1.}, 'normal'), sketch.id)
        circular = circular.inserting(2, [flange])
        with self.assertRaisesRegex(ValueError, 'rectangular'):
            circular.inserting(3, [replace(feature, input_id=flange.id)])
        self.assertAlmostEqual(source.latest_solid.volume, 1600.)


class SheetEdgeFlangeRibbonTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_ribbon_preview_cancel_commit_and_timeline_edit(self):
        plotter = pv.Plotter(off_screen=True, window_size=(460, 360))
        self.addCleanup(plotter.close)
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.plotter = plotter
        owner.report_status = Mock()
        owner.action_manager = manager = ActionManager(plotter)
        manager.document_units = 'cm'
        graph, base = flat()
        manager.install_parametric_graph(graph)
        plotter.show(auto_close=False)
        owner.command_actions = {}
        ribbon = owner.create_sheet_metal_tab()
        self.addCleanup(ribbon.close)
        from UI.main.ribbon_group import RibbonGroup
        group = next(group for group in ribbon.findChildren(RibbonGroup) if 'sheet_edge_flange' in group.buttons)
        first = manager.parametric_graph

        # Actual CAD viewport edge identity: this is the full Y- side,
        # not the dialog's default X+ side. Both thickness edges refer to it.
        edges = tuple(manager.current_part.edges())
        picked = next(i for i, edge in enumerate(edges)
                      if abs(edge.length - 40.) < 1e-7 and abs(edge.center().Y - 4.) < 1e-7)
        manager.selected_edge_indices.add(picked)

        def dialog_result(dialog, accepted):
            self.assertEqual(dialog.side.currentData(), 'y-min')
            dialog.fields['radius'].setText('.3')
            dialog.fields['length'].setText('1.2')
            dialog.fields['angle'].setText('75')
            self.assertTrue(dialog.update_preview())
            self.assertIn('sheet-edge-flange-preview', plotter.actors)
            if accepted:
                dialog.accept()
            return QtWidgets.QDialog.Accepted if accepted else QtWidgets.QDialog.Rejected

        with patch.object(EdgeFlangeDialog, 'exec', lambda dialog: dialog_result(dialog, False)):
            group.buttons['sheet_edge_flange'].click()
        self.assertIs(manager.parametric_graph, first)
        self.assertNotIn('sheet-edge-flange-preview', plotter.actors)
        with patch.object(EdgeFlangeDialog, 'exec', lambda dialog: dialog_result(dialog, True)):
            group.buttons['sheet_edge_flange'].click()
        feature = manager.parametric_graph.features[-1]
        self.assertEqual(feature.kind, EDGE_FLANGE_KIND)
        self.assertEqual(feature.parameters['side'], 'y-min')
        self.assertAlmostEqual(float(feature.parameters['radius']), 3.)
        self.assertAlmostEqual(float(feature.parameters['length']), 12.)
        self.assertAlmostEqual(float(feature.parameters['angle']), 75.)
        self.assertNotIn('sheet-edge-flange-preview', plotter.actors)

        def edit(dialog):
            dialog.fields['angle'].setText('90')
            dialog.accept()
            return QtWidgets.QDialog.Accepted

        with patch.object(EdgeFlangeDialog, 'exec', edit):
            self.assertTrue(owner.edit_feature_settings(feature))
        self.assertEqual(manager.parametric_graph.features[-1].id, feature.id)
        self.assertEqual(float(manager.parametric_graph.features[-1].parameters['angle']), 90.)
        self.assertEqual(manager.parametric_graph.body_names[feature.id], (f'body:{base.id}',))
