"""Exact radial locus, spherical trims and linked native sketch previews."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import build123d as cad
from PySide6 import QtWidgets

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.project_to_surface import make_surface_projection, named_surface_projection_curves
from UI.model.sketch_central_conic_sphere import (
    CENTRAL_CONIC_SPHERE_ARCHIVE, CENTRAL_CONIC_SPHERE_CLOSEST, closest_central_conic_on_sphere,
)
from UI.model.sketch_group_relink_plan import GroupSurfaceRepairPlan
from UI.model.sketch_lost_projections import lost_projections
from UI.model.snapshot import load_snapshot, save_snapshot
from test_zz_sketch_trimmed_round_closest import is_nearest
import test_independent_sketch_projection as panel_fixture
import test_sketch_scene_constraints as viewport_fixture
import test_zz_sketch_intersection_groups as group_fixture


def sphere(radius=5., angle=360., lower=-90., upper=90.):
    return next(face for face in cad.Solid.make_sphere(radius, angle1=lower, angle2=upper, angle3=angle).faces()
                if face.geom_type == cad.GeomType.SPHERE)


def ellipse(center=(1., .3, 0.), begin=0., end=360.):
    return cad.Edge.make_ellipse(8., 3., plane=cad.Plane(center), start_angle=begin, end_angle=end)


class CentralConicSphereTest(unittest.TestCase):
    def test_closed_ellipse_and_its_rigid_image_project_to_native_great_circles(self):
        support = sphere()
        e = ellipse()
        candidate = closest_central_conic_on_sphere(e, support)
        self.assertTrue(candidate.is_closed)
        self.assertAlmostEqual(candidate.length, 10. * math.pi)
        self.assertAlmostEqual(candidate.radius, 5.)
        is_nearest(self, support, e, candidate)
        motion = cad.Pos(9., -7., 4.) * cad.Rot(23., 15., -41.)
        source, target = e.moved(motion), support.moved(motion)
        rebuilt = closest_central_conic_on_sphere(source, target)
        is_nearest(self, target, source, rebuilt)
        expected = candidate.moved(motion)
        for t in (0., .3, .7, 1.):
            self.assertLess((expected.position_at(t) - rebuilt.position_at(t)).length, 2.e-7)

    def test_trim_proof_keeps_directed_arc_and_rejects_lost_azimuth_or_latitude(self):
        face = sphere(angle=100., lower=-25., upper=40.)
        arc = ellipse(center=(0., 0., 0.), begin=15., end=65.)
        result = closest_central_conic_on_sphere(arc, face)
        reverse = closest_central_conic_on_sphere(arc.reversed(), face)
        self.assertFalse(result.is_closed)
        self.assertLess((reverse.position_at(0.) - result.position_at(1.)).length, 1.e-7)
        self.assertLess((reverse.position_at(1.) - result.position_at(0.)).length, 1.e-7)
        is_nearest(self, face, arc, result)
        for source in (ellipse(), ellipse(begin=-25., end=65.), ellipse(center=(0., 0., 0.), begin=45., end=88.).rotate(cad.Axis.X, 82.)):
            with self.subTest(source=source), self.assertRaisesRegex(ValueError, 'crosses the selected spherical trim'):
                closest_central_conic_on_sphere(source, face)

    def test_noncentral_or_retraced_sources_fail_without_a_fitted_arc(self):
        face = sphere()
        for edge, diagnosis in (
                (ellipse(center=(1., 0., .02)), 'must contain the sphere center'),
                (ellipse(center=(8., 0., 0.)), 'reaches the sphere center'),
                (ellipse(center=(9., 0., 0.)), 'reverses its radial direction'),
                (cad.Edge.make_line((1., 0., 0.), (2., 1., 0.)), 'conic arc'),
        ):
            with self.subTest(diagnostic=diagnosis), self.assertRaisesRegex(ValueError, diagnosis):
                closest_central_conic_on_sphere(edge, face)


def fixture(*, circle=False, center_x=1.):
    body = Feature.create('Sphere', 'primitive', {'type': 'sphere', 'dimensions': ['rad']})
    plane = Feature.create('Native conic plane', 'datum_plane', {'origin': [0., 0., 'shift']})
    entity = ({'type': 'circle', 'center': 'c', 'radius': 8.} if circle else
              {'type': 'ellipse', 'center': 'c', 'radius_x': 8., 'radius_y': 3., 'rotation': 0.,
               'is_closed': False, 'start_angle': 30., 'end_angle': 295.})
    source = Feature.create('Named conic', 'planar_sketch', {'points': {'c': [center_x, 0.]}, 'entities': [entity]}, plane.id)
    receiver_plane = Feature.create('Receiving workplane', 'datum_plane', {'origin': [0., 0., 3.]})
    receiver = Feature.create('Projected curve', 'planar_sketch', {'entities': []}, receiver_plane.id)
    graph = FeatureGraph([body, plane, source, receiver_plane, receiver], {'rad': 5., 'shift': 0.})
    return graph, body, source, receiver


def selection(graph, body, source):
    shape = graph.results[body.id]
    index = next(i for i, face in enumerate(shape.faces()) if face.geom_type == cad.GeomType.SPHERE)
    (key, _), = named_surface_projection_curves(graph.results[source.id])
    return source.id, graph.results[source.id], key, body.id, shape, index, graph.body_names[body.id]


class LinkedCentralConicSphereTest(unittest.TestCase):
    def test_link_replays_radius_then_retains_last_valid_arc_on_lost_center(self):
        graph, body, source, dest = fixture()
        args = selection(graph, body, source)
        link, geometry = make_surface_projection(*args, closest=True)
        self.assertEqual(link['direction_mode'], CENTRAL_CONIC_SPHERE_CLOSEST)
        self.assertTrue(geometry.spatial)
        self.assertTrue(GroupSurfaceRepairPlan(link).allowed(graph, source, target=False))
        self.assertEqual(GroupSurfaceRepairPlan(link).settings, ('closest', None))
        graph.edit(dest.id, parameters={'entities': [], 'links': [link]})
        graph.set_parameters({'rad': 6., 'shift': 0.})
        current, = graph.results[dest.id].linked_edges
        self.assertEqual(current[0], geometry.edges[0][0])
        self.assertAlmostEqual(current[1].radius, 6.)
        graph.set_parameters({'rad': 6., 'shift': .5})
        self.assertEqual(lost_projections(graph, dest.id)[0].identifier, link['id'])
        group_fixture.assert_same_named_geometry((current,), graph.results[dest.id].linked_edges)
        with TemporaryDirectory() as folder:
            filename = Path(folder, 'Conic Along Sphere.fcad')
            save_snapshot(filename, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(filename, include_feature_graph=True)[-1]
            self.assertEqual(opened.to_data(), graph.to_data())
            with ZipFile(filename) as archive:
                files = {name: archive.read(name) for name in archive.namelist()}
            manifest = json.loads(files['manifest.json'])
            self.assertEqual(manifest['version'], CENTRAL_CONIC_SPHERE_ARCHIVE)
            files['manifest.json'] = json.dumps({**manifest, 'version': CENTRAL_CONIC_SPHERE_ARCHIVE - 1})
            with ZipFile(filename, 'w') as archive:
                for name, data in files.items():
                    archive.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'projection archive data'):
                load_snapshot(filename, include_feature_graph=True)

    def test_falls_back_only_for_a_new_central_circle_and_preserves_mode_on_explicit_relink(self):
        for offset, mode in ((0., 'closest_circle_sphere'), (1., CENTRAL_CONIC_SPHERE_CLOSEST)):
            graph, body, source, _ = fixture(circle=True, center_x=offset)
            args = selection(graph, body, source)
            link, geometry = make_surface_projection(*args, closest=True)
            self.assertEqual(link['direction_mode'], mode)
            self.assertTrue(geometry.edges[0][1].is_closed)
            updated, _ = make_surface_projection(
                *args, closest=True, link_id=link['id'], preserve_central_sphere_conic=True)
            self.assertEqual(updated['id'], link['id'])
            self.assertEqual(updated['direction_mode'], CENTRAL_CONIC_SPHERE_CLOSEST)

    def test_native_preview_applies_the_analytic_arc_without_premature_graph_edit(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, body, source, dest = fixture()
        editor, _hover = viewport_fixture.SketchSceneConstraintsTest.viewport(self, dest, graph)
        owner = panel_fixture.IndependentSketchProjectionTest.owner(self, editor)
        owner.choose_sketch_link_source = lambda kind, _title, *, allowed: (source.id if kind == "sketch_curve" else body.id)
        before = graph.to_data()
        self.assertTrue(owner.start_sketch_surface_projection())
        panel = owner.sketch_modifier_panel
        mode = panel.findChild(QtWidgets.QComboBox)
        mode.setCurrentIndex(mode.findData('closest'))
        args = selection(graph, body, source)
        session = editor.sketch_modifier
        session._picked_source = lambda: args[2]
        session._picked_target = lambda: args[5]
        editor._on_click()
        editor._on_click()
        self.assertTrue(panel.apply_button.isEnabled())
        self.assertEqual(session.preview_link['direction_mode'], CENTRAL_CONIC_SPHERE_CLOSEST)
        self.assertEqual(editor.history_edit_graph.to_data(), before)
        panel.apply_button.click()
        panel.done_button.click()
        _, edge = editor.history_edit_graph.results[dest.id].linked_edges[0]
        self.assertEqual(edge.geom_type, cad.GeomType.CIRCLE)
        self.assertTrue(editor.undo_solid())
        self.assertEqual(editor.history_edit_graph.to_data(), before)
