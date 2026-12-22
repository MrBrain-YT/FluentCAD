"""Analytic sections, finite station geometry and stable pipe inputs."""
import math
import unittest

import build123d as cad

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sketch_pipe import build_pipe_on_edges, build_sketch_pipe, pipe_path, pipe_prefix
from UI.model.sketch_sweep import sweep_curves


class PipeGeometryTest(unittest.TestCase):
    def test_exact_area_and_uniform_hollow_wall_for_all_sections(self):
        line = cad.Edge.make_line((0., 0., 0.), (20., 0., 0.))
        for section, area, inner_area in (
            ('circular', math.pi * 4, math.pi * 1.6**2),
            ('square', 16., 3.2**2),
            ('triangular', math.sqrt(3) * 4, math.sqrt(3) * (4 - .8 * math.sqrt(3))**2 / 4),
        ):
            with self.subTest(section=section):
                solid = build_pipe_on_edges([line], section=section, size=4., percent=50.)
                hollow = build_pipe_on_edges([line], section=section, size=4., thickness=.4, percent=50.)
                self.assertAlmostEqual(solid.volume, area * 10, places=8)
                self.assertAlmostEqual(hollow.volume, (area - inner_area) * 10, places=8)
                self.assertFalse(hollow.is_inside((5., 0., 0.)))
                self.assertAlmostEqual(hollow.bounding_box().max.X, 10., places=8)

    def test_closed_sketch_circle_and_partial_open_ring_use_exact_area_and_length(self):
        plane = Feature.create('XY', 'datum_plane', {})
        sketch = Feature.create('Ring path', 'planar_sketch', {'points': {'c': [0., 0.]},
            'entities': [{'type': 'circle', 'center': 'c', 'radius': 'r'}]}, plane.id)
        graph = FeatureGraph([plane, sketch], {'r': '18'})
        path = [list(ref) for ref, _ in sweep_curves(graph.results)]
        self.assertEqual(len(path), 1)
        for percent in (100., 70.):
            for reverse in (False, True):
                shape = build_sketch_pipe(path, graph.results, size=2., thickness=.2,
                                         percent=percent, reverse=reverse)
                self.assertAlmostEqual(shape.volume, math.pi * .36 * math.tau * 18 * percent / 100, places=7)
                ports = [face for face in shape.faces() if face.geom_type == cad.GeomType.PLANE]
                self.assertEqual(len(ports), 0 if percent == 100. else 2)

    def test_overlapping_nonlocal_spans_are_refused(self):
        from UI.model.sketch_pipe import _require_path_clearance

        points = ((0., 0., 0.), (20., 0., 0.), (20., 14., 0.),
                  (0., .5, 0.), (-10., .5, 0.))
        edges = [cad.Edge.make_line(a, b) for a, b in zip(points, points[1:])]
        with self.assertRaisesRegex(ValueError, 'come too close'):
            _require_path_clearance(edges, 1., False)
        _require_path_clearance(edges, .1, False)

    def test_exact_partial_arc_from_both_ends_on_a_tilted_plane(self):
        arc = cad.Edge.make_circle(25., cad.Plane((3, -2, 5), (1, 1, 0), (1, -1, 2)), 5., 200.)
        for direction in (arc, arc.reversed()):
            with self.subTest(forward=direction.is_forward):
                trimmed, = pipe_prefix([direction], 61.)
                self.assertLess((trimmed.position_at(0) - direction.position_at(0)).length, 1.e-8)
                self.assertLess((trimmed.position_at(1) - direction.position_at(.61)).length, 1.e-8)
                hollow = build_pipe_on_edges([direction], size=4., thickness=.5, percent=61.)
                self.assertAlmostEqual(hollow.volume, math.pi * (4. - 2.25) * arc.length * .61, places=7)

    def test_elliptical_path_station_and_safe_hollow_section(self):
        from OCP.BRepGProp import BRepGProp
        from OCP.GProp import GProp_GProps
        from UI.model.plane_along_path import native_path_length

        plane = cad.Plane((3., -2., 4.), (1., 1., 0.), (1., -1., 2.))
        edge = cad.Edge.make_ellipse(24., 13., plane, 3., 263.)
        for direction in (edge, edge.reversed()):
            hollow = build_pipe_on_edges([direction], size=3, thickness=.5, percent=61., section_axis=plane.z_dir)
            volume = GProp_GProps()
            BRepGProp.VolumeProperties_s(hollow.wrapped, volume, 1.e-10)
            expected = math.pi * 1.25 * native_path_length(edge) * .61
            self.assertAlmostEqual(volume.Mass() / expected, 1., places=4)
            end, = pipe_prefix([direction], 61.)
            self.assertAlmostEqual(native_path_length(end), native_path_length(edge) * .61, places=7)
        with self.assertRaisesRegex(ValueError, 'tightest bend'):
            build_pipe_on_edges([edge], size=15.)

    def test_native_chain_prefix_spans_the_shared_tangent(self):
        line = cad.Edge.make_line((-10, 0, 0), (0, 0, 0))
        arc = cad.Edge.make_circle(10., cad.Plane((0, 10, 0)), -90., 0.)
        prefix = pipe_prefix([line, arc], 60.)
        length = (line.length + arc.length) * .6
        self.assertEqual(len(prefix), 2)
        self.assertAlmostEqual(sum(edge.length for edge in prefix), length, places=8)
        pipe = build_pipe_on_edges([line, arc], section='square', size=2.2, percent=60.)
        self.assertAlmostEqual(pipe.volume, 2.2**2 * length, places=7)

    def test_tangent_expansion_does_not_inherit_extra_geometry_after_review(self):
        from UI.model.sketch_pipe import pipe_tangent_expansion

        plane = Feature.create('XY', 'datum_plane', {})
        sketch = Feature.create('Native path', 'planar_sketch', {
            'points': {'a': [0., 0.], 'b': [2., 0.], 'c': [5., 0.],
                       'd': [8., 2.], 'e': [8., 0.]},
            'entities': [{'type': 'line', 'points': ['a', 'b', 'c']},
                         {'type': 'line', 'points': ['c', 'd']}],
        }, plane.id)
        graph = FeatureGraph([plane, sketch])
        paths = [list(ref) for ref, _ in sweep_curves(graph.results)]
        expanded = pipe_tangent_expansion([paths[0]], graph.results)
        self.assertEqual(expanded, paths[:2])
        reviewed = Feature.create('Pipe', 'pipe', {'path': expanded, 'size': 1.}, sketch.id)
        built = graph.inserting(2, [reviewed])
        from dataclasses import replace
        joined = replace(sketch, parameters={**sketch.parameters, 'entities': [
            *sketch.parameters['entities'], {'type': 'line', 'points': ['c', 'e']}]})
        rebuilt = built.replacing(joined)
        self.assertAlmostEqual(rebuilt.latest_solid.volume, math.pi * 1.25, places=8)
        self.assertEqual(rebuilt.feature_step(reviewed.id).parameters['path'], expanded)

    def test_bad_sections_and_tight_bends_do_not_produce_a_body(self):
        arc = cad.Edge.make_circle(4., cad.Plane.XY, 0., 90.)
        for kw, error in (
            ({'percent': False}, 'positive'), ({'percent': 101}, '100'), ({'size': math.nan}, 'finite'),
            ({'size': 3., 'thickness': 1.5}, 'open inner'), ({'section': 'other'}, 'Circular'),
            ({'size': 8.}, 'too large'),
        ):
            with self.subTest(kw=kw), self.assertRaisesRegex(ValueError, error):
                build_pipe_on_edges([arc], **kw)

    def test_named_path_follows_sketch_parameters_and_never_uses_missing_segment(self):
        plane = Feature.create('XY', 'datum_plane', {})
        sketch = Feature.create('Pipe path', 'planar_sketch', {
            'points': {'a': [0., 0.], 'b': ['length', 0.], 'c': ['length', 5.]},
            'entities': [{'type': 'line', 'points': ['a', 'b', 'c']}],
        }, plane.id)
        graph = FeatureGraph([plane, sketch], {'length': '20'})
        refs = [list(ref) for ref, _ in sweep_curves({sketch.id: graph.results[sketch.id]})]
        self.assertEqual(len(refs), 2)
        with self.assertRaisesRegex(ValueError, 'tangentially'):
            pipe_path(refs, graph.results)
        ref = refs[:1]
        first = build_sketch_pipe(ref, graph.results, size=2.)
        graph.set_parameters({'length': '25'})
        second = build_sketch_pipe(ref, graph.results, size=2.)
        self.assertAlmostEqual(second.volume / first.volume, 1.25, places=8)
        with self.assertRaisesRegex(ValueError, 'missing'):
            pipe_path([[sketch.id, 'absent']], graph.results)


def graph_with_stock():
    from UI.model.legacy_conversion import encode_body

    first = cad.Box(10., 8., 8., align=(cad.Align.MIN, cad.Align.CENTER, cad.Align.CENTER))
    second = first.translate((12., 0., 0.))
    stock = Feature.create('Stock', 'frozen_body', {'brep': encode_body(cad.Part([first, second]))})
    plane = Feature.create('XY', 'datum_plane', {})
    sketch = Feature.create('Pipe path', 'planar_sketch', {
        'points': {'a': [-2., 0.], 'b': ['length', 0.]},
        'entities': [{'type': 'line', 'points': ['a', 'b']}],
    }, plane.id)
    graph = FeatureGraph([stock, plane, sketch], {'length': '24', 'diameter': '4', 'fraction': '100'})
    path = [list(ref) for ref, _ in sweep_curves({sketch.id: graph.results[sketch.id]})]
    return graph, stock, sketch, path


class PipeHistoryTest(unittest.TestCase):
    def test_graph_pipe_keeps_exact_existing_bodies_and_stable_new_identity(self):
        from UI.model.feature_graph import feature_dependencies
        graph, stock, sketch, path = graph_with_stock()
        feature = Feature.create('Pipe', 'pipe', {'path': path, 'base_id': stock.id, 'size': 'diameter',
                                                   'percent': 'fraction', 'thickness': '.5'}, sketch.id)
        built = graph.inserting(3, [feature])
        actual = list(built.latest_solid.solids())
        self.assertEqual(len(actual), 3)
        self.assertEqual(feature_dependencies(feature), {stock.id, sketch.id})
        self.assertTrue(all(a.is_same(b) for a, b in zip(actual, graph.latest_solid.solids())))
        self.assertEqual(built.body_names[feature.id], (*graph.body_names[stock.id], f'body:{feature.id}'))
        self.assertAlmostEqual(actual[-1].volume, math.pi * 1.75 * 26, places=7)
        built.set_parameters({'length': '20', 'diameter': '4', 'fraction': '50'})
        self.assertAlmostEqual(built.latest_solid.solids()[-1].volume, math.pi * 1.75 * 11, places=7)
        self.assertIn(feature.id, built.with_suppression([sketch.id], True).blocked)

    def test_scoped_booleans_affect_only_reviewed_body(self):
        graph, stock, sketch, path = graph_with_stock()
        body, untouched = graph.latest_solid.solids()
        first, second = graph.body_names[stock.id]
        for op, volume in (('join', 640 + 16 * math.pi * 4),
                           ('cut', 640 - 10 * math.pi * 4), ('intersect', 10 * math.pi * 4)):
            with self.subTest(op=op):
                step = Feature.create('Pipe', 'pipe', {'path': path, 'base_id': stock.id, 'size': 4,
                     'operation': op, 'body_ids': [first]}, sketch.id)
                built = graph.inserting(3, [step])
                self.assertEqual(built.body_names[step.id], (first, second))
                changed, independent = built.latest_solid.solids()
                self.assertFalse(changed.is_same(body))
                self.assertTrue(independent.is_same(untouched))
                self.assertAlmostEqual(changed.volume, volume, places=7)

    def test_solid_edge_native_references_and_saved_reverse(self):
        from dataclasses import replace
        from UI.model.plane_along_path import path_plane_references
        from UI.model.sketch_pipe import pipe_input_edges

        graph, stock, _, _ = graph_with_stock()
        edge_index = next(i for i, edge in enumerate(graph.latest_solid.edges())
                          if math.isclose(edge.length, 10.))
        refs = path_plane_references(graph.latest_solid, stock.id, graph.body_names[stock.id], edge_index)
        self.assertEqual([x['kind'] for x in refs], ['edge', 'vertex'])
        args = {'solid_path': refs, 'base_id': stock.id, 'size': 4., 'percent': 50.}
        feature = Feature.create('Edge pipe', 'pipe', args, stock.id)
        built = graph.inserting(3, [feature])
        normal = built.latest_solid.solids()[-1]
        reversed_graph = built.replacing(replace(feature, parameters={**args, 'reverse': True}))
        rev = reversed_graph.latest_solid.solids()[-1]
        self.assertAlmostEqual(normal.volume, 20 * math.pi, places=8)
        self.assertAlmostEqual(rev.volume, normal.volume, places=8)
        self.assertAlmostEqual((normal.center() - rev.center()).length, 5., places=8)
        native = pipe_input_edges(args, built.results, built.body_names)[0]
        self.assertAlmostEqual(native.length, 10., places=8)
        self.assertIn(feature.id, built.with_suppression([stock.id], True).blocked)

    def test_snapshot_v45_and_edited_history_round_trip(self):
        from pathlib import Path
        import tempfile
        import zipfile
        import json
        from UI.model.snapshot import load_snapshot, save_snapshot

        graph, stock, sketch, path = graph_with_stock()
        step = Feature.create('Pipe', 'pipe', {'path': path, 'base_id': stock.id, 'size': 'diameter'}, sketch.id)
        built = graph.inserting(3, [step])
        with tempfile.TemporaryDirectory() as directory:
            filename = Path(directory) / 'pipe.fcad'
            save_snapshot(filename, built.latest_solid, [], [], feature_graph=built, graph_history={'undo': [graph.to_data()], 'redo': []})
            with zipfile.ZipFile(filename) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 45)
            _, _, _, loaded, history = load_snapshot(filename, include_feature_graph=True, include_graph_history=True)
            self.assertEqual(loaded.feature_step(step.id), step)
            self.assertEqual(len(history['undo']), 1)
            loaded.set_parameters({'length': '20', 'diameter': '6', 'fraction': '50'})
            self.assertAlmostEqual(loaded.latest_solid.solids()[-1].volume, math.pi * 9 * 22, places=7)


class PipeViewportTest(unittest.TestCase):
    def setUp(self):
        import test_rendered_measure as fixture_module

        fixture_module.RenderedMeasureTest.setUpClass()
        fixture = self.fixture = fixture_module.RenderedMeasureTest()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.addCleanup(fixture.close_active)
        self.layout, self.manager, self.plotter = fixture.layout, fixture.manager, fixture.native
        self.plotter.show(auto_close=False)
        self.graph, self.stock, self.sketch, self.path = graph_with_stock()
        self.manager.install_parametric_graph(self.graph, record=False)

    def test_native_canvas_pick_hollow_preview_cancel_creates_no_history(self):
        dialog = self.layout.open_pipe()
        self.assertIsNotNone(dialog)
        self.assertIs(self.manager.operation_scene_click.__self__, dialog)
        dialog.sketch.setCurrentIndex(dialog.sketch.findData(self.sketch.id))
        self.fixture.center = cad.Vector(-1.5, 0, 0)
        self.fixture.move((0, 0, 0))
        self.manager._on_click()
        self.assertEqual(dialog.path, [tuple(self.path[0])])
        dialog.hollow.setChecked(True)
        self.assertTrue(dialog.size.apply_input('diameter'))
        dialog.percent.setValue(50.)
        dialog.refresh()
        self.assertIsNotNone(dialog.preview, dialog.message.text())
        self.assertFalse(dialog.preview.GetPickable())
        self.assertAlmostEqual(dialog.result_shape.solids()[-1].volume, math.pi * 3 * 13, places=7)
        preview = dialog.preview
        dialog.reject()
        self.assertIs(self.manager.parametric_graph, self.graph)
        self.assertFalse(self.manager.graph_undo)
        self.assertNotIn(preview, self.plotter.actors.values())
        self.assertTrue(self.plotter.actors['main_part'].GetVisibility())

    def test_preview_off_keeps_path_and_applies_latest_size_after_field_clear(self):
        dialog = self.layout.open_pipe()
        dialog.sketch.setCurrentIndex(dialog.sketch.findData(self.sketch.id))
        dialog.use_chain.click()
        dialog.refresh()
        old_actor = dialog.preview
        references = tuple(dialog.path)
        self.assertIsNotNone(old_actor, dialog.message.text())
        dialog.show_preview.click()
        self.assertNotIn(old_actor, self.plotter.actors.values())
        self.assertIsNone(dialog.preview)
        self.assertTrue(dialog.ok.isEnabled())
        self.assertEqual(tuple(dialog.path), references)
        self.assertIs(self.manager.parametric_graph, self.graph)

        dialog.clear_path.click()
        self.assertFalse(dialog.path)
        self.assertEqual(dialog.sketch.currentData(), self.sketch.id)
        self.assertFalse(dialog.ok.isEnabled())
        self.assertFalse(dialog.clear_path.isEnabled())
        dialog.accept()
        self.assertIs(self.manager.parametric_graph, self.graph)
        dialog.use_chain.click()
        self.assertEqual(tuple(dialog.path), references)
        dialog.section.setCurrentIndex(dialog.section.findData('square'))
        dialog.percent.setValue(50.)
        dialog.size.setValue(2.)
        self.assertTrue(dialog.timer.isActive())
        dialog.accept()  # Flushes the pending quantity without producing an overlay.
        graph = self.manager.parametric_graph
        self.assertNotEqual(graph, self.graph)
        self.assertAlmostEqual(graph.latest_solid.solids()[-1].volume, 52., places=7)
        self.assertEqual(len(self.manager.graph_undo), 1)
        self.assertIsNone(dialog.preview)

    def test_timeline_edit_preserves_feature_and_undo_after_invalid_changes(self):
        dialog = self.layout.open_pipe()
        dialog.sketch.setCurrentIndex(dialog.sketch.findData(self.sketch.id))
        dialog.use_chain.click()
        dialog.section.setCurrentIndex(dialog.section.findData('square'))
        dialog.size.setValue(2.)
        dialog.accept()
        graph = self.manager.parametric_graph
        feature = graph.features[-1]
        self.assertEqual(feature.kind, 'pipe')
        self.assertAlmostEqual(graph.latest_solid.solids()[-1].volume, 104.0, places=7)
        self.layout.timeline_feature_editor(feature, graph)()
        edit = self.layout.active_operation_dialog
        edit.hollow.setChecked(True)
        edit.thickness.setValue(2.)
        edit.refresh()
        self.assertFalse(edit.ok.isEnabled())
        self.assertIsNone(edit.preview)
        edit.thickness.setValue(.5)
        edit.accept()
        current = self.manager.parametric_graph
        revised = current.features[-1]
        self.assertEqual(revised.id, feature.id)
        self.assertAlmostEqual(current.latest_solid.solids()[-1].volume, 78., places=7)
        self.assertTrue(self.manager.undo_solid())
        self.assertAlmostEqual(self.manager.current_part.solids()[-1].volume, 104., places=7)
        self.assertTrue(self.manager.redo_solid())
        self.assertAlmostEqual(self.manager.current_part.solids()[-1].volume, 78., places=7)

    def test_new_component_and_active_component_create_owned_pipe_without_stock_changes(self):
        from UI.model.component_graph import component_projection

        dialog = self.layout.open_pipe()
        dialog.sketch.setCurrentIndex(dialog.sketch.findData(self.sketch.id))
        dialog.use_chain.click()
        dialog.operation.setCurrentIndex(dialog.operation.findData('new_component'))
        dialog.component_name.setText('Water loop')
        dialog.size.setValue(2.)
        dialog.accept()
        graph = self.manager.parametric_graph
        self.assertEqual(len(self.manager.graph_undo), 1)
        self.assertEqual([feature.kind for feature in graph.features[-3:]], [
            'pipe', 'component_create', 'component_assign'])
        pipe, component, assignment = graph.features[-3:]
        components, owners = component_projection(graph)
        self.assertEqual(components[component.id].definition.name, 'Water loop')
        self.assertEqual(owners[f'body:{pipe.id}'], components[component.id].definition.identity)
        self.assertEqual(assignment.input_id, pipe.id)
        self.assertTrue(all(a.is_same(b) for a, b in zip(graph.latest_solid.solids(), self.graph.latest_solid.solids())))
        from unittest.mock import Mock
        occurrence = components[component.id].occurrence.identity
        self.layout.model_browser = Mock(hidden_bodies=set(), hidden_body_ids=set())
        self.assertTrue(self.layout.activate_component_context(occurrence))
        active = self.layout.open_pipe()
        self.assertIsNotNone(active)
        self.assertEqual([active.operation.itemData(i) for i in range(active.operation.count())],
                         ['new_body', 'join', 'cut', 'intersect'])
        self.assertEqual(active.component_target.currentData()['body'], f'body:{pipe.id}')
        active.sketch.setCurrentIndex(active.sketch.findData(self.sketch.id))
        active.use_chain.click()
        active.size.setValue(3.)
        active.operation.setCurrentIndex(active.operation.findData('cut'))
        active.sketch.setCurrentIndex(active.sketch.findData(self.sketch.id))
        active.use_chain.click()
        active.refresh()
        self.assertFalse(active.ok.isEnabled())
        self.assertIsNone(active.candidate)
        self.assertIn('owned by the active component', active.message.text())
        self.assertIs(self.manager.parametric_graph, graph)
        active.operation.setCurrentIndex(active.operation.findData('new_body'))
        active.sketch.setCurrentIndex(active.sketch.findData(self.sketch.id))
        active.use_chain.click()
        active.refresh()
        self.assertTrue(active.ok.isEnabled(), active.message.text())
        active.accept()
        second = self.manager.parametric_graph
        self.assertIsNot(second, graph)
        new_pipe = second.features[-2]
        _, owners = component_projection(second)
        self.assertEqual(owners[f'body:{new_pipe.id}'], components[component.id].definition.identity)
        self.assertEqual(self.manager.active_component_occurrence, occurrence)
        self.assertEqual(len(self.manager.graph_undo), 2)

    def test_distance_handle_moves_to_native_station_without_rebuilding_until_release(self):
        from unittest.mock import patch

        dialog = self.layout.open_pipe()
        dialog.sketch.setCurrentIndex(dialog.sketch.findData(self.sketch.id))
        dialog.use_chain.click()
        dialog.percent.setValue(20.)
        dialog.refresh()
        handle = dialog.distance_handle
        self.assertIsNotNone(handle.tip)
        handle.before = 20.
        renderer = self.plotter.renderer
        point = handle.stations.point(31.)
        renderer.SetWorldPoint(*point, 1)
        renderer.WorldToDisplay()
        x, y = renderer.GetDisplayPoint()[:2]
        with patch.object(self.graph, 'inserting', wraps=self.graph.inserting) as insert:
            handle._move(x, y)
            insert.assert_not_called()
            self.assertAlmostEqual(dialog.percent.value(), 31., places=4)
            self.assertIsNone(dialog.candidate)
            self.assertLess((handle.tip - point).length, 1.e-6)
            self.assertTrue(dialog.cancel_geometry_pick())
            insert.assert_called_once()
        self.assertAlmostEqual(dialog.percent.value(), 20., places=7)
        self.assertIsNotNone(dialog.candidate)
        dialog.reject()
        self.assertIs(self.manager.parametric_graph, self.graph)

    def test_solid_edge_mode_uses_viewport_pick_not_a_tessellated_curve(self):

        dialog = self.layout.open_pipe()
        self.assertIsNotNone(dialog)
        self.assertGreater(len(dialog.stock_edges), 0)
        dialog.path_mode.setCurrentIndex(dialog.path_mode.findData('solid'))
        edge_index, target = next((index, edge) for index, edge in dialog.stock_edges.items()
                                  if abs(edge.position_at(.5).X - 5) < 1.e-7 and edge.position_at(.5).Z > 0)
        self.fixture.center = target.position_at(.5)
        self.fixture.move((0, 0, 0))
        picker = self.manager._pick_actor(dialog.actors, tolerance=.006)
        self.assertIsNotNone(picker)
        self.assertEqual(dialog.actors[picker.GetActor()], edge_index)
        self.manager._on_click()
        dialog.size.setValue(2.)
        dialog.percent.setValue(40.)
        self.assertIsNotNone(dialog.solid_path)
        dialog.accept()
        actual = self.manager.parametric_graph
        feature = actual.features[-1]
        self.assertEqual(feature.input_id, self.stock.id)
        self.assertNotIn('path', feature.parameters)
        self.assertAlmostEqual(actual.latest_solid.solids()[-1].volume, math.pi * 4., places=8)
