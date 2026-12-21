"""Thread follows reviewed construction planes and rejects out-of-range spans."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

import build123d as cad

from UI.model.cosmetic_thread import document_thread_traces
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.geometry_references import make_reference
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.solid_details import thread_face, thread_span
from UI.model.thread_stations import THREAD_END_STATION, THREAD_START_STATION
from test_sheet_base_flange import archive_version
from test_zz_thread_face_sets import cylinder_indices


def fixture():
    stock = Feature.create('Stock', 'primitive', {'type':'cylinder', 'dimensions':[5., 16.]})
    first = Feature.create('Start plane', 'datum_plane', {'origin':[0, 0, 'start']})
    last = Feature.create('End plane', 'datum_plane', {'origin':[0, 0, 'stop']})
    graph = FeatureGraph([stock, first, last], {'start':2., 'stop':7.})
    part = graph.results[stock.id]
    index, = cylinder_indices(part)
    reference = make_reference(stock.id, part, 'face', index, graph.body_names[stock.id], body_frame=True)
    return SimpleNamespace(graph=graph, stock=stock, first=first, last=last, index=index, reference=reference)


class ThreadStationGeometryTest(unittest.TestCase):
    def test_native_and_reverse_with_offset_and_fixed_length(self):
        body = cad.Cylinder(5., 16.)
        face = body.faces()[cylinder_indices(body)[0]]
        a, b = cad.Plane((0, 0, -3)), cad.Plane((0, 0, 2))
        for reverse in (False, True):
            start, end = (b, a) if reverse else (a, b)
            _, point, *_, length = thread_span(face, 1.5, .25, .5, 3.,
                                               reverse=reverse, station_start=start, station_end=end)
            self.assertAlmostEqual(point.Z, 1.5 if reverse else -2.5)
            self.assertAlmostEqual(length, 3.)
            result = thread_face(body, face, 1.5, .25, .5, 3.,
                                 reverse=reverse, station_start=start, station_end=end)
            self.assertTrue(result.is_valid)
            self.assertLess(result.volume, body.volume)
            cut = [f.bounding_box() for f in result.faces() if f.geom_type == cad.GeomType.BSPLINE]
            self.assertTrue(cut)
            self.assertTrue(all(bounds.min.Z >= -3.00001 and bounds.max.Z <= 2.00001 for bounds in cut))

    def test_bad_limits_never_clamp_to_a_different_span(self):
        body = cad.Cylinder(5., 16.)
        face = body.faces()[cylinder_indices(body)[0]]
        for start, end, error in (
            (cad.Plane((0, 0, 0), z_dir=(1, 0, 1)), cad.Plane((0, 0, 6)), 'perpendicular'),
            (cad.Plane((0, 0, -15)), cad.Plane((0, 0, 5)), 'outside'),
            (cad.Plane((0, 0, 4)), cad.Plane((0, 0, -2)), 'before'),
        ):
            with self.assertRaisesRegex(ValueError, error):
                thread_span(face, 1.5, .25, station_start=start, station_end=end)


class ThreadStationArchiveTest(unittest.TestCase):
    def test_station_planes_rebuild_and_suppression_blocks_exact_reference(self):
        f = fixture()
        feature = Feature.create('Thread between planes', 'thread', {
            'faces':[{'kind':'face', 'reference':f.reference}], 'pitch':1.5, 'depth':.25, 'modeled':False,
            THREAD_START_STATION:{'kind':'plane', 'feature_id':f.first.id},
            THREAD_END_STATION:{'kind':'plane', 'feature_id':f.last.id},
        }, f.stock.id)
        self.assertEqual(feature_dependencies(feature), {f.stock.id, f.first.id, f.last.id})
        result = f.graph.inserting(3, [feature])
        with TemporaryDirectory() as root:
            archive = Path(root)/'thread-stations.fcad'
            save_snapshot(archive, result.latest_solid, [], [], feature_graph=result)
            self.assertEqual(archive_version(archive),274)
            reopened = load_snapshot(archive, include_feature_graph=True)[-1]
            reopened.set_parameters({'start':3., 'stop':8.})
            (_, _, runs), = list(document_thread_traces(reopened, reopened.latest_solid))
            self.assertAlmostEqual(runs[0][0][2], 3.)
            self.assertAlmostEqual(runs[-1][-1][2], 8.)
            suppressed = reopened.with_suppression([f.last.id], True)
            self.assertIn(feature.id, suppressed.blocked)
            self.assertFalse(list(document_thread_traces(suppressed, suppressed.latest_solid)))


if __name__ == '__main__':
    unittest.main()
