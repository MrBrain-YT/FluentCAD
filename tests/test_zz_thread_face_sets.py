"""Thread groups are one history step, not a broadcast cut."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import build123d as cad

from UI.model.cosmetic_thread import document_thread_traces
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.geometry_references import make_reference
from UI.model.legacy_conversion import encode_body
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.thread_face_sets import THREAD_FACE_SET, apply_thread_face_set, common_thread_cylinders
from test_sheet_base_flange import archive_version


def cylinder_indices(shape):
    return [i for i, face in enumerate(shape.faces()) if face.geom_type == cad.GeomType.CYLINDER]


def rods():
    return cad.Part([cad.Solid.make_cylinder(4., 10.),
                     cad.Solid.make_cylinder(4., 9.).translate((12., 0., 0.)),
                     cad.Solid.make_box(4., 4., 3.).translate((23., 0., 0.))])


def fixture():
    base = Feature.create('Three separate parts', 'frozen_body', {'brep': encode_body(rods())})
    graph = FeatureGraph([base], {'half':3.})
    return graph, base


class ThreadSetGeometryTest(unittest.TestCase):
    def test_modeled_set_cuts_each_reviewed_body_once_and_preserves_neighbors(self):
        shape = rods()
        result = apply_thread_face_set(shape, cylinder_indices(shape), 1.5, .25, .6, 3., False, True)
        before, after = list(shape.solids()), list(result.solids())
        self.assertEqual(len(after), 3)
        self.assertTrue(after[2].is_same(before[2]))
        for old, new in zip(before[:2], after[:2], strict=True):
            self.assertTrue(new.is_valid)
            self.assertGreater(old.volume - new.volume, .1)
            self.assertTrue(any(face.geom_type == cad.GeomType.BSPLINE for face in new.faces()))

    def test_heterogeneous_selections_and_impossible_lengths_fail_closed(self):
        shape = rods()
        indices = cylinder_indices(shape)
        with self.assertRaisesRegex(ValueError, 'exceed the cylindrical face'):
            apply_thread_face_set(shape, indices, 1.5, .3, 1., 8.5, True, False)
        with self.assertRaisesRegex(ValueError, '200 turns in total'):
            apply_thread_face_set(shape, indices, .06, .01, 0., 8., False, False)
        with self.assertRaisesRegex(ValueError, 'distinct'):
            common_thread_cylinders(shape, [indices[0], indices[0]])
        mixed = cad.Part([cad.Solid.make_cylinder(4., 10), cad.Solid.make_cylinder(3., 10).translate((10, 0, 0))])
        with self.assertRaisesRegex(ValueError, 'same diameter'):
            common_thread_cylinders(mixed, cylinder_indices(mixed))
        clipped = cad.Solid.make_cylinder(4., 8).split(cad.Plane.YZ, keep=cad.Keep.BOTTOM)
        with self.assertRaisesRegex(ValueError, 'complete cylindrical'):
            common_thread_cylinders(clipped, cylinder_indices(clipped))
        bored = cad.Box(20, 14, 7)
        for x in (-5, 5):
            bored = bored.cut(cad.Cylinder(2., 10).translate((x, 0, 0)))
        indices = cylinder_indices(bored)
        self.assertEqual(len(common_thread_cylinders(bored, indices)), 2)
        threaded = apply_thread_face_set(bored, indices, 1.5, .2, .6, 3., False, True)
        self.assertEqual(len(threaded.solids()), 1)
        self.assertGreater(bored.volume - threaded.volume, .1)
        self.assertTrue(any(face.geom_type == cad.GeomType.BSPLINE and face.center().X < 0
                            for face in threaded.faces()))
        self.assertTrue(any(face.geom_type == cad.GeomType.BSPLINE and face.center().X > 0
                            for face in threaded.faces()))

    def test_close_same_body_zones_are_refused_before_cutting(self):
        bored = cad.Box(20, 12, 8)
        for x in (-2.1, 2.1):
            bored = bored.cut(cad.Cylinder(2., 12).translate((x, 0, 0)))
        with self.assertRaisesRegex(ValueError, 'zones.*not overlap'):
            apply_thread_face_set(bored, cylinder_indices(bored), 1.5, .3, .5, 3., False, True)


class ThreadSetArchiveTest(unittest.TestCase):
    def test_cosmetic_archive_renders_separate_owner_traces_and_suppresses_together(self):
        graph, base = fixture()
        shape = graph.latest_solid
        indices = cylinder_indices(shape)
        names = graph.body_names[base.id]
        feature = Feature.create('Common cosmetic threads', 'thread', {
            THREAD_FACE_SET: True, 'pitch':1.5, 'depth':.25, 'offset':.5, 'length':'half', 'modeled':False,
            'faces':[{'kind':'face', 'reference':make_reference(base.id, shape, 'face', i, names, body_frame=True)}
                     for i in indices],
        }, base.id)
        result = graph.inserting(1, [feature])
        self.assertIs(result.latest_solid, result.results[base.id])
        traces = list(document_thread_traces(result, result.latest_solid))
        self.assertEqual({owner for _, owner, _ in traces}, {0, 1})
        self.assertEqual(len({ident for ident, _, _ in traces}), 2)
        with TemporaryDirectory() as directory:
            path = Path(directory)/'set.fcad'
            save_snapshot(path, result.latest_solid, [], [], feature_graph=result)
            self.assertEqual(archive_version(path), 273)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
            reopened.set_parameters({'half':4.})
            traces = list(document_thread_traces(reopened, reopened.latest_solid))
            self.assertEqual(len(traces), 2)
            for _, _, lines in traces:
                self.assertAlmostEqual(abs(lines[-1][-1][2] - lines[0][0][2]), 4.)
            suppressed = reopened.with_suppression([feature.id], True)
            self.assertEqual(list(document_thread_traces(suppressed, suppressed.latest_solid)), [])


if __name__ == '__main__':
    unittest.main()
