"""Direct histories must work without Fusion, a replay script or a reference document."""

from pathlib import Path
import subprocess
from struct import pack, pack_into
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import build123d as cad

from UI.model import f3d_timeline
from UI.model.f3d_history_writer import export_history_f3d
from UI.model.f3d_relations import add_relations, _RELATION
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.fusion_f3d import _executable


def _graph(h, z=0, width=17):
    plane = Feature.create('Плоскость', 'datum_plane', {'normal': [0, 0, 1], 'origin': [0, 0, z]})
    sketch = Feature.create('Sketch', 'rectangle_sketch', {'width': width, 'height': 9}, plane.id)
    features = [plane, sketch]
    if h:
        features.append(Feature.create('Толщина', 'extrude', {'distance': h}, sketch.id))
    return FeatureGraph(features)


class DirectHistoryTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / 'История.f3d'

    def write(self, graph, **kwargs):
        run = subprocess.run

        def only_local_codec(args, **options):
            self.assertEqual(Path(args[0]), _executable())
            self.assertEqual(args[1], 'convert')
            self.assertFalse(options.get('shell'))
            return run(args, **options)

        with patch('subprocess.run', side_effect=only_local_codec):
            return export_history_f3d(graph.latest_solid, self.path, graph=graph, **kwargs)

    def test_native_plane_sketch_and_both_extrusion_directions(self):
        for h, z in ((0, 0), (1.375, -4), (-6.25, 3.125)):
            with self.subTest(h=h):
                graph = _graph(h, z)
                result = self.write(graph)
                self.assertEqual(list(self.path.parent.iterdir()), [result])
                self.assertEqual(f3d_timeline.verify_timeline(
                    result, ['datum_plane', 'planar_sketch', 'extrude'][:len(graph.features)]),
                    [f.name for f in graph.features])
                with ZipFile(result) as data:
                    self.assertIsNone(data.testzip())
                    self.assertFalse(any(name.endswith(('.py', '.json', '.fcad')) for name in data.namelist()))
                    if h:
                        stream = data.read(f3d_timeline._SEGMENT+'BulkStream.dat')
                        self.assertIn(pack('<d', h/10), stream)
                        self.assertIn(pack('<d', z/10), stream)

    def test_changed_width_updates_profile_and_brep(self):
        for width in (13.5, 28.125):
            with ZipFile(self.write(_graph(4, width=width))) as data:
                corner = pack('<d', width/20)
                self.assertIn(corner, data.read(f3d_timeline._SEGMENT+'BulkStream.dat'))
                for suffix in ('.smb', '.smbh'):
                    blob, = [name for name in data.namelist() if name.endswith(suffix)]
                    self.assertIn(corner, data.read(blob))

    def test_stale_graph_and_broken_archive_do_not_replace_destination(self):
        graph = _graph(3)
        self.path.write_bytes(b'old')

        def changed():
            raise ValueError('source changed')

        with self.assertRaisesRegex(ValueError, 'source changed'):
            self.write(graph, verify_source=changed)
        with patch.object(f3d_timeline, 'verify_timeline', return_value=['wrong']), self.assertRaises(ValueError):
            self.write(graph)
        with self.assertRaises(ValueError):
            export_history_f3d(cad.Box(1, 2, 3), self.path, graph=graph)
        self.assertEqual(self.path.read_bytes(), b'old')
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_unsupported_operation_never_falls_back_to_flattened_body(self):
        sphere = Feature.create('Sphere', 'primitive', {'type': 'sphere', 'dimensions': [3]})
        with self.assertRaises(ValueError):
            self.write(FeatureGraph([sphere]))
        self.assertFalse(self.path.exists())

    def test_constraint_index_and_multiple_sketch_containers(self):
        from test_f3d_timeline import _streams, _META, _BULK, _ref, _text
        primary = {1: (_RELATION, b'previous'),
                   2: ('Container', bytes(85) + pack('<I', 1) + _ref(1) + b'end'),
                   3: ('Line', b'a'), 4: ('Line', b'b'),
                   5: ('Container', bytes(89) + b'end')}
        with patch.dict(f3d_timeline._VERSIONS, {_RELATION: 3}):
            streams = _streams(primary, {3: ('Data', b'link')})
        meta = bytearray(streams[_META])
        pack_into('<II', meta, len(_text('FusionDesignSegmentType')) + 8, 1234, 8)
        pack_into('<Q', meta, len(meta)-16, 6)
        requests = [(2, 'perpendicular', (4, 3)), (5, 'vertical', (4,))]
        meta, bulk = add_relations(meta, streams[_BULK], requests)
        rows, _ = f3d_timeline._records(meta, bulk)
        self.assertEqual(rows[3, True][1], b'link')
        self.assertEqual(rows[2, False][1][85:], pack('<I', 2) + _ref(1) + _ref(6) + b'end')
        self.assertEqual(rows[5, False][1][85:], pack('<I', 1) + _ref(7) + b'end')
        self.assertIn(_ref(2) + pack('<QI', 32, 2) + _ref(4) + _ref(3), rows[6, False][1])
        self.assertIn(_ref(5) + pack('<QI', 128, 1) + _ref(4), rows[7, False][1])
