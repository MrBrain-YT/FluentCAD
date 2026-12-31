"""Exercise the steps described in the first three project guides."""
from math import pi, radians
from pathlib import Path
import unittest

from UI.model.document_mesh_cut import cut_mesh_copy
from UI.model.document_mesh_reduce import reduce_mesh_copy
from UI.model.mesh_diagnostics import diagnose_mesh
from UI.model.snapshot import load_snapshot


LESSONS = Path(__file__).resolve().parents[1] / 'example' / 'Lessons'


class LessonGeometryTest(unittest.TestCase):
    def test_solid_resize_both_pads_and_all_five_through_holes(self):
        solid, _, _, graph = load_snapshot(LESSONS / '01-Solid.fcad', include_feature_graph=True)
        self.assertAlmostEqual(solid.volume, graph.latest_solid.volume)
        for plate, rise, bore, bolt in [(10, 16, 32, 10), (8, 12, 28, 9)]:
            graph.set_parameters(dict(plate=plate, rise=rise, bore=bore, fastener=bolt))
            self.assertFalse(graph.blocked)
            part = graph.latest_solid
            self.assertTrue(part.is_valid)
            self.assertEqual(len(part.solids()), 1)
            self.assertAlmostEqual(part.bounding_box().size.Z, plate + rise)
            base = 108 * 72 - (4 - pi) * 12**2 - pi * (bolt**2 + (bore / 2)**2)
            hub = pi * (24**2 - (bore / 2)**2)
            self.assertAlmostEqual(part.volume, base * plate + hub * rise, places=4)

    def test_revolved_surfaces_keep_the_same_section_angle(self):
        solid, _, _, graph = load_snapshot(LESSONS / '02-Surface.fcad', include_feature_graph=True)
        self.assertIsNone(solid)
        for neck, height, sweep in [(22, 45, 320), (18, 40, 280)]:
            graph.set_parameters(dict(neck=neck, height=height, sweep=sweep))
            self.assertFalse(graph.blocked)
            faces = [graph.results[f.id].face for f in graph.features[3:]]
            self.assertEqual(len(faces), 6)
            self.assertTrue(all(face.is_valid for face in faces))
            self.assertAlmostEqual(faces[0].area, radians(sweep) * (44**2 - 36**2) / 2)
            self.assertAlmostEqual(faces[3].area, radians(sweep) * neck * 14)
            self.assertAlmostEqual(faces[-1].bounding_box().max.Z, height + 20, places=5)

    def test_mesh_is_closed_after_reduction_and_filled_cut(self):
        body, = load_snapshot(LESSONS / '03-Mesh.fcad', include_meshes=True)[-1]
        geometry = body.geometry
        self.assertEqual(geometry.triangle_count, 5760)
        reduced = reduce_mesh_copy(geometry, 2880)
        self.assertEqual(reduced.triangle_count, 2880)
        sides = dict(cut_mesh_copy(geometry, 'XY', 10., fill=True))
        self.assertEqual(set(sides), {1, -1})
        for result in (geometry, reduced, *sides.values()):
            report = diagnose_mesh(result)
            self.assertEqual(report.boundary_edges + report.non_manifold_edges + report.inconsistent_edges, 0)
            self.assertEqual(report.duplicate_faces + report.degenerate_faces, 0)
        self.assertAlmostEqual(sides[1].points[:, 2].min(), 10.)
        self.assertAlmostEqual(sides[-1].points[:, 2].max(), 10.)
