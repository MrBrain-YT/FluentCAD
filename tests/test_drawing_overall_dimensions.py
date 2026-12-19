"""Source specs for model-space measurements and paper-space dimension placement."""

from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree as ET
import unittest

import build123d as cad

from UI.model.drawing_base_view import DRAWING_BASE_VIEW_KIND
from UI.model.drawing_dimensions import (
    DRAWING_DIMENSIONS_KIND, check_overall_dimension_clearance, default_arc_leader, drawing_dimension_arcs,
    drawing_dimension_circles, rebuild_overall_dimensions,
)
from UI.model.drawing_projected_view import DRAWING_PROJECTED_VIEW_KIND
from UI.model.drawing_refresh import refreshed_drawing_results
from UI.model.drawing_svg import NS, drawing_svg
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.snapshot import load_snapshot, save_snapshot


def fixture():
    solid = Feature.create('Stock', 'primitive', {'type': 'box', 'dimensions': [44., 15., 26.]})
    model = FeatureGraph([solid])
    base = Feature.create('Front', DRAWING_BASE_VIEW_KIND,
                          {'body_id': model.body_names[solid.id][0], 'scale': '1:2', 'orientation': 'front'}, solid.id)
    dimensions = Feature.create('Model size', DRAWING_DIMENSIONS_KIND,
                                {'width': 'bottom', 'height': 'left', 'offset': 8.}, base.id)
    return solid, base, dimensions, model.inserting(1, [base, dimensions])


class DrawingOverallDimensionsTest(unittest.TestCase):
    def test_dimensions_rebuild_from_the_same_solid_and_survive_reopen(self):
        solid, base, dims, model = fixture()
        first = model.results[dims.id]
        width, height = first.items
        self.assertAlmostEqual(width.value_mm, 44.)
        self.assertAlmostEqual(height.value_mm, 26.)
        self.assertAlmostEqual(width.lines[2][1][0] - width.lines[2][0][0], 22.)
        self.assertEqual(width.caption, '44 mm')
        self.assertIs(model.latest_solid, model.results[solid.id])

        larger = model.replacing(replace(solid, parameters={**solid.parameters, 'dimensions': [56., 15., 38.]}))
        results = refreshed_drawing_results(larger)
        current = results[dims.id]
        self.assertIs(current.parent, results[base.id])
        self.assertAlmostEqual(current.items[0].value_mm, 56.)
        self.assertAlmostEqual(current.items[1].value_mm, 38.)
        sheet = ET.fromstring(drawing_svg(results[base.id], (), dimensions=current))
        self.assertEqual(sheet.find(".//s:g[@id='overall-bottom']/s:text", NS).text, '56 mm')
        self.assertEqual(sheet.find(".//s:g[@id='overall-left']", NS).attrib['data-model-mm'], '38')
        with TemporaryDirectory() as folder:
            snapshot = Path(folder) / 'drawing.fcad'
            save_snapshot(snapshot, larger.latest_solid, [], [], feature_graph=larger)
            reopened = load_snapshot(snapshot, include_feature_graph=True)[-1]
        self.assertEqual(reopened.results[dims.id].items, current.items)

    def test_overlap_must_be_resolved_and_parent_must_be_current(self):
        _solid, base, dims, model = fixture()
        below = Feature.create('Bottom', DRAWING_PROJECTED_VIEW_KIND,
                               {'placement': 'below', 'gap': 4.}, base.id)
        graph = model.inserting(len(model.features), [below])
        child = graph.results[below.id]
        annotation = graph.results[dims.id]
        with self.assertRaisesRegex(ValueError, 'overlaps'):
            check_overall_dimension_clearance(annotation, (child,))
        with self.assertRaisesRegex(ValueError, 'overlaps'):
            drawing_svg(graph.results[base.id], (child,), dimensions=annotation)
        moved = graph.replacing(replace(dims, parameters={**dims.parameters, 'width': 'top'}))
        parent = moved.results[base.id]
        drawing_svg(parent, (moved.results[below.id],), dimensions=moved.results[dims.id])

    def test_invalid_settings_fail_closed(self):
        _, base, dims, model = fixture()
        view = model.results[base.id]
        for changes in ({'height': 'bottom'}, {'offset': float('nan')}, {'offset': 10 ** 500},
                        {'width': 'none', 'height': 'none'}):
            with self.assertRaises(ValueError):
                rebuild_overall_dimensions(view, {**dims.parameters, **changes})


    def test_center_marks_are_exported_and_reload_as_associative_annotations(self):
        cylinder = Feature.create('Stock', 'primitive', {'type': 'cylinder', 'dimensions': [8., 10.]})
        graph = FeatureGraph([cylinder])
        base = Feature.create('Top', DRAWING_BASE_VIEW_KIND,
                              {'body_id': graph.body_names[cylinder.id][0], 'scale': '1:2', 'orientation': 'top'},
                              cylinder.id)
        params = {'width': 'none', 'height': 'none', 'offset': 8., 'center_marks': True}
        annotation = Feature.create('Centers', DRAWING_DIMENSIONS_KIND, params, base.id)
        model = graph.inserting(1, (base, annotation))
        marks = model.results[annotation.id]
        only, = marks.center_marks
        self.assertFalse(marks.items)
        self.assertEqual(only.lines, (((-2., 0.), (2., 0.)), ((0., -2.), (0., 2.))))
        sheet = ET.fromstring(drawing_svg(model.results[base.id], (), dimensions=marks))
        svg_mark = sheet.find(".//s:g[@id='drawing-center-marks']/s:g[@id='center-mark-1']", NS)
        self.assertEqual(len(svg_mark.findall('s:path', NS)), 2)
        with TemporaryDirectory() as folder:
            snapshot = Path(folder) / 'centers.fcad'
            save_snapshot(snapshot, model.latest_solid, [], [], feature_graph=model)
            from zipfile import ZipFile
            import json

            with ZipFile(snapshot) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 166)
            loaded = load_snapshot(snapshot, include_feature_graph=True)[-1]
        self.assertEqual(loaded.results[annotation.id].center_marks, marks.center_marks)
        self.assertIs(loaded.results[annotation.id].parent, loaded.results[base.id])

    def test_concentric_circles_get_one_mark_and_diameter_does_not_duplicate_it(self):
        _, base, _, model = fixture()
        view = model.results[base.id]
        first, second = cad.Edge.make_circle(3.), cad.Edge.make_circle(6.)
        synthetic = replace(view, visible=(first, second), bounds=(-6., 6., -6., 6.))
        params = {'width': 'none', 'height': 'none', 'offset': 8., 'center_marks': True}
        self.assertEqual(len(rebuild_overall_dimensions(synthetic, params).center_marks), 1)
        self.assertFalse(drawing_dimension_circles(synthetic))
        simple = replace(synthetic, visible=(first,))
        circular = {'center': [0., 0.], 'orientation': simple.orientation, 'kind': 'diameter', 'angle': 35.}
        output = rebuild_overall_dimensions(simple, {**params, 'circular': circular})
        self.assertEqual(len(output.items), 1)
        self.assertFalse(output.center_marks)
        with self.assertRaisesRegex(ValueError, 'no visible full circles'):
            rebuild_overall_dimensions(view, params)

    def test_exact_circular_dimension_tracks_radius_and_rejects_displaced_target(self):
        blank = Feature.create('Ring stock', 'primitive', {'type': 'cylinder', 'dimensions': [5., 10.]})
        original = FeatureGraph([blank])
        base = Feature.create('Top', DRAWING_BASE_VIEW_KIND, {
            'body_id': original.body_names[blank.id][0], 'scale': '2:1', 'orientation': 'top',
        }, blank.id)
        graph = original.inserting(1, (base,))
        (center, radius), = drawing_dimension_circles(graph.results[base.id])
        self.assertAlmostEqual(radius, 5.)
        dim = Feature.create('Diameter', DRAWING_DIMENSIONS_KIND, {
            'width': 'none', 'height': 'none', 'offset': 8.,
            'circular': {'center': list(center), 'orientation': 'top', 'kind': 'diameter', 'angle': 0.},
        }, base.id)
        first = graph.inserting(2, (dim,))
        mark, = first.results[dim.id].items
        self.assertEqual(mark.caption, '⌀10 mm')
        p, q = mark.lines[0]
        self.assertAlmostEqual(q[0] - p[0], 20.)
        bigger = first.replacing(replace(blank, parameters={**blank.parameters, 'dimensions': [7., 10.]}))
        projected = refreshed_drawing_results(bigger)
        self.assertEqual(projected[dim.id].items[0].value_mm, 14.)
        picture = ET.fromstring(drawing_svg(projected[base.id], (), dimensions=projected[dim.id]))
        self.assertEqual(picture.find(".//s:g[@id='overall-diameter']/s:text", NS).text, '⌀14 mm')
        with TemporaryDirectory() as folder:
            snapshot = Path(folder) / 'diameter.fcad'
            save_snapshot(snapshot, bigger.latest_solid, [], [], feature_graph=bigger)
            loaded = load_snapshot(snapshot, include_feature_graph=True)[-1]
            self.assertEqual(loaded.results[dim.id].items, projected[dim.id].items)
        moved = graph.replacing(replace(blank, parameters={**blank.parameters, 'position': [1., 0., 0.]}))
        with self.assertRaisesRegex(ValueError, 'moved, disappeared'):
            rebuild_overall_dimensions(moved.results[base.id], dim.parameters)
        args = {**dim.parameters, 'circular': {**dim.parameters['circular'], 'kind': 'radius'}}
        self.assertEqual(rebuild_overall_dimensions(graph.results[base.id], args).items[0].caption, 'R5 mm')


    def test_visible_arc_radius_tracks_revised_radius_but_not_retrimmed_arc(self):
        _, base, _, model = fixture()
        original = model.results[base.id]
        def arc(radius, start=-45., end=40.):
            return cad.Edge.make_circle(radius, start_angle=start, end_angle=end)
        view = replace(original, visible=(arc(7.),), bounds=(-10., 10., -10., 10.))
        ((center, start, span), radius), = drawing_dimension_arcs(view)
        self.assertAlmostEqual(radius, 7.)
        self.assertAlmostEqual(span, 85.)
        self.assertEqual(drawing_dimension_circles(view), ())
        args = {'width': 'none', 'height': 'none', 'offset': 8., 'arc': {
            'center': list(center), 'start': start, 'span': span, 'orientation': original.orientation,
            'angle': default_arc_leader((center, start, span)),
        }}
        dimensions = rebuild_overall_dimensions(view, args)
        mark, = dimensions.items
        self.assertEqual(mark.caption, 'R7 mm')
        new_radius = replace(view, visible=(arc(11.),))
        revised = rebuild_overall_dimensions(new_radius, args)
        self.assertEqual(revised.items[0].value_mm, 11.)
        root = ET.fromstring(drawing_svg(new_radius, (), dimensions=revised))
        self.assertEqual(root.find(".//s:g[@id='overall-radius']/s:text", NS).text, 'R11 mm')
        for bad_view in (replace(view, visible=(arc(7., -30., 40.),)),
                         replace(view, visible=(arc(7.), arc(11.))),
                         replace(view, visible=(), hidden=view.visible)):
            with self.assertRaisesRegex(ValueError, 'saved arc moved, disappeared, or became ambiguous'):
                rebuild_overall_dimensions(bad_view, args)
        with self.assertRaisesRegex(ValueError, 'must meet the visible arc'):
            rebuild_overall_dimensions(view, {**args, 'arc': {**args['arc'], 'angle': 90.}})
