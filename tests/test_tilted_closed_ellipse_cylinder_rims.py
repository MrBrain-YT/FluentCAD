"""One exact closed tilted ellipse closest loop crossing finite cylinder rims."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
from PySide6 import QtCore, QtTest, QtWidgets

import test_independent_sketch_projection as owner_fixture
import test_sketch_scene_constraints as viewport_fixture
from test_sketch_exact_orthographic import at_fraction
from test_tilted_ellipse_cylinder_closest import ellipse
from test_tilted_ellipse_cylinder_rims import band, model
from UI.model.curve_spans import curve_interval
from UI.model.project_to_surface import (
    make_surface_projection, named_surface_projection_curves, validate_surface_projection,
)
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_tilted_ellipse_cylinder import (
    TILTED_ELLIPSE_CYLINDER_CLOSEST, TILTED_CLOSED_ELLIPSE_CYLINDER_RIMS_ARCHIVE,
    TILTED_CLOSED_ELLIPSE_CYLINDER_RIMS_CLOSEST, closest_tilted_closed_ellipse_cylinder_rims,
)
from UI.model.snapshot import load_snapshot, save_snapshot


ROLES = ('inside-top', 'inside-middle', 'inside-bottom', 'inside-middle', 'inside-top')
TYPES = ('CIRCLE', 'ELLIPSE', 'CIRCLE', 'ELLIPSE', 'CIRCLE')


def fixture():
    graph, stock, sketch, receiver, _, index = model()
    params = graph.feature_step(sketch.id).parameters
    ellipse = params['entities'][0]
    ellipse['is_closed'] = True
    ellipse.pop('start_angle')
    ellipse.pop('end_angle')
    graph.edit(sketch.id, parameters=params)
    key, _ = named_surface_projection_curves(graph.results[sketch.id])[0]
    return graph, stock, sketch, receiver, key, index


class FullTiltedEllipseCylinderRimsTest(TestCase):
    def assert_closed_nearest(self, source, face, path):
        wire = cad.Wire(path.edges)
        self.assertTrue(wire.is_closed and wire.is_valid)
        self.assertLess((path.edges[0].position_at(0.) - path.edges[-1].position_at(1.)).length, 1.e-7)
        self.assertAlmostEqual(sum(edge.length for edge in path.edges), 23.500886219400236, places=7)
        for part in path.pieces:
            lo, hi = part.domain
            for t in (0., .18, .41, .83, 1.):
                raw = at_fraction(source, lo + (hi - lo) * t)
                actual = at_fraction(part.edge, t)
                expected = cad.Vector(raw.X * .6, raw.Y * .6, min(5., max(0., raw.Z)))
                self.assertLess((actual - expected).length, 1.e-7)
                self.assertAlmostEqual(face.distance_to(cad.Vertex(*raw)), (raw - actual).length, places=7)

    def test_rim_or_side_seam_and_reversed_native_closed_loop(self):
        rolled = ellipse(z=2., full=True)
        for source, expected in ((rolled, ROLES), (rolled.reversed(), ROLES[::-1]),
                                 (curve_interval(rolled, .25, 1.25), (
                                     'inside-middle', 'inside-bottom', 'inside-middle', 'inside-top', 'inside-middle'))):
            with self.subTest(forward=source.is_forward, expected=expected):
                face = band()
                path = closest_tilted_closed_ellipse_cylinder_rims(source, face)
                self.assertEqual(path.roles, expected)
                self.assert_closed_nearest(source, face, path)
        with self.assertRaisesRegex(ValueError, 'complete closed ellipse'):
            closest_tilted_closed_ellipse_cylinder_rims(ellipse(z=2.), band())

    def test_graph_roundtrip_retains_one_closed_group_and_does_not_change_role_on_height_edit(self):
        graph, stock, sketch, receiver, key, index = fixture()
        source, target = graph.results[sketch.id], graph.results[stock.id]
        link, geometry = make_surface_projection(sketch.id, source, key, stock.id, target, index,
                                                 graph.body_names[stock.id], closest=True)
        self.assertEqual(link['direction_mode'], TILTED_CLOSED_ELLIPSE_CYLINDER_RIMS_CLOSEST)
        self.assertEqual(link['section_roles'], list(ROLES))
        self.assertEqual(link['section_topology'], [{'closed': True, 'types': list(TYPES)}])
        self.assertEqual(tuple(edge.geom_type.name for _, edge in geometry.edges), TYPES)
        with self.assertRaisesRegex(ValueError, 'side and rim topology'):
            validate_surface_projection({**link, 'section_topology': [{'closed': False, 'types': list(TYPES)}]})
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Exact closed ellipse across cylinder rims.fcad')
            save_snapshot(snapshot, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            with ZipFile(snapshot) as archive:
                manifest = json.loads(archive.read('manifest.json'))
                self.assertEqual(manifest['version'], TILTED_CLOSED_ELLIPSE_CYLINDER_RIMS_ARCHIVE)
        self.assertEqual(opened.to_data(), graph.to_data())
        params = dict(opened.parameters)
        opened.set_parameters({**params, 'height': 20.})
        self.assertEqual(lost_projections(opened, receiver.id)[0].identifier, link['id'])
        now, _ = make_surface_projection(sketch.id, opened.results[sketch.id], key, stock.id,
                                         opened.results[stock.id], index, opened.body_names[stock.id], closest=True)
        self.assertEqual(now['direction_mode'], TILTED_ELLIPSE_CYLINDER_CLOSEST)
        opened.set_parameters(params)
        self.assertFalse(lost_projections(opened, receiver.id))
        self.assertEqual(tuple(name for name, _ in opened.results[receiver.id].linked_edges),
                         tuple(name for name, _ in geometry.edges))

    def test_native_panel_review_applies_closed_group_and_one_undo(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, stock, sketch, receiver, key, index = fixture()
        manager, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self, receiver, graph)
        owner = owner_fixture.IndependentSketchProjectionTest.owner(self, manager)
        self.addCleanup(viewport_fixture.dispose_viewport_test_widget, owner.window)
        initial = manager.history_edit_graph.to_data()

        def choose(kind, title, *, allowed):
            selected = sketch.id if kind == 'sketch_curve' else stock.id
            self.assertIn(selected, allowed)
            return selected

        owner.choose_sketch_link_source = choose
        self.assertTrue(owner.start_sketch_surface_projection())
        panel, session = owner.sketch_modifier_panel, manager.sketch_modifier
        self.addCleanup(manager.stop_sketch_modifier)
        controller = panel.findChild(QtWidgets.QComboBox)
        controller.setCurrentIndex(controller.findData('closest'))
        session._picked_source = lambda: key
        session._picked_target = lambda: index
        manager._on_click()
        manager._on_click()
        row, = session.review_rows
        self.assertEqual(row.pieces, 5)
        self.assertEqual(manager.history_edit_graph.to_data(), initial)
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        current = manager.history_edit_graph
        link, = current.feature_step(receiver.id).parameters['links']
        self.assertEqual(link['direction_mode'], TILTED_CLOSED_ELLIPSE_CYLINDER_RIMS_CLOSEST)
        self.assertTrue(link['section_topology'][0]['closed'])
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), initial)
