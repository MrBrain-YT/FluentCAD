"""One reviewed exact path for a tilted ellipse crossing finite cone rims."""
import json
from math import cos, radians, sqrt
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface
from PySide6 import QtCore, QtTest, QtWidgets

import test_independent_sketch_projection as owner_fixture
import test_sketch_scene_constraints as viewport_fixture
import test_tilted_ellipse_cone_closest as cone_fixture
from test_sketch_exact_orthographic import at_fraction
from UI.main.shell_language import ShellLanguage
from UI.model.project_to_surface import make_surface_projection, validate_surface_projection
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_tilted_ellipse_cone import (
    TILTED_ELLIPSE_CONE_MIXED, TILTED_CLOSED_ELLIPSE_CONE_MIXED, TILTED_ELLIPSE_CONE_MIXED_ARCHIVE,
    TILTED_ELLIPSE_CONE_CLOSEST, closest_tilted_ellipse_on_cone, closest_tilted_ellipse_on_cone_mixed,
)
from UI.model.snapshot import load_snapshot, save_snapshot


class TiltedEllipseConeMixedTest(TestCase):
    def assert_directed_nearest(self, source, face, path):
        first, last = BRepAdaptor_Surface(face.wrapped, True).FirstVParameter(), BRepAdaptor_Surface(face.wrapped, True).LastVParameter()
        native = face.geom_adaptor().Cone()
        axis = cad.Vector(native.Axis().Direction().Coord())
        origin = cad.Vector(native.Location().Coord())
        source_basis = source.geom_adaptor().Ellipse()
        center = cad.Vector(source_basis.Location().Coord())
        a = cad.Vector(source_basis.Position().XDirection().Coord()) * source_basis.MajorRadius()
        b = cad.Vector(source_basis.Position().YDirection().Coord()) * source_basis.MinorRadius()
        x, y = ((v-axis*v.dot(axis)).normalized() for v in (a, b))
        pieces = path.pieces
        self.assertAlmostEqual(pieces[0].domain[0], 0.)
        self.assertAlmostEqual(pieces[-1].domain[1], 1.)
        for left, right in zip(pieces, pieces[1:]):
            self.assertAlmostEqual(left.domain[1], right.domain[0])
            self.assertLess((at_fraction(left.edge, 1.)-at_fraction(right.edge, 0.)).length, 2.e-7)
        for part in pieces:
            for t in (0., .14, .33, .71, .86, 1.):
                q = at_fraction(part.edge, t)
                ray = q-origin
                radial = (ray-axis*ray.dot(axis)).normalized()
                p = center + a*radial.dot(x) + b*radial.dot(y)
                self.assertLess(source.distance_to(cad.Vertex(*p)), 2.e-7)
                station = ray.dot(axis)
                if part.role == 'inside-bottom':
                    self.assertAlmostEqual(station, first*cos(native.SemiAngle()), places=7)
                elif part.role == 'inside-top':
                    self.assertAlmostEqual(station, last*cos(native.SemiAngle()), places=7)
                self.assertAlmostEqual((p-q).length, face.distance_to(cad.Vertex(*p)), places=7)
                if t in (0., 1.):
                    endpoint = part.domain[int(t)]
                    self.assertLess((p-at_fraction(source, endpoint)).length, 2.e-7)

    def test_interior_hidden_between_two_same_rim_endpoints_produces_three_exact_pieces(self):
        raw = cone_fixture.source_arc(260., 100., z=-1.)
        face = cone_fixture.conical_face()
        path = closest_tilted_ellipse_on_cone_mixed(raw, face, closed=False)
        self.assertEqual(path.roles, ('inside-bottom', 'inside-middle', 'inside-bottom'))
        self.assertEqual([edge.geom_type for edge in path.edges],
                         [cad.GeomType.CIRCLE, cad.GeomType.BSPLINE, cad.GeomType.CIRCLE])
        self.assert_directed_nearest(raw, face, path)

    def test_off_center_clamp_excursion_cannot_pass_a_pinned_interior_review(self):
        plane = cad.Plane(origin=(0., 0., 5.), x_dir=(1., 0., 1.), z_dir=(-1., 0., 1.))
        raw = cad.Edge.make_ellipse(3.*sqrt(2.), 3., plane=plane, start_angle=315., end_angle=15.)

        def finite_cone(max_z):
            return next(f for f in cad.Solid.make_cone(.5, max_z, max_z-.5,
                         plane=cad.Plane(origin=(0., 0., .5))).faces() if f.geom_type == cad.GeomType.CONE)

        short = finite_cone(5.47)
        self.assertTrue(all(4.+1.5*cos(radians(t)) < 5.47 for t in (-45., -15., 15.)))
        self.assertGreater(4.+1.5*cos(0.), 5.47)
        long = finite_cone(6.)
        image = closest_tilted_ellipse_on_cone(raw, long, mode=TILTED_ELLIPSE_CONE_CLOSEST)
        self.assertLess(image.distance_to(cad.Vertex(5.5, 0., 5.5)), 1.e-7)
        with self.assertRaisesRegex(ValueError, 'crosses or touches'):
            closest_tilted_ellipse_on_cone(raw, short, mode=TILTED_ELLIPSE_CONE_CLOSEST)
        path = closest_tilted_ellipse_on_cone_mixed(raw, short, closed=False)
        self.assertEqual(path.roles, ('inside-middle', 'inside-top', 'inside-middle'))
        self.assertLess(path.edges[1].distance_to(cad.Vertex(5.47, 0., 5.47)), 1.e-7)
        self.assert_directed_nearest(raw, short, path)

    def test_closed_path_crosses_both_rims_and_keeps_native_seam_after_world_reverse(self):
        pose = cad.Pos(13., -18., 9.) * cad.Rot(-16., 21., 32.)
        raw = cone_fixture.source_arc(0., 360., z=2.5).reversed().moved(pose)
        face = next(f for f in cad.Solid.make_cone(7., 6., 5.).faces() if f.geom_type == cad.GeomType.CONE).moved(pose)
        path = closest_tilted_ellipse_on_cone_mixed(raw, face, closed=True)
        self.assertEqual(path.roles, ('inside-top', 'inside-middle', 'inside-bottom', 'inside-middle', 'inside-top'))
        self.assertTrue(cad.Wire(path.edges).is_closed)
        self.assert_directed_nearest(raw, face, path)

    def test_mixed_archive_pins_sorted_pieces_and_keeps_cached_geometry_during_single_rim_edit(self):
        graph, cone, sketch, receiver, key, index = cone_fixture.design(closed=True, altitude=-9.)
        link, geometry = make_surface_projection(sketch.id, graph.results[sketch.id], key, cone.id,
                                                 graph.results[cone.id], index, graph.body_names[cone.id], closest=True)
        self.assertEqual(link['direction_mode'], TILTED_CLOSED_ELLIPSE_CONE_MIXED)
        self.assertEqual(link['section_roles'], ['inside-middle', 'inside-bottom', 'inside-middle'])
        self.assertTrue(link['section_topology'][0]['closed'])
        with self.assertRaisesRegex(ValueError, 'tilted conical'):
            validate_surface_projection({**link, 'section_roles': ['inside-top']*3})
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Mixed native cone pieces.fcad')
            save_snapshot(snapshot, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            with ZipFile(snapshot) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], TILTED_ELLIPSE_CONE_MIXED_ARCHIVE)
        params = dict(opened.parameters)
        opened.set_parameters({**params, 'altitude': -18.})
        self.assertEqual(lost_projections(opened, receiver.id)[0].identifier, link['id'])
        expected = [name for name, _ in geometry.edges]
        self.assertEqual([name for name, _ in opened.results[receiver.id].linked_edges], expected)
        with self.assertRaisesRegex(ValueError, 'mixed conical side and rim'):
            make_surface_projection(sketch.id, opened.results[sketch.id], key, cone.id,
                                    opened.results[cone.id], index, opened.body_names[cone.id], closest=True,
                                    preserve_tilted_cone=TILTED_CLOSED_ELLIPSE_CONE_MIXED)
        opened.set_parameters({**params, 'altitude': -8.7})
        self.assertFalse(lost_projections(opened, receiver.id))
        self.assertEqual([name for name, _ in opened.results[receiver.id].linked_edges], expected)
        self.assertNotAlmostEqual(opened.results[receiver.id].linked_edges[0][1].length, geometry.edges[0][1].length)

    def test_native_panel_previews_exact_piece_order_and_undoes_one_projection(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, cone, sketch, receiver, key, index = cone_fixture.design(altitude=-9.)
        manager, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self, receiver, graph)
        owner = owner_fixture.IndependentSketchProjectionTest.owner(self, manager)
        owner.shell_language = ShellLanguage(owner)
        owner.shell_language.locale = 'Russian'
        owner.choose_sketch_link_source = lambda kind, title, allowed: sketch.id if kind == 'sketch_curve' else cone.id
        self.addCleanup(viewport_fixture.dispose_viewport_test_widget, owner.window)
        initial = manager.history_edit_graph.to_data()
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
        self.assertEqual(pending['direction_mode'], TILTED_ELLIPSE_CONE_MIXED)
        self.assertEqual(pending['section_roles'], ['inside-middle', 'inside-bottom'])
        self.assertEqual(pending['section_topology'][0]['types'], ['BSPLINE', 'CIRCLE'])
        self.assertEqual(manager.history_edit_graph.to_data(), initial)
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        self.assertEqual(len(manager.history_edit_graph.results[receiver.id].linked_edges), 2)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), initial)
        self.assertFalse(manager.undo_solid())
