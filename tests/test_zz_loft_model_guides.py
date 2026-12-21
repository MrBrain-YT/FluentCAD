"""Native rails and strict centerline stations through saved Loft profiles."""
import json
import math
from pathlib import Path
import tempfile
import unittest
from zipfile import ZipFile

import build123d as cad

from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.legacy_conversion import encode_body
from UI.model.loft_centerline import validate_model_centerline
from UI.model.loft_model_guides import (MODEL_GUIDES, build_model_guides, grow_model_guide,
                                      model_guide_reference)
from UI.model.snapshot import load_snapshot, save_snapshot


def circle_face(z, radius=5., x=0., hole=None):
    plane = cad.Plane.XY.offset(z)
    plane.origin += cad.Vector(x, 0, 0)
    return cad.Face(cad.Wire(cad.Edge.make_circle(radius, plane)),
                    [cad.Wire(cad.Edge.make_circle(hole, plane))] if hole else [])


def source_graph(*, centerline=False):
    if centerline:
        stock_shape = cad.Solid.make_box(2, 2, 10)
    else:
        stock_shape = cad.Solid.make_box(10, 2, 10, cad.Plane((-5, 0, 0)))
    stock = Feature.create('Guide solid', 'frozen_body', {'brep': encode_body(stock_shape)})
    features = [stock]
    sections = []
    for z in (0., 4., 10.):
        datum = Feature.create('Station', 'datum_plane', {'origin': [0, 0, z], 'normal': [0, 0, 1]})
        sketch = Feature.create('Round section', 'planar_sketch',
                                {'points': {'o': [0., 0.]},
                                 'entities': [{'type': 'circle', 'center': 'o', 'radius': 5.}]}, datum.id)
        features.extend((datum, sketch))
        sections.append({'sketch_id': sketch.id, 'profile_index': 0})
    graph = FeatureGraph(features)
    stock_shape = graph.results[stock.id]
    guides = []
    for x in ((0.,) if centerline else (-5., 5.)):
        edge = next(i for i, shape_edge in enumerate(stock_shape.edges())
                    if (shape_edge.center() - cad.Vector(x, 0., 5.)).length < 1.e-7)
        guides.append([model_guide_reference(stock.id, stock_shape, graph.body_names[stock.id], edge)])
    return graph, stock, sections, guides


class NativeRailReplayTest(unittest.TestCase):
    def test_graph_uses_two_exact_model_rails_and_respects_suppression(self):
        graph, stock, sections, guides = source_graph()
        loft = Feature.create('Loft with model rails', 'loft', {'sections': sections, MODEL_GUIDES: guides,
                                                              'base_id': stock.id})
        built = graph.inserting(len(graph.features), [loft])
        original, output = built.latest_solid.solids()
        self.assertTrue(original.is_same(graph.results[stock.id]))
        self.assertAlmostEqual(output.volume, math.pi * 25 * 10, places=5)
        for group in guides:
            rail, = build_model_guides([group], graph.results, graph.body_names)
            for fraction in (0., .14, .4, .77, 1.):
                vertex = cad.Vertex(*rail.position_at(fraction))
                self.assertLess(min(face.distance_to(vertex) for face in output.faces()), 1.e-6)
        self.assertIn(stock.id, feature_dependencies(loft))
        self.assertIn(loft.id, built.with_suppression([stock.id], True).blocked)

    def test_centerline_saved_archive_and_reversed_sections(self):
        graph, stock, sections, guides = source_graph(centerline=True)
        args = {'sections': list(reversed(sections)), 'guide_mode': 'centerline', MODEL_GUIDES: guides}
        loft = Feature.create('Model centerline', 'loft', args)
        built = graph.inserting(len(graph.features), [loft])
        self.assertAlmostEqual(built.latest_solid.volume, math.pi * 25 * 10, places=5)
        with tempfile.TemporaryDirectory() as root:
            file = Path(root) / 'centerline.fcad'
            save_snapshot(file, built.latest_solid, [], [], feature_graph=built)
            with ZipFile(file) as archive:
                manifest = json.loads(archive.read('manifest.json'))
                self.assertEqual(manifest['version'], 234)
            _, _, _, reopened = load_snapshot(file, include_feature_graph=True)
        self.assertEqual(reopened.features[-1], loft)
        self.assertAlmostEqual(reopened.latest_solid.volume, built.latest_solid.volume, places=6)
        self.assertIn(stock.id, feature_dependencies(loft))

    def test_native_payload_rejects_mixed_centerline_duplicate_and_late_sources(self):
        graph, stock, sections, guides = source_graph()
        options = {'sections': sections, MODEL_GUIDES: guides}
        for change, message in (
                ({'guide_mode': 'centerline'}, 'one model centerline'),
                ({MODEL_GUIDES: [guides[0], guides[0]]}, 'more than once'),
                ({MODEL_GUIDES: []}, 'one and 24'),
                ({MODEL_GUIDES: [[{**guides[0][0], 'body_frame': False}]]}, 'body-local'),
                ({MODEL_GUIDES: [[{**guides[0][0], 'body_id': 'not the body'}]]}, 'missing or ambiguous')):
            feature = Feature.create('Bad guide', 'loft', {**options, **change})
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                graph.inserting(len(graph.features), [feature])
        feature = Feature.create('Early guide', 'loft', options)
        with self.assertRaisesRegex(ValueError, 'later in the timeline'):
            FeatureGraph([*graph.features[1:], feature, stock])

    def test_body_local_guide_survives_rigid_placement(self):
        graph, stock, _, guides = source_graph()
        shape = graph.results[stock.id]
        pose = cad.Location((4., -3., 9.), (20., -15., 30.))
        originals = build_model_guides(guides, graph.results, graph.body_names)
        moved = build_model_guides(guides, {stock.id: shape.moved(pose)}, graph.body_names)
        for before, after in zip(originals, moved, strict=True):
            target = before.moved(pose)
            self.assertLess((target.center() - after.center()).length, 1.e-7)
            self.assertAlmostEqual(before.length, after.length, places=7)

    def test_tangent_edge_extension_retains_members_and_refuses_sharp_turn(self):
        bottom = cad.Face(cad.Wire.make_polygon(
            [(0, 0), (3, 0), (8, 0), (8, 4), (0, 4)]))
        shape = cad.Solid.extrude(bottom, (0, 0, 4))
        ids = {'f': ('stock',)}
        results = {'f': shape}
        def pick(point):
            return next(i for i, edge in enumerate(shape.edges()) if (edge.center() - cad.Vector(point)).length < 1e-7)
        seed = model_guide_reference('f', shape, ids['f'], pick((1.5, 0, 0)))
        group = grow_model_guide(seed, results, ids)
        self.assertEqual(len(group), 2)
        rail, = build_model_guides([group], results, ids)
        self.assertAlmostEqual(rail.length, 8., places=7)
        for t in (0., .1, .4, .7, 1.):
            self.assertLess(abs(rail.position_at(t).Y) + abs(rail.position_at(t).Z), 1.e-7)
        sharp = model_guide_reference('f', shape, ids['f'], pick((8, 2, 0)))
        neighbor = model_guide_reference('f', shape, ids['f'], pick((5.5, 0, 0)))
        with self.assertRaisesRegex(ValueError, 'tangentially'):
            build_model_guides([[neighbor, sharp]], results, ids)
        with self.assertRaisesRegex(ValueError, 'different Loft guide'):
            grow_model_guide(seed, results, ids, reserved={('f', pick((5.5, 0, 0)))})

    def test_archive_version_requires_native_model_guide_record(self):
        graph, _, sections, guides = source_graph()
        loft = Feature.create('Rail archive', 'loft', {'sections': sections, MODEL_GUIDES: guides})
        built = graph.inserting(len(graph.features), [loft])
        with tempfile.TemporaryDirectory() as directory:
            good, bad = (Path(directory) / name for name in ('good.fcad', 'old-label.fcad'))
            save_snapshot(good, built.latest_solid, [], [], feature_graph=built)
            with ZipFile(good) as original, ZipFile(bad, 'w') as archive:
                for name in original.namelist():
                    raw = original.read(name)
                    if name == 'manifest.json':
                        manifest = json.loads(raw)
                        manifest['version'] = 233
                        raw = json.dumps(manifest)
                    archive.writestr(name, raw)
            with self.assertRaisesRegex(ValueError, 'extended Loft archive version'):
                load_snapshot(bad, include_feature_graph=True)


class ModelCenterlineStationsTest(unittest.TestCase):
    def test_orientation_uses_plane_contacts_and_accepts_a_through_bore(self):
        sections = [circle_face(z, hole=1.) for z in (0, 4, 10)]
        line = cad.Edge.make_line((0., 0., 10.), (0., 0., 0.))
        path = validate_model_centerline(sections, line)
        self.assertAlmostEqual(path.position_at(0.).Z, 0.)
        self.assertAlmostEqual(path.position_at(1.).Z, 10.)

    def test_refuses_bad_order_rim_touch_outside_and_overshoot(self):
        sections = [circle_face(z) for z in (0, 3, 7, 10)]
        line = cad.Edge.make_line((0, 0, 0), (0, 0, 10))
        with self.assertRaisesRegex(ValueError, 'listed order'):
            validate_model_centerline([sections[i] for i in [0, 2, 1, 3]], line)
        for x, message in ((5., 'interior'), (6., 'inside')):
            line = cad.Edge.make_line((x, 0, 0), (x, 0, 10))
            with self.subTest(x=x), self.assertRaisesRegex(ValueError, message):
                validate_model_centerline(sections, line)
        line = cad.Edge.make_line((0, 0, -2), (0, 0, 10))
        with self.assertRaisesRegex(ValueError, 'start and end'):
            validate_model_centerline(sections, line)

    def test_refuses_an_oscillating_edge_with_several_plane_crossings(self):
        curve = cad.Edge.make_bezier((0, 0, 0), (1, 0, 22), (2, 0, -12), (3, 0, 10))
        with self.assertRaisesRegex(ValueError, 'once'):
            validate_model_centerline([circle_face(z) for z in (0, 5, 10)], curve)


class ModelRailViewportTest(unittest.TestCase):
    def test_model_picker_and_edit_removal_are_preview_only_until_accept(self):
        import pyvista as pv
        from PySide6 import QtCore, QtWidgets
        from unittest.mock import patch

        from UI.main.loft_dialog import LoftDialog
        from UI.model.ActionManager import ActionManager

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, stock, sections, groups = source_graph()
        plotter = pv.Plotter(off_screen=True, window_size=(600, 500))
        manager = ActionManager(plotter)
        dialogs = []
        try:
            manager.install_parametric_graph(graph, record=False)
            plotter.camera.position = (18., -25., 15.)
            plotter.camera.focal_point = (0., 0., 5.)
            plotter.camera.SetViewUp(0., 0., 1.)
            plotter.camera.parallel_scale = 10.
            plotter.enable_parallel_projection()
            plotter.show(auto_close=False)
            section_keys = [(selection['sketch_id'], 0) for selection in sections]
            with patch.object(manager, 'selected_sketch_operation_inputs', return_value=(section_keys, [])):
                dialog = LoftDialog(manager)
            dialogs.append(dialog)
            dialog.choose_guides.setChecked(True)
            self.assertFalse(dialog.model_guide_actors)
            dialog.guide_source.setCurrentIndex(dialog.guide_source.findData('model'))
            self.assertTrue(dialog.model_guide_actors)

            def pick(point, dialog):
                plotter.renderer.SetWorldPoint(*point, 1.)
                plotter.renderer.WorldToDisplay()
                x, y = plotter.renderer.GetDisplayPoint()[:2]
                plotter.iren.interactor.SetEventPosition(round(x), round(y))
                dialog.scene_click()

            for x in (-5., 5.):
                pick((x, 0., 5.), dialog)
            self.assertEqual(dialog.model_guides, groups)
            self.assertEqual(dialog.guide_selection.count(), 2)
            dialog.guide_selection.setCurrentIndex(0)
            picked = dialog.model_guide_keys[0][0]
            highlighted = next(actor for actor, key in dialog.model_guide_actors.items() if key == picked)
            self.assertAlmostEqual(highlighted.GetProperty().GetLineWidth(), 5.)
            self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
            self.assertIs(manager.parametric_graph, graph)
            candidate = dialog.candidate
            dialog.accept()
            self.assertIs(manager.parametric_graph, graph)
            self.assertFalse(dialog.model_guide_actors)
            manager.install_parametric_graph(candidate, record=False)
            edit = LoftDialog(manager, feature_id=candidate.features[-1].id)
            dialogs.append(edit)
            self.assertEqual(edit.model_guides, groups)
            edit.choose_guides.setChecked(True)
            edit.clear_guides.click()
            self.assertEqual(edit.model_guides, [])
            self.assertEqual(edit.sections, section_keys)
            self.assertFalse(edit.clear_guides.isEnabled())
            self.assertEqual(edit.guide_selection.count(), 0)
            for x in (-5., 5.):
                pick((x, 0., 5.), edit)
            self.assertEqual(edit.model_guides, groups)
            edit.guide_selection.setCurrentIndex(0)
            edit.remove_guide.click()
            self.assertEqual(edit.model_guides, groups[1:])
            self.assertEqual(edit.guide_selection.count(), 1)
            pick((5., 0., 5.), edit)
            self.assertFalse(edit.model_guides)
            pick((5., 0., 5.), edit)
            self.assertEqual(edit.model_guides, groups[1:])
            self.assertTrue(edit.ok.isEnabled(), edit.message.text())
            edit.reject()
            self.assertEqual(manager.parametric_graph.features[-1].parameters[MODEL_GUIDES], groups)
            self.assertFalse(edit.model_guide_actors)
        finally:
            for dialog in reversed(dialogs):
                dialog.close()
                dialog.deleteLater()
                QtCore.QCoreApplication.sendPostedEvents(dialog, QtCore.QEvent.DeferredDelete)
            plotter.close()
            app.processEvents()
