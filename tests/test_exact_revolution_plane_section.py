"""Native exact axis-normal cuts of a freeform revolution and physical trim replay."""
from copy import deepcopy
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Curve

from UI.model.exact_revolution_plane_section import (
    EXACT_REVOLUTION_PLANE_ARCHIVE, EXACT_REVOLUTION_PLANE_SECTION,
    exact_revolution_plane_sections,
)
from UI.model.feature_graph import Feature
from UI.model.legacy_conversion import encode_body
from UI.model.project_to_surface import make_face_pair_intersection, validate_surface_projection
from UI.model.sketch_lost_projections import lost_projections
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.tracked_generic_trim_sections import GENERIC_TRIM_ENDPOINTS, resolve_tracked_trim_previews
from UI.model.tracked_physical_seam_sections import TRACKED_PHYSICAL_SEAM_SECTION
from test_elliptic_spline_projection_links import rewrite_manifest
from test_tracked_physical_seam_sections import revolved_body, plate, setup_graph, select


def wall(body):
    result, = (face for face in body.faces() if face.geom_type == cad.GeomType.REVOLUTION)
    return result


def base(body, z):
    result, = (face for face in body.faces()
               if face.geom_type == cad.GeomType.PLANE and abs(face.center().Z-z)<1.e-7)
    return result


def expected_radius(z):
    # Independent rational quadratic: solve z*(1+.8*t-.8*t*t)
    # = 5.6*t+.4*t*t, then evaluate the radial numerator.
    a, b = .4+.8*z, 5.6-.8*z
    t = 2.*z/(b+math.sqrt(b*b+4.*a*z))
    return (3.+8.*t-7.*t*t)/(1.+.8*t-.8*t*t)


class ExactRevolutionPlaneTest(TestCase):
    def assert_circle(self, edge, z, *, radius=None):
        self.assertEqual(edge.geom_type, cad.GeomType.CIRCLE)
        circle = BRepAdaptor_Curve(edge.wrapped).Circle()
        self.assertAlmostEqual(circle.Radius(), expected_radius(z) if radius is None else radius, places=7)
        self.assertAlmostEqual(circle.Location().Z(), z, places=8)
        self.assertAlmostEqual(abs(circle.Axis().Direction().Z()), 1., places=10)

    def test_verified_exact_circle_merges_periodic_parameter_seam(self):
        first, second = wall(revolved_body()), base(plate(), 2.4)
        section, = exact_revolution_plane_sections(first, second)
        self.assert_circle(section.edge, 2.4)
        self.assertFalse(section.edge.is_closed)
        self.assertAlmostEqual(section.edge.position_at(0.).Y, -2., places=7)
        self.assertAlmostEqual(section.edge.position_at(1.).Y, 2., places=7)
        self.assertAlmostEqual(section.edge.position_at(.5).X, expected_radius(2.4), places=7)
        swapped, = exact_revolution_plane_sections(second, first)
        self.assertLess((section.edge.position_at(0.)-swapped.edge.position_at(0.)).length, 1.e-9)
        for t in (0., .17, .5, .82, 1.):
            vertex = cad.Vertex(*section.edge.position_at(t))
            self.assertLess(first.distance_to(vertex), 2.e-6)
            self.assertLess(second.distance_to(vertex), 2.e-6)

    def test_full_circle_and_rigid_transformation(self):
        first = wall(revolved_body())
        second = base(cad.Solid.make_box(12., 12., .4, cad.Plane(origin=(-6., -6., 2.4))), 2.4)
        section, = exact_revolution_plane_sections(first, second)
        self.assertTrue(section.edge.is_closed)
        self.assert_circle(section.edge, 2.4)
        self.assertAlmostEqual(section.edge.length, math.tau*expected_radius(2.4), places=6)
        placement = cad.Pos(11., -7., 13.) * cad.Rot(23., 37., -12.)
        moved, = exact_revolution_plane_sections(first.moved(placement), second.moved(placement))
        self.assertTrue(moved.edge.is_closed)
        self.assertAlmostEqual(moved.edge.radius, section.edge.radius, places=7)
        self.assertLess((moved.edge.position_at(.31)-section.edge.moved(placement).position_at(.31)).length, 2.e-7)

    def test_interior_planar_opening_clips_exact_circle(self):
        # A true opening is removed from the finite planar face only.
        first = wall(revolved_body())
        outer = cad.Solid.make_box(12., 12., .4, cad.Plane(origin=(-6., -6., 2.4)))
        cutter = cad.Solid.make_box(3., 1., 1., cad.Plane(origin=(3., -.5, 2.1)))
        second = base(outer.cut(cutter), 2.4)
        section, = exact_revolution_plane_sections(first, second)
        self.assertFalse(section.edge.is_closed)
        self.assert_circle(section.edge, 2.4)
        self.assertGreater(section.edge.length, 20.)
        self.assertAlmostEqual(abs(section.edge.position_at(0.).Y), .5, places=7)
        self.assertAlmostEqual(abs(section.edge.position_at(1.).Y), .5, places=7)
        self.assertGreater(section.edge.position_at(0.).X, 4.)
        self.assertGreater(section.edge.position_at(1.).X, 4.)

    def test_invalid_station_inclined_plane_and_nonmonotone_meridian_refuse(self):
        first = wall(revolved_body())
        second = base(plate(), 2.4)
        for invalid in (second.moved(cad.Pos(0., 0., -2.4)),
                        second.moved(cad.Pos(0., 0., 5.)),
                        second.moved(cad.Rot(2., 0., 0.))):
            with self.assertRaises(ValueError):
                exact_revolution_plane_sections(first, invalid)
        # Reversing height along a strictly increasing radial meridian
        # can produce several circles; do not select one arbitrarily.
        curve = cad.Edge.make_bezier((2., 0., 0.), (12., 0., 6.), (22., 0., -4.), (32., 0., 2.))
        from OCP.Geom import Geom_SurfaceOfRevolution
        from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
        from OCP.gp import gp_Ax1, gp_Pnt, gp_Dir
        from UI.model.curve_spans import native_curve
        support = Geom_SurfaceOfRevolution(native_curve(curve)[0], gp_Ax1(gp_Pnt(0.,0.,0.), gp_Dir(0.,0.,1.)))
        face = cad.Face(BRepBuilderAPI_MakeFace(support, 0., math.tau, 0., 1., 1.e-7).Face())
        self.assertTrue(face.is_valid)
        with self.assertRaisesRegex(ValueError, 'monotone'):
            exact_revolution_plane_sections(face, second)

    def test_exact_link_identity_motion_reopen_and_actual_donor_loss(self):
        graph, source, target, sketch = setup_graph()
        move = Feature.create('Положение плиты', 'move',
                              {'translation': [0., 0., .1], 'body_targets': [graph.body_names[target.id][0]]}, target.id)
        graph = graph.inserting(2, [move])
        args = select(graph, source, move, z=2.5)
        generic, _ = make_face_pair_intersection(*args)
        self.assertEqual(generic['direction_mode'], TRACKED_PHYSICAL_SEAM_SECTION)
        link, geometry = make_face_pair_intersection(*args, exact_revolution_plane=True)
        self.assertEqual(link['direction_mode'], EXACT_REVOLUTION_PLANE_SECTION)
        self.assertEqual(link['section_topology'], [{'closed':False,'types':['CIRCLE']}])
        key, arc = geometry.edges[0]
        self.assert_circle(arc, 2.5)
        graph.edit(sketch.id, parameters={'entities': [], 'links': [link]})
        markers, = resolve_tracked_trim_previews(graph, link, geometry)
        for (point, (donor,)), endpoint in zip(markers, (arc.position_at(0.), arc.position_at(1.)), strict=True):
            self.assertLess((point-endpoint).length, 1.e-7)
            self.assertLess(donor.distance_to(cad.Vertex(*point)), 2.e-6)
        graph.edit(move.id, parameters={**move.parameters,'translation':[0.,0.,.4]})
        self.assertFalse(lost_projections(graph, sketch.id))
        live_key, live = graph.results[sketch.id].linked_edges[0]
        self.assertEqual(live_key, key)
        self.assert_circle(live, 2.8)
        with TemporaryDirectory() as work:
            snapshot, older = (Path(work, name) for name in ('exact.fcad', 'older.fcad'))
            save_snapshot(snapshot, graph.latest_solid, [], [], feature_graph=graph)
            with ZipFile(snapshot) as package:
                self.assertEqual(json.loads(package.read('manifest.json'))['version'], EXACT_REVOLUTION_PLANE_ARCHIVE)
            rewrite_manifest(snapshot, older, lambda manifest: manifest.update(version=887))
            with self.assertRaisesRegex(ValueError, 'projection archive data'):
                load_snapshot(older, include_feature_graph=True)
            loaded = load_snapshot(snapshot, include_feature_graph=True)[-1]
            self.assertFalse(lost_projections(loaded, sketch.id))
            self.assertEqual(loaded.feature_step(sketch.id).parameters['links'][0][GENERIC_TRIM_ENDPOINTS],
                             link[GENERIC_TRIM_ENDPOINTS])
            self.assert_circle(loaded.results[sketch.id].linked_edges[0][1], 2.8)
            loaded.edit(source.id, parameters={'brep':encode_body(revolved_body().moved(cad.Pos(.2,0.,0.)))})
            row, = lost_projections(loaded, sketch.id)
            self.assertFalse(row.can_relink)
            self.assertEqual(row.identifier, link['id'])
            self.assert_circle(loaded.results[sketch.id].linked_edges[0][1], 2.8)
            loaded.edit(source.id, parameters=deepcopy(source.parameters))
            self.assertFalse(lost_projections(loaded, sketch.id))

    def test_invalid_saved_topology_and_relink_refuse(self):
        graph, source, target, sketch = setup_graph()
        args = select(graph, source, target)
        link, _ = make_face_pair_intersection(*args, exact_revolution_plane=True)
        for change in (lambda recipe: recipe.pop(GENERIC_TRIM_ENDPOINTS),
                       lambda recipe: recipe['section_topology'][0].update(types=['BSPLINE']),
                       lambda recipe: recipe['source_face'].update(track_survivors=True),
                       lambda recipe: recipe['section_topology'][0].update(closed=True)):
            altered=deepcopy(link)
            change(altered)
            with self.assertRaises(ValueError):
                validate_surface_projection(altered)
        with self.assertRaises(ValueError):
            make_face_pair_intersection(*args, exact_revolution_plane=True, link_id=link['id'])

    def test_exact_closed_link_keeps_one_circle_and_opening_does_not_replace_it(self):
        graph, source, target, sketch = setup_graph()
        full = cad.Solid.make_box(12., 12., .4, cad.Plane(origin=(-6., -6., 2.4)))
        graph.edit(target.id, parameters={'brep':encode_body(full)})
        link, geometry = make_face_pair_intersection(*select(graph, source, target), exact_revolution_plane=True)
        self.assertEqual(link['section_topology'], [{'closed': True, 'types': ['CIRCLE']}])
        self.assertNotIn(GENERIC_TRIM_ENDPOINTS, link)
        self.assertTrue(geometry.edges[0][1].is_closed)
        graph.edit(sketch.id, parameters={'entities': [], 'links': [link]})
        self.assertFalse(lost_projections(graph, sketch.id))
        graph.edit(target.id, parameters={'brep':encode_body(plate())})
        row, = lost_projections(graph, sketch.id)
        self.assertFalse(row.can_relink)
        self.assertTrue(graph.results[sketch.id].linked_edges[0][1].is_closed)
        graph.edit(target.id, parameters={'brep':encode_body(full)})
        self.assertFalse(lost_projections(graph, sketch.id))
