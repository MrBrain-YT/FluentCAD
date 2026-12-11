from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

import build123d as cad
from PySide6 import QtCore, QtTest, QtWidgets
import test_independent_sketch_projection as projection_fixture
import test_sketch_scene_constraints as native_fixture

from UI.model.feature_graph import Feature, FeatureGraph, sketch_profile_witness
from UI.model.sketch_face_relink import _axes_sides, make_rectangular_face_replacement
from UI.model.sketch_links import make_sketch_link
from UI.model.sketch_lost_projections import lost_projections, relink_lost_projection
from UI.model.sketch_projection_curves import projectable_sketch_curves
from UI.model.snapshot import load_snapshot, save_snapshot


def top(shape):
    return max(range(len(shape.faces())), key=lambda i: shape.faces()[i].center().Z)


def design():
    source = Feature.create('Old target', 'primitive', {'type': 'box', 'dimensions': [4, 6, 8]})
    replacement = Feature.create('Replacement target', 'primitive', {
        'type': 'box', 'dimensions': ['width', 6, 8], 'position': [6, 2, 0],
    })
    plane = Feature.create('Plane', 'datum_plane', {})
    sketch = Feature.create('Projected rectangle', 'planar_sketch', {'entities': []}, plane.id)
    graph = FeatureGraph([source, replacement, plane, sketch], {'width': 7})
    shape = graph.results[source.id]
    ref, _ = make_sketch_link('project', 'face', source.id, shape, top(shape),
                              graph.body_names[source.id], cad.Plane.XY, link_id='face')
    # Existing archives are not required to use the new solid's traversal order.
    anchors = list(ref['anchors'])
    ref['anchors'] = [anchors[i] for i in (2, 0, 3, 1)]
    graph.edit(sketch.id, parameters={'entities': [], 'links': [ref]})
    old = graph.results[sketch.id]
    extrusion = Feature.create('Closed profile consumer', 'extrude', {
        'distance': 2, 'profile_index': 0, 'profile_count': 1, 'profile_key': old.profile_keys[0],
        'profile_witness': sketch_profile_witness(old, 0),
    }, sketch.id)
    curve_index = next(i for i, (name, _) in enumerate(projectable_sketch_curves(old)) if name == 'derived:face:0')
    link, _ = make_sketch_link('project', 'sketch_curve', sketch.id, old, curve_index, None,
                               cad.Plane.XY, link_id='copied-side')
    downstream = Feature.create('Same physical side', 'planar_sketch', {'entities': [], 'links': [link]}, plane.id)
    graph = FeatureGraph([*graph.features, extrusion, downstream], graph.parameters, previous=graph)
    graph.edit(source.id, parameters={'type': 'cylinder', 'dimensions': [3, 8]})
    return source, replacement, sketch, extrusion, downstream, graph


def repair(graph, sketch, replacement):
    original = next(step.parameters['links'][0] for step in graph.features if step.id == sketch.id)
    shape = graph.results[replacement.id]
    reference, preview = make_rectangular_face_replacement(original, replacement.id, shape, top(shape),
                                                           graph.body_names[replacement.id], graph.results[sketch.id].plane)
    return relink_lost_projection(graph, sketch.id, 'face', reference, preview)


class LostRectangularFaceRelinkTest(unittest.TestCase):
    def test_permuted_old_labels_follow_exact_sides_and_dependents_after_save_open(self):
        _, replacement, sketch, extrusion, downstream, graph = design()
        old = graph.results[sketch.id]
        old_names = _axes_sides(old.linked_edges, old.plane)
        lost, = lost_projections(graph, sketch.id)
        self.assertTrue(lost.can_relink)
        frozen = graph.to_data()
        repaired = repair(graph, sketch, replacement)
        self.assertEqual(graph.to_data(), frozen)
        new = repaired.results[sketch.id]
        self.assertEqual(_axes_sides(new.linked_edges, new.plane), old_names)
        self.assertEqual(old.profile_keys, new.profile_keys)
        self.assertFalse(repaired.link_issues)
        self.assertAlmostEqual(repaired.results[extrusion.id].volume, 84.)
        self.assertAlmostEqual(repaired.results[extrusion.id].center().X, 6.)
        child = repaired.results[downstream.id].linked_edges[0][1]
        source = dict(new.linked_edges)['face:0']
        self.assertAlmostEqual((child.center() - source.center()).length, 0.)
        self.assertAlmostEqual(child.length, source.length)
        updated = next(step.parameters['links'][0] for step in repaired.features if step.id == sketch.id)
        self.assertEqual(updated['source_id'], replacement.id)
        self.assertIs(updated['reference']['track_survivors'], False)
        self.assertTrue(all(anchor.get('body_frame') for anchor in updated['anchors']))
        with TemporaryDirectory() as folder:
            file = Path(folder) / 'RectangularRelink.fcad'
            save_snapshot(file, repaired.latest_solid, [], [], feature_graph=repaired)
            reopened = load_snapshot(file, include_feature_graph=True)[-1]
        reopened.set_parameters({'width': 9})
        self.assertAlmostEqual(reopened.results[extrusion.id].volume, 108.)
        self.assertEqual(_axes_sides(reopened.results[sketch.id].linked_edges, new.plane), old_names)
        self.assertFalse(reopened.link_issues)
        last = reopened.results[extrusion.id].volume
        reopened.edit(replacement.id, parameters={'type': 'cylinder', 'dimensions': [2, 7]})
        self.assertIn('face', reopened.link_issues[sketch.id])
        self.assertAlmostEqual(reopened.results[extrusion.id].volume, last)

    def test_hole_tilt_and_unverifiable_trim_fail_without_changes(self):
        _, replacement, sketch, _, _, graph = design()
        original = next(step.parameters['links'][0] for step in graph.features if step.id == sketch.id)
        plane = graph.results[sketch.id].plane
        frozen = graph.to_data()
        holed = cad.Box(8, 6, 4) - cad.Cylinder(1, 8)
        with self.assertRaisesRegex(ValueError, 'holes'):
            make_rectangular_face_replacement(original, replacement.id, holed, top(holed), ('named',), plane)
        solid = graph.results[replacement.id]
        side = next(i for i, face in enumerate(solid.faces()) if abs(face.normal_at().Z) < 1.e-6)
        with self.assertRaisesRegex(ValueError, 'parallel'):
            make_rectangular_face_replacement(original, replacement.id, solid, side, graph.body_names[replacement.id], plane)
        rotated = cad.Box(8, 6, 4).rotate(cad.Axis.Z, 15)
        with self.assertRaisesRegex(ValueError, 'aligned'):
            make_rectangular_face_replacement(original, replacement.id, rotated, top(rotated), ('named',), plane)
        self.assertEqual(graph.to_data(), frozen)

    def test_rejects_a_new_rectangular_contour_that_would_retarget_a_witnessed_profile(self):
        _, replacement, sketch, extrusion, _, graph = design()
        params = next(step.parameters for step in graph.features if step.id == sketch.id)
        params['points'] = {'inner': [6, 2]}
        params['entities'] = [{'type': 'circle', 'center': 'inner', 'radius': 1.}]
        graph.edit(sketch.id, parameters=params)
        before = graph.to_data()
        with self.assertRaisesRegex(ValueError, 'profile'):
            repair(graph, sketch, replacement)
        self.assertEqual(graph.to_data(), before)
        self.assertAlmostEqual(graph.results[extrusion.id].volume, 48.)

    def test_native_lost_manager_clicks_face_preview_cancel_and_one_undo(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        _, replacement, sketch, extrusion, _, graph = design()
        manager, hover = native_fixture.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        owner = projection_fixture.IndependentSketchProjectionTest.owner(self, manager)
        owner.choose_sketch_link_source = lambda *_: replacement.id
        messages = []
        owner.report_status = manager.status_callback = messages.append
        before = manager.history_edit_graph.to_data()

        def choose(dialog):
            QtCore.QTimer.singleShot(0, lambda: QtTest.QTest.mouseClick(dialog.relink, QtCore.Qt.LeftButton))
            return dialog.exec()

        owner.panel_inputs = SimpleNamespace(exec_dialog=choose)
        self.assertTrue(owner.manage_lost_projections('face'))
        self.assertTrue(manager.sketch_modifier.repair_lost)
        hover(6, 2)
        self.assertEqual(len(manager.sketch_modifier.preview_actors), 4)
        self.assertEqual(manager.history_edit_graph.to_data(), before)
        self.assertTrue(manager.stop_sketch_modifier())
        self.assertEqual(manager.history_edit_graph.to_data(), before)

        self.assertTrue(owner.manage_lost_projections('face'))
        hover(6, 2)
        manager._on_click()
        self.assertIsNone(manager.sketch_modifier)
        self.assertIn('repaired', messages[-1])
        self.assertAlmostEqual(manager.history_edit_graph.results[extrusion.id].center().X, 6.)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), before)
        self.assertFalse(manager.undo_solid())
        self.assertTrue(manager.redo_solid())
        self.assertFalse(manager.history_edit_graph.link_issues)
