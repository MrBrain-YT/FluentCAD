"""Straight sketch segments keep a native line/rim path on a pierced face."""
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
from UI.model.sketch_segment_pierced_region import (
    PLANAR_SEGMENT_PIERCED_ARCHIVE, PLANAR_SEGMENT_PIERCED_CLOSEST, nearest_segment_on_pierced_polygon,
)
from UI.model.sketch_surface_projection_session import SketchSurfaceProjectionSession
from UI.model.snapshot import load_snapshot, save_snapshot
from test_sketch_spline_pierced_region import model, support_face
from test_sketch_spline_region_closest import make_link


def segment_model():
    graph, base, face, upper, source = model()
    graph.edit(source.id, parameters={'points': {'a': [2., 4.], 'b': [8., 4.]},
                                     'entities': [{'type': 'line', 'points': ['a', 'b']}]})
    return graph, base, face, upper, source


class PiercedSegmentGeometryTest(unittest.TestCase):
    def test_spatial_segment_projects_to_lines_and_true_circle_in_source_direction(self):
        target = support_face()
        source = cad.Edge.make_line((2., 4., 3.), (8., 4., 9.))
        section = nearest_segment_on_pierced_polygon(source, target)
        self.assertEqual(section.topology, ((False, ('LINE', 'CIRCLE', 'LINE')),))
        a, b, c = (edge for _, edge in section.edges)
        np.testing.assert_allclose(tuple(a.position_at(1.)), (5. - np.sqrt(3.), 4., 0.), atol=1.e-8)
        np.testing.assert_allclose(tuple(c.position_at(0.)), (5. + np.sqrt(3.), 4., 0.), atol=1.e-8)
        native = BRepAdaptor_Curve(b.wrapped).Circle()
        self.assertAlmostEqual(native.Radius(), 2.)
        np.testing.assert_allclose(native.Location().Coord(), (5., 5., 0.), atol=1.e-8)
        reverse = nearest_segment_on_pierced_polygon(source.reversed(), target)
        for (_, direct), (_, reversed_edge) in zip(section.edges, reversed(reverse.edges), strict=True):
            self.assertLess((direct.position_at(.2) - reversed_edge.position_at(.8)).length, 2.e-8)

    def test_antecedent_exterior_projection_uses_outer_edge_but_never_jumps_to_inner_rim(self):
        target = support_face()
        source = cad.Edge.make_line((-2., 4., 3.), (9., 4., 7.))
        section = nearest_segment_on_pierced_polygon(source, target)
        self.assertEqual(section.topology, ((False, ('LINE', 'CIRCLE', 'LINE')),))
        self.assertLess((section.edges[0][1].position_at(0.) - cad.Vector(0., 4., 0.)).length, 2.e-8)
        self.assertLess((section.edges[-1][1].position_at(1.) - cad.Vector(9., 4., 0.)).length, 2.e-8)

    def test_center_and_perpendicular_line_refuse_instead_of_emitting_unrelated_geometry(self):
        target = support_face()
        with self.assertRaisesRegex(ValueError, 'center is not unique'):
            nearest_segment_on_pierced_polygon(cad.Edge.make_line((2., 5., 3.), (8., 5., 9.)), target)
        with self.assertRaisesRegex(ValueError, 'projects to a point'):
            nearest_segment_on_pierced_polygon(cad.Edge.make_line((1., 1., 3.), (1., 1., 9.)), target)


class PiercedSegmentWorkflowTest(unittest.TestCase):
    def test_archive_has_native_type_gate_and_keeps_moved_face(self):
        graph, base, patch, upper, source = segment_model()
        link, geometry = make_link(graph, source, patch)
        self.assertEqual(link['direction_mode'], PLANAR_SEGMENT_PIERCED_CLOSEST)
        self.assertEqual(link['section_topology'], [{'closed': False, 'types': ['LINE', 'CIRCLE', 'LINE']}])
        self.assertEqual(len(geometry.edges), 3)
        receiver = Feature.create('Receiving nearest segment', 'planar_sketch',
                                  {'points': {}, 'entities': [], 'links': [link]}, upper.id)
        built = graph.inserting(len(graph.features), [receiver])
        with TemporaryDirectory() as loc:
            file = Path(loc, 'Exact nearest segment rim.fcad')
            save_snapshot(file, built.latest_solid, [], [], feature_graph=built)
            with ZipFile(file) as archive:
                manifest = json.loads(archive.read('manifest.json'))
            self.assertEqual(manifest['version'], PLANAR_SEGMENT_PIERCED_ARCHIVE)
            loaded = load_snapshot(file, include_feature_graph=True)[-1]
            loaded.edit(base.id, parameters={'origin': [0., 0., -3.]})
            names = tuple(name for name, _ in built.results[receiver.id].linked_edges)
            self.assertEqual(tuple(name for name, _ in loaded.results[receiver.id].linked_edges), names)
            self.assertTrue(all(abs(edge.center().Z + 3.) < 1.e-7 for _, edge in loaded.results[receiver.id].linked_edges))
            loaded.set_parameters({'boreRadius': '.4 mm'})
            with self.assertRaises(SurfaceProjectionReferenceLost):
                rebuild_surface_projection(link, loaded.results[source.id], loaded.results[patch.id], None)
            self.assertEqual(set(loaded.results[receiver.id].unresolved_section_curves), set(names))

    def test_live_preview_can_apply_exact_linear_and_circular_pieces(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, _, patch, upper, source = segment_model()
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
        self.assertEqual(session.preview_link['direction_mode'], PLANAR_SEGMENT_PIERCED_CLOSEST)
        self.assertEqual(len(session.preview), 3)
        repaired, geom = make_link(graph, source, patch, preserve_segment_pierced=True,
                                  link_id=session.preview_link['id'])
        self.assertEqual(repaired, session.preview_link)
        self.assertEqual(geom.edges[1][1].geom_type, cad.GeomType.CIRCLE)
