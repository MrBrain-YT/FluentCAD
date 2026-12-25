"""Finite angular conical sectors preserve only certified azimuth intervals."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
from PySide6 import QtCore, QtTest, QtWidgets

import test_independent_sketch_projection as owner_fixture
import test_sketch_scene_constraints as viewport_fixture
import test_tilted_ellipse_cone_closest as cone_fixture
import test_tilted_ellipse_cone_mixed as mixed_fixture
from test_round_face_modifications import _frozen
from test_sketch_exact_orthographic import at_fraction
from test_tilted_ellipse_cylinder_closest import COS, MAJOR, NORMAL
from UI.main.shell_language import ShellLanguage
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.project_to_surface import (
    make_surface_projection, named_surface_projection_curves,
)
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_tilted_ellipse_cone import (
    TILTED_ELLIPSE_CONE_CLOSEST, TILTED_ELLIPSE_CONE_SECTOR_ARCHIVE, TILTED_ELLIPSE_CONE_SECTOR_CLOSEST,
    TILTED_ELLIPSE_CONE_SECTOR_END_RIM, TILTED_ELLIPSE_CONE_SECTOR_MIXED, TILTED_ELLIPSE_CONE_SECTOR_START_RIM,
    closest_tilted_ellipse_on_cone, closest_tilted_ellipse_on_cone_mixed, tilted_ellipse_cone_mode,
)
from UI.model.snapshot import load_snapshot, save_snapshot


def design(*, altitude=8., sector=100., height=18., begin=15., end=80.):
    stock = _frozen(cad.Solid.make_cone(6., 9., height, angle=sector))
    datum = Feature.create('Independent source plane', 'datum_plane', {
        'origin': [0., 0., 'altitude'], 'x_dir': list(MAJOR), 'normal': list(NORMAL),
    })
    sketch = Feature.create('Named tilted ellipse arc', 'planar_sketch', {'points': {'c': [0., 0.]}, 'entities': [{
        'type': 'ellipse', 'center': 'c', 'radius_x': 5./COS, 'radius_y': 5.,
        'rotation': 0., 'is_closed': False, 'start_angle': 'arc_begin', 'end_angle': 'arc_end',
    }]}, datum.id)
    receiver = Feature.create('Angular conical band projection', 'planar_sketch', {'entities': []}, datum.id)
    graph = FeatureGraph([stock, datum, sketch, receiver], {'altitude': altitude, 'arc_begin': begin, 'arc_end': end})
    index = next(i for i, face in enumerate(graph.results[stock.id].faces()) if face.geom_type == cad.GeomType.CONE)
    key, _ = named_surface_projection_curves(graph.results[sketch.id])[0]
    return graph, stock, sketch, receiver, key, index


class TiltedEllipseConeSectorTest(TestCase):
    assert_nearest_path = cone_fixture.TiltedEllipseConeTest.assert_nearest_path
    assert_directed_nearest = mixed_fixture.TiltedEllipseConeMixedTest.assert_directed_nearest

    def test_interior_oracle_rigid_reverse_and_both_axial_rim_routes(self):
        pose = cad.Pos(12., -4., 19.) * cad.Rot(-15., 21., 32.)
        face = cone_fixture.conical_face(9., 6., angle=100.).moved(pose)
        for z, mode, native in (
                (8., TILTED_ELLIPSE_CONE_SECTOR_CLOSEST, cad.GeomType.BSPLINE),
                (-8., TILTED_ELLIPSE_CONE_SECTOR_START_RIM, cad.GeomType.CIRCLE),
                (26., TILTED_ELLIPSE_CONE_SECTOR_END_RIM, cad.GeomType.CIRCLE)):
            with self.subTest(z=z):
                raw = cone_fixture.source_arc(15., 80., z=z).reversed().moved(pose)
                self.assertEqual(tilted_ellipse_cone_mode(raw, face), mode)
                edge = closest_tilted_ellipse_on_cone(raw, face, mode=mode)
                self.assertEqual(edge.geom_type, native)
                if native == cad.GeomType.BSPLINE:
                    self.assert_nearest_path(raw, edge, face, 1)
                else:
                    self.assertTrue(edge.is_forward is raw.is_forward)
                    self.assertAlmostEqual(edge.radius, 9. if z < 0. else 6., places=7)
                    for t in (0., .16, .43, .73, 1.):
                        p, q = (at_fraction(path, t) for path in (raw, edge))
                        self.assertAlmostEqual((p-q).length, face.distance_to(cad.Vertex(*p)), places=7)
                        self.assertLess(face.distance_to(cad.Vertex(*q)), 2.e-7)

    def test_angular_interval_must_be_contiguous_even_when_both_endpoints_land_on_face(self):
        face, complete = cone_fixture.conical_face(angle=100.), cone_fixture.conical_face()
        raw = cone_fixture.source_arc(75., 15.)
        full_image = closest_tilted_ellipse_on_cone(raw, complete)
        self.assertTrue(all(face.distance_to(cad.Vertex(*at_fraction(full_image, t))) < 1.e-7 for t in (0., 1.)))
        self.assertGreater(face.distance_to(cad.Vertex(*at_fraction(full_image, .5))), 3.)
        self.assertIsNone(tilted_ellipse_cone_mode(raw, face))
        with self.assertRaisesRegex(ValueError, 'inside the angular conical sector'):
            closest_tilted_ellipse_on_cone(raw, face, mode=TILTED_ELLIPSE_CONE_SECTOR_CLOSEST)
        with self.assertRaisesRegex(ValueError, 'requires an angular conical sector'):
            closest_tilted_ellipse_on_cone(raw, complete, mode=TILTED_ELLIPSE_CONE_SECTOR_CLOSEST)
        with self.assertRaisesRegex(ValueError, 'requires a complete conical band'):
            closest_tilted_ellipse_on_cone(cone_fixture.source_arc(15., 80.), face, mode=TILTED_ELLIPSE_CONE_CLOSEST)

    def test_mixed_sector_joins_quartic_to_lower_rim_with_both_azimuths_inside(self):
        raw = cone_fixture.source_arc(15., 80., z=-2.)
        face = cone_fixture.conical_face(angle=100.)
        self.assertEqual(tilted_ellipse_cone_mode(raw, face), TILTED_ELLIPSE_CONE_SECTOR_MIXED)
        path = closest_tilted_ellipse_on_cone_mixed(raw, face, closed=False, sector=True)
        self.assertEqual(path.roles, ('inside-middle', 'inside-bottom'))
        self.assert_directed_nearest(raw, face, path)
        with self.assertRaisesRegex(ValueError, 'inside the angular conical sector'):
            closest_tilted_ellipse_on_cone_mixed(cone_fixture.source_arc(15., 112., z=-2.), face, closed=False, sector=True)

    def test_persisted_sector_keeps_identity_after_invalid_lifted_span_and_recovery(self):
        for altitude, expected in ((8., TILTED_ELLIPSE_CONE_SECTOR_CLOSEST),
                                   (-8., TILTED_ELLIPSE_CONE_SECTOR_START_RIM),
                                   (26., TILTED_ELLIPSE_CONE_SECTOR_END_RIM), (-2., TILTED_ELLIPSE_CONE_SECTOR_MIXED)):
            with self.subTest(expected=expected):
                graph, stock, sketch, receiver, key, index = design(altitude=altitude)
                link, geometry = make_surface_projection(sketch.id, graph.results[sketch.id], key, stock.id,
                                                         graph.results[stock.id], index, graph.body_names[stock.id], closest=True)
                self.assertEqual(link['direction_mode'], expected)
                graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
                with TemporaryDirectory() as work:
                    snapshot = Path(work, 'Exact conical sector.fcad')
                    save_snapshot(snapshot, graph.latest_solid, [], [], feature_graph=graph)
                    opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
                    with ZipFile(snapshot) as archive:
                        self.assertEqual(json.loads(archive.read('manifest.json'))['version'], TILTED_ELLIPSE_CONE_SECTOR_ARCHIVE)
                params = dict(opened.parameters)
                opened.set_parameters({**params, 'arc_begin': 75., 'arc_end': 375.})
                self.assertEqual(lost_projections(opened, receiver.id)[0].identifier, link['id'])
                names = [name for name, _ in geometry.edges]
                self.assertEqual([name for name, _ in opened.results[receiver.id].linked_edges], names)
                with self.assertRaisesRegex(ValueError, 'inside the angular conical sector'):
                    make_surface_projection(sketch.id, opened.results[sketch.id], key, stock.id,
                                            opened.results[stock.id], index, opened.body_names[stock.id], closest=True,
                                            preserve_tilted_cone=expected)
                opened.set_parameters(params)
                self.assertFalse(lost_projections(opened, receiver.id))
                self.assertEqual([name for name, _ in opened.results[receiver.id].linked_edges], names)

    def test_native_russian_sector_projection_reviews_spline_and_undoes_one_step(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, stock, sketch, receiver, key, index = design()
        manager, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self, receiver, graph)
        owner = owner_fixture.IndependentSketchProjectionTest.owner(self, manager)
        owner.shell_language = ShellLanguage(owner)
        owner.shell_language.locale = 'Russian'
        owner.choose_sketch_link_source = lambda kind, title, allowed: sketch.id if kind == 'sketch_curve' else stock.id
        self.addCleanup(viewport_fixture.dispose_viewport_test_widget, owner.window)
        baseline = manager.history_edit_graph.to_data()
        self.assertTrue(owner.start_sketch_surface_projection())
        panel, session = owner.sketch_modifier_panel, manager.sketch_modifier
        self.addCleanup(manager.stop_sketch_modifier)
        controller = panel.findChild(QtWidgets.QComboBox)
        controller.setCurrentIndex(controller.findData('closest'))
        session._picked_source = lambda: key
        session._picked_target = lambda: index
        manager._on_click()
        manager._on_click()
        pending, = session.preview_links
        self.assertEqual(pending['direction_mode'], TILTED_ELLIPSE_CONE_SECTOR_CLOSEST)
        geometry, = session.preview_geometry
        self.assertEqual(geometry.edges[0][1].geom_type, cad.GeomType.BSPLINE)
        self.assertEqual(manager.history_edit_graph.to_data(), baseline)
        for button in (panel.apply_button, panel.done_button):
            QtTest.QTest.mouseClick(button, QtCore.Qt.LeftButton)
        self.assertEqual(len(manager.history_edit_graph.results[receiver.id].linked_edges), 1)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), baseline)
        self.assertFalse(manager.undo_solid())
