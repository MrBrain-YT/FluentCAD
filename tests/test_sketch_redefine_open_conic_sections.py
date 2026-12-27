"""The receiving plane moves without moving an authored open-conic section or its pipe."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from PySide6 import QtWidgets

from UI.main.shell_language import ShellLanguage
from UI.main.sketch_redefine_plane_dialog import SketchRedefinePlaneDialog
from UI.model.exact_open_conic_sketch_section import EXACT_OPEN_CONIC_ARC_SECTION, EXACT_OPEN_CONIC_RAIL_SECTION
from UI.model.feature_graph import Feature
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_pipe import FIXED_SECTION_PIPE_AXIS, section_pipe_paths
from UI.model.sketch_redefine_plane import redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot
from test_exact_closed_conic_sketch_section import linked_recipe
from test_exact_open_conic_sketch_arc_links import design as arcs
from test_exact_open_conic_sketch_rail_links import design as rails, set_arc
import test_sketch_redefine_live_two_sketch_reference as edge_controls


def setup(fixture, mode, *, with_pipe=False):
    graph, arc, line, receiver = fixture()
    frame = ({'origin': [1., 0., 0.], 'normal': [1., 0., 0.], 'x_dir': [0., 1., 0.]}
             if mode == EXACT_OPEN_CONIC_RAIL_SECTION else
             {'origin': [0., 0., 8.], 'normal': [-.5, 0., 1.], 'x_dir': [1., 0., .5]})
    plane = Feature.create('Плоскость живого пересечения', 'datum_plane', frame)
    graph = graph.inserting(len(graph.features)-1, [plane])
    link, geometry = linked_recipe(graph, arc, line)
    graph.edit(receiver.id, parameters={
        'points': {'center': [11., 0.]}, 'entities': [{'type': 'circle', 'center': 'center', 'radius': 1.5}],
        'links': [link],
    })
    pipe = None
    if with_pipe:
        result = graph.results[receiver.id]
        (first_name, _), *_ = geometry.edges
        options = {(receiver.id, 'derived:'+name) for name, _ in result.linked_edges}
        path = next(path for path in section_pipe_paths(receiver.id, result, options)
                    if (receiver.id, 'derived:'+first_name) in path)
        pipe = Feature.create('Труба по первой ветви', 'pipe', {'path': [list(ref) for ref in path],
                                                               'size': .32}, receiver.id)
        graph = graph.inserting(len(graph.features), [pipe])
    return graph, arc, line, receiver, plane, link, pipe


class RedefineOpenConicSectionsTest(TestCase):
    assert_directed_curves_equal = edge_controls.RedefineTwoSketchIntersectionTest.assert_directed_curves_equal

    def test_receiver_becomes_coplanar_but_reference_branches_and_pipe_keep_world_shape(self):
        for fixture, mode in ((rails, EXACT_OPEN_CONIC_RAIL_SECTION), (arcs, EXACT_OPEN_CONIC_ARC_SECTION)):
            with self.subTest(mode=mode):
                graph, _, _, receiver, plane, link, pipe = setup(fixture, mode, with_pipe=True)
                original = graph.results[receiver.id]
                self.assertIn(pipe.id, graph.results)
                original_solid = graph.results[pipe.id]
                baseline = graph.to_data()
                plan = redefine_sketch_plane(graph, receiver.id, plane.id, allow_reorient=True)
                actual = plan.graph.results[receiver.id]
                self.assertEqual(plan.fixed_live_curves, tuple(name for name, _ in original.linked_edges))
                self.assertEqual(plan.fixed_pipes, (pipe.name,))
                self.assertFalse(actual.off_plane_edge_names)
                self.assertFalse(actual.unresolved_section_curves)
                self.assertEqual(actual.profile_keys, original.profile_keys)
                self.assertEqual(len(actual.profiles), 1)
                self.assertEqual(plan.graph.feature_step(receiver.id).parameters['links'],
                                 graph.feature_step(receiver.id).parameters['links'])
                self.assert_directed_curves_equal(original.linked_edges, actual.linked_edges)
                retained = plan.graph.results[pipe.id]
                self.assertAlmostEqual(retained.volume, original_solid.volume, places=8)
                self.assertLess((retained.center()-original_solid.center()).length, 2.e-7)
                args = plan.graph.feature_step(pipe.id).parameters
                self.assertEqual(args['path'], pipe.parameters['path'])
                if mode == EXACT_OPEN_CONIC_ARC_SECTION:
                    self.assertEqual(args[FIXED_SECTION_PIPE_AXIS], list(original.plane.z_dir))
                self.assertEqual(graph.to_data(), baseline)
                with TemporaryDirectory() as directory:
                    path = Path(directory)/'Плоскость и неподвижная труба.fcad'
                    save_snapshot(path, retained, [], [], feature_graph=plan.graph)
                    reopened = load_snapshot(path, include_feature_graph=True)[-1]
                self.assertEqual(reopened.to_data(), plan.graph.to_data())
                self.assertFalse(lost_projections(reopened, receiver.id))
                self.assertEqual(reopened.feature_step(receiver.id).parameters['links'][0]['section_roles'],
                                 link['section_roles'])

    def test_redo_dialog_reports_fixed_native_references_in_russian_before_apply(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, _, _, receiver, plane, _, _ = setup(arcs, EXACT_OPEN_CONIC_ARC_SECTION)
        owner = type('Host', (), {'window': QtWidgets.QWidget()})()
        self.addCleanup(owner.window.deleteLater)
        translator = ShellLanguage(owner)
        translator.locale = 'Russian'
        seen = []
        baseline = graph.to_data()
        panel = SketchRedefinePlaneDialog(graph, receiver.id, owner.window, translate=translator.text,
                                          preview=seen.append)
        self.addCleanup(panel.deleteLater)
        panel.allow_reorient.setChecked(True)
        panel.plane.setCurrentIndex(panel.plane.findData(plane.id))
        self.assertTrue(panel.confirm.isEnabled(), panel.review_label.text())
        self.assertIn('Связанные пространственные кривые останутся', panel.review_label.text())
        self.assertEqual(len(seen[-1].fixed_live_curves), 2)
        self.assertEqual(graph.to_data(), baseline)

    def test_lost_crossing_blocks_receiver_redefinition_even_with_reprojection_allowed(self):
        graph, arc, _, receiver, plane, _, _ = setup(rails, EXACT_OPEN_CONIC_RAIL_SECTION)
        set_arc(graph, arc, 232., 345.)
        self.assertTrue(lost_projections(graph, receiver.id))
        before = graph.to_data()
        with self.assertRaisesRegex(ValueError, 'Restore the live spatial reference'):
            redefine_sketch_plane(graph, receiver.id, plane.id, allow_reorient=True, allow_reproject=True)
        self.assertEqual(graph.to_data(), before)
