"""Directed trim witness resolution and row feedback without modifying the graph."""
from types import SimpleNamespace
from unittest import TestCase

import build123d as cad
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.project_to_surface import make_face_pair_intersection
from UI.model.sketch_surface_projection_session import SketchSurfaceProjectionSession
from UI.model.tracked_generic_trim_sections import TRACKED_GENERIC_TRIM, resolve_tracked_trim_preview
from test_tracked_generic_trim_sections import frozen, operands_for, solids


def fixture():
    cylinder, plate = (frozen(name, body) for name, body in zip(('Цилиндр', 'Пластина'), solids(), strict=True))
    plane = Feature.create('Плоскость эскиза', 'datum_plane', {})
    sketch = Feature.create('Три ветви', 'planar_sketch', {'entities': []}, plane.id)
    return FeatureGraph([cylinder, plate, plane, sketch]), cylinder, plate, sketch


def inputs(graph, cylinder, plate):
    operands = operands_for(graph, (cylinder.id, plate.id))
    args = []
    for operand in operands:
        index = next(i for i, face in enumerate(operand.body.faces()) if face.is_same(operand.face))
        args.extend((operand.reference['feature_id'], operand.body, operand.body_names, index))
    return args


class Actor:
    def GetProperty(self):
        return self

    def SetOpacity(self, opacity):
        self.opacity = opacity

    def SetLineWidth(self, width):
        self.width = width


class Witness:
    def __init__(self):
        self.actors = ()

    def clear(self):
        self.actors = ()

    def show(self, ends):
        self.actors = ends


class TrackedGenericTrimReviewTest(TestCase):
    def test_hover_only_emphasizes_and_selection_marks_exact_start_end_then_stale_clears(self):
        graph, first, second, sketch = fixture()
        link, geometry = make_face_pair_intersection(*inputs(graph, first, second))
        self.assertEqual(link['direction_mode'], TRACKED_GENERIC_TRIM)
        before = graph.to_data()
        calls = []
        session = object.__new__(SketchSurfaceProjectionSession)
        session.manager = SimpleNamespace(history_edit_graph=graph, history_edit_id=sketch.id,
                                          plotter=SimpleNamespace(render=lambda: calls.append('render')))
        session.edit_context = (graph, sketch.id)
        session.section_actors = {f'branch{i}': (Actor(),) for i in range(1, 4)}
        session.section_piece_actors = {}
        session.axial_rim_candidates, session.axial_rim_actors = {}, []
        session.tracked_trim_candidates = {f'branch{i}': (link, i, geometry) for i in range(1, 4)}
        session.spline_endpoint_candidates = session.two_window_candidates = session.plate_section_candidates = {}
        session.spline_endpoint_witness, session.plate_section_witness, session.two_window_witness = (Witness() for _ in range(3))
        session.highlighted_section = session.hovered_trim_section = None
        a, b, _ = session.section_actors.values()
        session.hover_trim_section('branch1')
        self.assertEqual((a[0].opacity, b[0].opacity), (.72, .24))
        self.assertFalse(session.spline_endpoint_witness.actors)
        session.highlight_section('branch2')
        self.assertEqual((a[0].opacity, b[0].opacity), (.72, 1.))
        ends = session.spline_endpoint_witness.actors
        self.assertEqual(len(ends), 2)
        for t, (point, (donor,)) in enumerate(ends):
            self.assertLess((point - geometry.edges[1][1].position_at(t)).length, 1.e-7)
            self.assertLess(donor.distance_to(cad.Vertex(*point)), 1.e-7)
        session.hover_trim_section(None)
        self.assertEqual((a[0].opacity, b[0].opacity), (.24, 1.))
        self.assertEqual(session.spline_endpoint_witness.actors, ends)
        session.manager.history_edit_id = 'stale'
        session.highlight_section('branch2')
        self.assertFalse(session.spline_endpoint_witness.actors)
        self.assertTrue(calls)
        self.assertEqual(graph.to_data(), before)

    def test_wrong_equal_length_edge_does_not_get_an_original_preview_marker(self):
        from UI.model.sketch_links import LinkedSketchGeometry

        graph, first, second, _ = fixture()
        link, geometry = make_face_pair_intersection(*inputs(graph, first, second))
        edges = list(geometry.edges)
        index = next(i for i, (_, edge) in enumerate(edges) if abs(edge.length - 3.) < 1.e-6)
        name, candidate = edges[index]
        edges[index] = (name, candidate.moved(cad.Pos(-4., 0., 0.)))
        wrong = LinkedSketchGeometry(tuple(edges), (), spatial=True)
        with self.assertRaises(ValueError):
            resolve_tracked_trim_preview(graph, link, index + 1, wrong)
