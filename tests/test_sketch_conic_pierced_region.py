"""Preserve exact circle/ellipse and round rim members in one nearest path."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import build123d as cad
import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Curve
from PySide6 import QtWidgets
import pyvista as pv

from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature
from UI.model.project_to_surface import SurfaceProjectionReferenceLost, rebuild_surface_projection
from UI.model.sketch_conic_pierced_region import (
    PLANAR_CONIC_PIERCED_ARCHIVE, PLANAR_CONIC_PIERCED_CLOSEST, nearest_conic_on_pierced_polygon,
)
from UI.model.sketch_surface_projection_session import SketchSurfaceProjectionSession
from UI.model.snapshot import load_snapshot, save_snapshot
from test_sketch_spline_pierced_region import model, support_face
from test_sketch_spline_region_closest import make_link


def circle_model():
    graph, base, patch, upper, source = model()
    graph.edit(source.id, parameters={'points': {'o': [5., 4.25]},
                                     'entities': [{'type': 'circle', 'center': 'o', 'radius': 1.5}]})
    return graph, base, patch, upper, source


class PiercedConicTest(unittest.TestCase):
    def test_tilted_ellipse_retains_native_projected_elliptical_spans_and_circular_rim(self):
        support = support_face()
        frame = cad.Plane(origin=(5., 4.4, 4.), x_dir=(1., 0., 0.), z_dir=(0., .3, 1.))
        source = cad.Edge.make_ellipse(3., 1., frame)
        result = nearest_conic_on_pierced_polygon(source, support)
        closed, kinds = result.topology[0]
        self.assertTrue(closed)
        self.assertEqual(kinds, ('ELLIPSE', 'CIRCLE', 'ELLIPSE', 'CIRCLE', 'ELLIPSE'))
        arc = result.edges[1][1]
        native = BRepAdaptor_Curve(arc.wrapped).Circle()
        self.assertAlmostEqual(native.Radius(), 2.)
        np.testing.assert_allclose(native.Location().Coord(), (5., 5., 0.), atol=1.e-9)
        for t in np.linspace(0., 1., 69):
            p = source.position_at(float(t))
            vec = cad.Vector(p.X - 5., p.Y - 5., 0.)
            foot = cad.Vector(5., 5., 0.) + (vec.normalized() * 2. if vec.length < 2. else vec)
            self.assertLess(min(edge.distance_to(cad.Vertex(foot)) for _, edge in result.edges), 3.e-8)
        reverse = nearest_conic_on_pierced_polygon(source.reversed(), support)
        for (_, direct), (_, reversed_edge) in zip(result.edges, reversed(reverse.edges), strict=True):
            self.assertLess((direct.position_at(.2) - reversed_edge.position_at(.8)).length, 3.e-8)

    def test_center_contact_refuses_a_connected_path_even_with_two_valid_outer_arcs(self):
        support = support_face()
        center_hit = cad.Edge.make_circle(2., plane=cad.Plane(origin=(5., 3., 4.)))
        with self.assertRaisesRegex(ValueError, 'center is not unique'):
            nearest_conic_on_pierced_polygon(center_hit, support)

    def test_genuine_rim_backtracking_is_not_saved_as_three_overlapping_arcs(self):
        support = support_face()
        source = cad.Edge.make_circle(1., plane=cad.Plane(origin=(5., 3.2, 4.)))
        with self.assertRaisesRegex(ValueError, 'overlap or cross'):
            nearest_conic_on_pierced_polygon(source, support)

    def test_one_native_closed_circle_inside_a_bore_does_not_expose_chart_seams(self):
        support = support_face()
        source = cad.Edge.make_circle(.9, plane=cad.Plane(origin=(5., 5., 4.)))
        result = nearest_conic_on_pierced_polygon(source, support)
        self.assertEqual(result.topology, ((True, ('CIRCLE',)),))
        edge = result.edges[0][1]
        self.assertTrue(edge.is_closed)
        self.assertAlmostEqual(BRepAdaptor_Curve(edge.wrapped).Circle().Radius(), 2.)


class PiercedConicWorkflowTest(unittest.TestCase):
    def test_archive_has_own_mode_and_fails_closed_when_boundary_curves_change(self):
        graph, base, patch, upper, source = circle_model()
        link, geometry = make_link(graph, source, patch)
        self.assertEqual(link['direction_mode'], PLANAR_CONIC_PIERCED_CLOSEST)
        self.assertEqual(len(geometry.edges), 3)
        receiver = Feature.create('Receiving nearest conic', 'planar_sketch',
                                  {'points': {}, 'entities': [], 'links': [link]}, upper.id)
        built = graph.inserting(len(graph.features), [receiver])
        with TemporaryDirectory() as loc:
            file = Path(loc, 'Exact conic in pierced face.fcad')
            save_snapshot(file, built.latest_solid, [], [], feature_graph=built)
            with ZipFile(file) as archive:
                manifest = json.loads(archive.read('manifest.json'))
            self.assertEqual(manifest['version'], PLANAR_CONIC_PIERCED_ARCHIVE)
            loaded = load_snapshot(file, include_feature_graph=True)[-1]
            loaded.edit(base.id, parameters={'origin': [0., 0., -3.]})
            names = tuple(name for name, _ in built.results[receiver.id].linked_edges)
            self.assertEqual(tuple(name for name, _ in loaded.results[receiver.id].linked_edges), names)
            self.assertTrue(all(abs(edge.center().Z + 3.) < 1.e-7 for _, edge in loaded.results[receiver.id].linked_edges))
            loaded.set_parameters({'boreRadius': '.4 mm'})
            with self.assertRaises(SurfaceProjectionReferenceLost):
                rebuild_surface_projection(link, loaded.results[source.id], loaded.results[patch.id], None)
            self.assertEqual(set(loaded.results[receiver.id].unresolved_section_curves), set(names))

    def test_live_candidate_and_relink_preserve_native_conic_mode(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, _, patch, upper, source = circle_model()
        receiver = Feature.create('Receiving sketch', 'planar_sketch', {'points': {}, 'entities': []}, upper.id)
        graph = graph.inserting(len(graph.features), [receiver])
        plotter = pv.Plotter(off_screen=True, window_size=(600, 400))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        manager.history_edit_graph, manager.history_edit_id = graph, receiver.id
        session = SketchSurfaceProjectionSession(manager, source.id, patch.id, lambda: ('closest', None))
        self.addCleanup(session.close)
        session.source = next(iter(session.lines))
        session.face = 0
        session._preview_faces((0,))
        self.assertIsNotNone(session.preview_link)
        self.assertEqual(session.preview_link['direction_mode'], PLANAR_CONIC_PIERCED_CLOSEST)
        self.assertEqual(len(session.preview), 3)
        repaired, geom = make_link(graph, source, patch, preserve_conic_pierced=True,
                                  link_id=session.preview_link['id'])
        self.assertEqual(repaired, session.preview_link)
        self.assertEqual(len(geom.edges), 3)
