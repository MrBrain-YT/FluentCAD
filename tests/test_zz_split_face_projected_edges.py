"""Finite directed and closest-point split edges on native solid faces."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import json
import zipfile

import build123d as cad
from PySide6 import QtWidgets
from shiboken6 import isValid

import test_fusion_fillet_flow as flow_fixture
from test_round_face_modifications import _brep, _frozen
from test_sketch_scene_constraints import dispose_viewport_test_widget

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.geometry_references import make_reference
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.split_face import split_face
from UI.model.split_face_projected_edges import EXACT_SPLIT_PROJECTION


def index_of(body, kind):
    return next(i for i, face in enumerate(body.faces()) if face.geom_type == kind)


def start_line(parent, points):
    named = {str(i): list(p) for i, p in enumerate(points)}
    return Feature.create('Splitting line', 'planar_sketch',
                          {'points': named, 'entities': [{'type': 'line', 'points': list(named)}]}, parent.id)


def centered_circle(plane, center=None, radius=2.):
    return Feature.create('Cutting circle', 'planar_sketch', {
        'entities': [{'type': 'circle', 'center': 'center', 'radius': radius}],
        'points': {'center': [0, 0] if center is None else center}}, plane.id)


def target_ref(graph, target, i):
    return {'kind': 'face', 'reference': make_reference(target.id, graph.results[target.id], 'face', i,
                                                        graph.body_names[target.id], body_frame=True)}


def planar_case():
    block = Feature.create('Plate', 'primitive', {'type': 'box', 'dimensions': [16., 14., 6.]})
    tilted = Feature.create('Inclined source', 'datum_plane',
                             {'origin': [0, 0, 8], 'normal': [0, .5, 1], 'x_dir': [1, 0, 0]})
    circle = centered_circle(tilted, radius='radius')
    graph = FeatureGraph([block, tilted, circle], {'radius': 3.})
    idx = max(range(len(graph.latest_solid.faces())), key=lambda i: graph.latest_solid.faces()[i].center().Z)
    return graph, block, circle, idx


def run(graph, block, tools, idx, *, vector=None, reverse=False, exact=True):
    return split_face(graph.results[block.id], [target_ref(graph, block, idx)],
                      [{'kind': 'sketch', 'feature_id': tool.id} for tool in tools],
                      source_id=block.id, names=graph.body_names[block.id], results=graph.results,
                      projection='vector' if vector else 'closest', exact_projected=exact,
                      axis_selection={'kind': 'world', 'axis': vector} if vector else None,
                      reverse_vector=reverse)


class ProjectedSplitFaceTest(unittest.TestCase):
    def test_inclined_sketch_circle_keeps_exact_rational_cut_inside_planar_face(self):
        graph, block, circle, idx = planar_case()
        source = graph.latest_solid
        before = _brep(source)
        result, seams = run(graph, block, [circle], idx)
        self.assertAlmostEqual(result.volume, source.volume)
        self.assertEqual(len(result.faces()), len(source.faces()) + 1)
        self.assertEqual(len(seams), 1)
        self.assertEqual(seams[0].geom_type, cad.GeomType.BSPLINE)
        self.assertTrue(seams[0].is_closed)
        self.assertEqual(_brep(source), before)
        new, reverse_seams = run(graph, block, [circle], idx, vector='Z', reverse=True)
        self.assertEqual(len(new.faces()), len(result.faces()))
        self.assertAlmostEqual(reverse_seams[0].length, seams[0].length)
        with self.assertRaisesRegex(ValueError, 'behind'):
            run(graph, block, [circle], idx, vector='Z')

    def test_old_bidirectional_vector_replays_and_new_forward_has_no_implicit_reverse(self):
        graph, block, circle, idx = planar_case()
        legacy, _ = run(graph, block, [circle], idx, vector='Z', exact=False)
        self.assertEqual(len(legacy.faces()), len(graph.latest_solid.faces()) + 1)
        with self.assertRaisesRegex(ValueError, 'behind'):
            run(graph, block, [circle], idx, vector='Z')
        with self.assertRaisesRegex(ValueError, 'vector direction'):
            run(graph, block, [circle], idx, reverse=True)

    def test_exact_sector_generator_selects_the_only_forward_wall(self):
        stock = _frozen(cad.Solid.make_cylinder(10, 12, cad.Plane((0, 0, -6), x_dir=(0, -1, 0)), angle=180))
        plane = Feature.create('Left', 'datum_plane', {'origin': [-13, 0, 0], 'normal': [1, 0, 0], 'x_dir': [0, 1, 0]})
        datum = start_line(plane, [(0, -6), (0, 6)])
        graph = FeatureGraph([stock, plane, datum])
        idx = index_of(graph.latest_solid, cad.GeomType.CYLINDER)
        result, seams = run(graph, stock, [datum], idx, vector='X')
        self.assertAlmostEqual(result.volume, graph.latest_solid.volume, places=7)
        self.assertEqual(len([f for f in result.faces() if f.geom_type == cad.GeomType.CYLINDER]), 2)
        seam, = seams
        self.assertEqual(seam.geom_type, cad.GeomType.LINE)
        self.assertAlmostEqual(seam.center().X, 10.)
        self.assertAlmostEqual(seam.length, 12.)
        with self.assertRaisesRegex(ValueError, 'No forward'):
            run(graph, stock, [datum], idx, vector='X', reverse=True)

    def test_oblique_cylinder_closest_edge_uses_native_rational_seam(self):
        stock = _frozen(cad.Solid.make_cylinder(10, 12, cad.Plane((0, 0, -6), x_dir=(0, -1, 0)), angle=180))
        plane = Feature.create('Right', 'datum_plane',
                               {'origin': [15, 0, 0], 'normal': [1, 0, 0], 'x_dir': [0, 1, 0]})
        datum = start_line(plane, [(-4, -6), (5, 6)])
        graph = FeatureGraph([stock, plane, datum])
        idx = index_of(graph.latest_solid, cad.GeomType.CYLINDER)
        result, seams = run(graph, stock, [datum], idx)
        self.assertAlmostEqual(result.volume, graph.latest_solid.volume, places=5)
        seam, = seams
        self.assertIn(seam.geom_type, (cad.GeomType.BEZIER, cad.GeomType.BSPLINE))
        self.assertGreater(seam.length, 12.)
        for t in (0., .2, .4, .6, .8, 1.):
            x, y, z = seam.position_at(t)
            self.assertAlmostEqual(x*x + y*y, 100., places=6)
            self.assertAlmostEqual(z, -6 + 12 * (15 * y / x + 4) / 9, places=6)

    def test_closed_four_edge_ray_projection_splits_only_one_hemisphere_region(self):
        ball = Feature.create('Sphere', 'primitive', {'type': 'sphere', 'dimensions': [10.]})
        plane = Feature.create('Left', 'datum_plane', {'origin': [-13, 0, 0], 'normal': [1, 0, 0], 'x_dir': [0, 1, 0]})
        points = {'a': [-3, -3], 'b': [3, -3], 'c': [3, 3], 'd': [-3, 3]}
        frame = Feature.create('Square outline', 'planar_sketch', {'points': points, 'entities': [
            {'type': 'line', 'points': [a, b]} for a, b in zip('abcd', 'bcda', strict=True)]}, plane.id)
        graph = FeatureGraph([ball, plane, frame])
        idx = index_of(graph.latest_solid, cad.GeomType.SPHERE)
        result, seams = run(graph, ball, [frame], idx, vector='X')
        self.assertEqual(len(result.faces()), 2)
        self.assertAlmostEqual(result.volume, graph.latest_solid.volume, places=6)
        self.assertEqual(len(seams), 4)
        self.assertTrue(all(e.geom_type == cad.GeomType.CIRCLE and e.center().X < -8. for e in seams))

    def test_whole_curve_must_stay_inside_trim_and_each_cut_must_create_a_seam(self):
        graph, block, circle, idx = planar_case()
        moved = centered_circle(graph.features[1], center=[8, 0], radius=3)
        graph = graph.inserting(len(graph.features), [moved])
        with self.assertRaisesRegex(ValueError, 'outside holes'):
            run(graph, block, [moved], idx)
        with self.assertRaisesRegex(ValueError, 'duplicated'):
            run(graph, block, [circle, circle], idx)
        line = start_line(graph.features[1], [(-2, -.5), (2, -.5)])
        graph = graph.inserting(len(graph.features), [line])
        with self.assertRaisesRegex(ValueError, 'separate regions'):
            run(graph, block, [line], idx)

    def test_projection_archive_version_254_rebuilds_after_radius_change(self):
        graph, block, circle, idx = planar_case()
        params = {'faces': [target_ref(graph, block, idx)],
                  'tools': [{'kind': 'sketch', 'feature_id': circle.id}],
                  'split_projection': 'vector', 'split_axis': {'kind': 'world', 'axis': 'Z'},
                  EXACT_SPLIT_PROJECTION: True, 'split_reverse_vector': True}
        step = Feature.create('Exact Split', 'split_face', params, block.id)
        built = graph.inserting(len(graph.features), [step])
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'Patch.fcad'
            save_snapshot(path, built.latest_solid, [], [], feature_graph=built)
            with zipfile.ZipFile(path) as z:
                files = {name: z.read(name) for name in z.namelist()}
            manifest = json.loads(files['manifest.json'])
            self.assertEqual(manifest['version'], 254)
            loaded = load_snapshot(path, include_feature_graph=True)[-1]
            loaded.set_parameters({'radius': 4.})
            self.assertEqual(len(loaded.latest_solid.faces()), len(built.latest_solid.faces()))
            self.assertAlmostEqual(loaded.latest_solid.volume, built.latest_solid.volume)
            manifest['version'] = 253
            bad = Path(folder) / 'Old header.fcad'
            with zipfile.ZipFile(bad, 'w') as archive:
                for name, value in files.items():
                    archive.writestr(name, json.dumps(manifest) if name == 'manifest.json' else value)
            with self.assertRaisesRegex(ValueError, 'projected Split Face'):
                load_snapshot(bad, include_feature_graph=True)


class ProjectedSplitFaceViewportTest(unittest.TestCase):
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

    def test_under_cube_exact_direction_toggle_preview_and_single_undo(self):
        owner, manager = self.owner, self.owner.action_manager
        graph, _, circle, face = planar_case()
        manager.install_parametric_graph(graph, reset_history=True)
        manager.selected_face_ids = {face}
        manager.selected_face_id = face
        dialog = owner.open_split_face_command()
        self.addCleanup(self.close_owned, dialog)
        self.assertTrue(dialog.property('anchorUnderCube'))
        dialog.selected_tools[:] = [{'kind': 'sketch', 'feature_id': circle.id}]
        dialog.projection.setCurrentIndex(dialog.projection.findData('vector'))
        dialog.vector.setCurrentIndex(dialog.vector.findData({'kind': 'world', 'axis': 'Z'}))
        dialog.exact_projected.setChecked(True)
        self.assertIsNone(dialog.result_shape)
        dialog.reverse_vector.setChecked(True)
        self.assertIsNotNone(dialog.result_shape, dialog.message.text())
        self.assertIs(manager.parametric_graph, graph)
        dialog.accept()
        result = manager.parametric_graph.features[-1]
        self.assertTrue(result.parameters[EXACT_SPLIT_PROJECTION])
        self.assertTrue(result.parameters['split_reverse_vector'])
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
