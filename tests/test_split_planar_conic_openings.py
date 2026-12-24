"""Directed analytic planar splits retain the exact rims of crossed apertures."""
from collections import Counter
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Curve
from PySide6 import QtWidgets

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.split_face import prepare_face_patches
from UI.model.split_face_groups import group_options
from UI.model.split_face_planar_boundary import verify_native_planar_split_boundary
from UI.model.split_face_projected_edges import PLANAR_NATIVE_CONIC_SPLIT
from test_round_face_modifications import _brep, _frozen
from test_split_face_planar_native_conics import apply_cut, parameters, top_indices

_OPENINGS = ((-6., 6.8, 1.25), (6., -6.8, 1.5))


def _plate():
    plate = cad.Solid.make_box(24., 20., 6., cad.Plane((-12., -10., -6.)))
    for x, y, radius in _OPENINGS:
        hole = cad.Solid.make_cylinder(radius, 6., cad.Plane((x, y, -6.)))
        plate = plate.cut(hole)
    return plate


def _fixture():
    stock = _frozen(_plate())
    tilt = math.radians(60.)
    plane = Feature.create('Wide tilted cutter plane', 'datum_plane', {
        'origin': [0., 0., 20.], 'normal': [0., -math.sin(tilt), math.cos(tilt)], 'x_dir': [1., 0., 0.],
    })
    tool = Feature.create('Circle crossing the plate and both rim domains', 'planar_sketch', {
        'points': {'c': [0., 0.]}, 'entities': [{'type': 'circle', 'center': 'c', 'radius': 'cutter'}],
    }, plane.id)
    return FeatureGraph([stock, plane, tool], {'cutter': 15.}), stock, tool


def _round_boundary_lengths(edges):
    groups = {}
    for item in edges:
        if item.geom_type != cad.GeomType.CIRCLE or abs(item.position_at(.4).Z) > 2.e-7:
            continue
        circle = BRepAdaptor_Curve(item.wrapped).Circle()
        x, y, _ = circle.Location().Coord()
        key = round(x, 6), round(y, 6), round(circle.Radius(), 6)
        groups[key] = groups.get(key, 0.)+item.length
    return groups


class PlanarOpeningReviewTest(unittest.TestCase):
    def assert_original_rims(self, lengths):
        self.assertEqual(set(lengths), set(_OPENINGS))
        for key in _OPENINGS:
            self.assertAlmostEqual(lengths[key], 2.*math.pi*key[-1], places=6)

    def test_projected_ellipse_skips_both_openings_and_sews_exact_rims(self):
        graph, stock, tool = _fixture()
        source = graph.latest_solid
        before = _brep(source)
        row = parameters(graph, stock, tool, clip=True)
        output, cuts = apply_cut(graph, stock, row)
        self.assertTrue(output.is_valid)
        self.assertEqual(len(output.solids()), 1)
        self.assertGreaterEqual(len(cuts), 4)
        self.assertTrue(all(cut.geom_type == cad.GeomType.ELLIPSE and not cut.is_closed for cut in cuts))
        self.assertAlmostEqual(output.volume, source.volume, places=7)
        top = [face for face in output.faces() if face.normal_at().Z > 1.-1.e-9]
        self.assertEqual(len(top), 3)
        self.assertAlmostEqual(sum(face.area for face in top),
                               480.-math.pi*sum(r**2 for _, _, r in _OPENINGS), places=6)
        vertices = []
        for point in (cut.position_at(t) for cut in cuts for t in (0., 1.)):
            same = next((entry for entry in vertices if (entry[0]-point).length <= 2.e-6), None)
            if same is None:
                vertices.append([point, 1])
            else:
                same[1] += 1
        self.assertTrue(all(degree in (1, 2) for _, degree in vertices))
        endpoints = [point for point, degree in vertices if degree == 1]
        self.assertEqual(len(endpoints), 8)
        self.assertEqual(sum(abs(abs(p.X)-12.) < 2.e-6 for p in endpoints), 4)
        for x, y, r in _OPENINGS:
            self.assertEqual(sum(abs(math.hypot(p.X-x, p.Y-y)-r) < 2.e-6 for p in endpoints), 2)
            for cut in cuts:
                self.assertTrue(all(math.hypot(p.X-x, p.Y-y) >= r-2.e-6
                                    for p in [cut.position_at(i/16.) for i in range(17)]))
        self.assert_original_rims(_round_boundary_lengths(output.edges()))
        self.assertEqual(_brep(source), before)

    def test_certificate_rejects_missing_or_relocated_equal_length_boundary(self):
        graph, stock, tool = _fixture()
        shape = graph.latest_solid
        row = parameters(graph, stock, tool, clip=True)
        patches, _ = prepare_face_patches(shape, row['faces'], row['tools'], source_id=stock.id,
                                         names=graph.body_names[stock.id], results=graph.results, **group_options(row))
        original, = patches[0]
        regions = patches[0][original]
        evidence = Counter(e for region in regions for e in region.edges())
        verify_native_planar_split_boundary(original, evidence)
        outside = [edge for edge, count in evidence.items() if count == 1]
        self.assert_original_rims(_round_boundary_lengths(outside))
        missing = next(edge for edge in outside if edge.geom_type == cad.GeomType.CIRCLE)
        altered = evidence.copy()
        del altered[missing]
        with self.assertRaisesRegex(ValueError, 'opening rims'):
            verify_native_planar_split_boundary(original, altered)
        false_rim = missing.translate((.4, .25, 0.))
        self.assertAlmostEqual(false_rim.length, missing.length)
        altered[false_rim] = 1
        with self.assertRaisesRegex(ValueError, 'opening rims'):
            verify_native_planar_split_boundary(original, altered)
        shared = next(edge for edge, count in evidence.items() if count == 2)
        evidence[shared] = 3
        with self.assertRaisesRegex(ValueError, 'opening rims'):
            verify_native_planar_split_boundary(original, evidence)

    def test_parameter_replay_and_snapshot_reopen_preserve_both_hole_supports(self):
        graph, stock, tool = _fixture()
        row = parameters(graph, stock, tool, clip=True)
        step = Feature.create('Can cross actual opening rims', 'split_face', row, stock.id)
        built = graph.inserting(len(graph.features), [step])
        self.assertEqual(built.body_names[step.id], graph.body_names[stock.id])
        built.set_parameters({'cutter': 14.5})
        self.assertAlmostEqual(built.latest_solid.volume, graph.latest_solid.volume, places=7)
        self.assert_original_rims(_round_boundary_lengths(built.latest_solid.edges()))
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Exact conic cut through two original openings.fcad')
            save_snapshot(snapshot, built.latest_solid, [], [], feature_graph=built)
            reopened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            self.assertEqual(reopened.to_data(), built.to_data())
            self.assert_original_rims(_round_boundary_lengths(reopened.latest_solid.edges()))


class PlanarOpeningDockTest(unittest.TestCase):
    def test_russian_native_dock_reviews_three_regions_then_preserves_both_rims(self):
        from UI.main.shell_language import ShellLanguage
        import test_fusion_fillet_flow as flow_fixture
        from test_sketch_scene_constraints import dispose_viewport_test_widget

        fixture = flow_fixture.FusionModifyFlowTest()
        fixture.setUpClass()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        owner, manager = fixture.owner, fixture.owner.action_manager
        owner.shell_language = ShellLanguage(owner)
        owner.shell_language.locale = 'Russian'
        graph, _, tool = _fixture()
        manager.install_parametric_graph(graph, reset_history=True)
        initial = manager.current_part
        owner.command_actions['split_face'].trigger()
        dialog = owner.active_operation_dialog
        self.addCleanup(dispose_viewport_test_widget, dialog)
        dialog.face_indices = set(top_indices(initial))
        dialog.selected_tools = [{'kind': 'sketch', 'feature_id': tool.id}]
        dialog.tool_kind.setCurrentIndex(dialog.tool_kind.findData('sketch'))
        dialog.projection.setCurrentIndex(dialog.projection.findData('vector'))
        dialog.vector.setCurrentIndex(dialog.vector.findData({'kind': 'world', 'axis': 'Z'}))
        dialog.exact_projected.setChecked(True)
        dialog.reverse_vector.setChecked(True)
        dialog.planar_conics.setChecked(True)
        dialog.clip_planar.setChecked(True)
        dialog.pick_mode = None
        dialog.update_preview()
        self.assertTrue(dialog.property('anchorUnderCube'))
        self.assertTrue(dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled(), dialog.message.text())
        self.assertIn('Исходные края отверстий сохранены', dialog.message.text())
        self.assertTrue(dialog.feature_parameters(dialog.names)[PLANAR_NATIVE_CONIC_SPLIT])
        parent = dialog.patch_summary.topLevelItem(0)
        self.assertEqual(parent.childCount(), 3)
        for i in range(3):
            dialog.patch_summary.setCurrentItem(parent.child(i))
            self.assertIsNotNone(dialog.patch_actor)
        self.assertIs(manager.current_part, initial)
        dialog.accept()
        actual = _round_boundary_lengths(manager.parametric_graph.latest_solid.edges())
        self.assertEqual(set(actual), set(_OPENINGS))
        for rim in _OPENINGS:
            self.assertAlmostEqual(actual[rim], 2.*math.pi*rim[-1], places=6)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
