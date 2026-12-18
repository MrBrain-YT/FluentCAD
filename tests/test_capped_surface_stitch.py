"""Exact cylindrical/conical shells formed from their original face patches."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import build123d as cad

from test_planar_patch_surface import _brep
from test_revolve_surface import model, revolve
from test_sheet_base_flange import archive_version
from UI.model.capped_surface_stitch import CAPPED_ROTATIONAL_STITCH, stitch_capped_rotational_solid
from UI.model.closed_surface_stitch import CLOSED_STITCH_KIND
from UI.model.feature_graph import Feature, feature_dependencies
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import PATCH_KIND, SurfaceBody


class CappedSurfaceStitchTest(unittest.TestCase):
    def test_both_rotated_analytic_types_retain_topology_and_source_faces(self):
        for primitive in (cad.Cylinder(3, 7), cad.Cone(5, 2, 7)):
            with self.subTest(kind=type(primitive).__name__):
                body = primitive.moved(cad.Location((9, 4, -1), (15, 35, 20)))
                side = next(face for face in body.faces() if face.geom_type != cad.GeomType.PLANE)
                caps = [face for face in body.faces() if face.geom_type == cad.GeomType.PLANE]
                inputs = [SurfaceBody(-side), SurfaceBody(caps[1]), SurfaceBody(-caps[0])]
                originals = [_brep(surface.face) for surface in inputs]
                solid = stitch_capped_rotational_solid(inputs)
                self.assertTrue(solid.is_valid)
                self.assertAlmostEqual(solid.volume, body.volume)
                self.assertEqual((len(solid.faces()), len(solid.edges()), len(solid.vertices())), (3, 3, 2))
                self.assertEqual([_brep(surface.face) for surface in inputs], originals)

    def test_off_axis_and_repeated_caps_do_not_stitch(self):
        cylinder = cad.Cylinder(3, 7)
        side = next(face for face in cylinder.faces() if face.geom_type == cad.GeomType.CYLINDER)
        a, b = [face for face in cylinder.faces() if face.geom_type == cad.GeomType.PLANE]
        for caps in ((a, b.moved(cad.Pos(.001, 0., 0.))), (a, a)):
            with self.assertRaisesRegex(ValueError, 'different complete circular rim'):
                stitch_capped_rotational_solid([SurfaceBody(face) for face in (side, *caps)])

    def test_revolved_side_and_independent_patches_replay_after_reopen(self):
        graph, _, axis, sketch = model()
        side = revolve(graph, axis, sketch, 360., full=True)
        additions = [side]
        disk_sketches = []
        for y in (0., 4.):
            plane = Feature.create('Cap plane', 'datum_plane', {'origin': [0., y, 0.], 'normal': [0., 1., 0.],
                                                              'x_dir': [1., 0., 0.]})
            disk = Feature.create('Disk border', 'planar_sketch',
                                  {'points': {'C': [0., 0.]}, 'entities': [
                                      {'type': 'circle', 'center': 'C', 'radius': 3.}]}, plane.id)
            additions.extend((plane, disk))
            disk_sketches.append(disk)
        native = graph.inserting(len(graph.features), additions)
        caps = [Feature.create('End cap', PATCH_KIND, {'profile_key': native.results[disk.id].profile_keys[0]}, disk.id)
                for disk in disk_sketches]
        native = native.inserting(len(native.features), caps)
        step = Feature.create('Sealed side', CLOSED_STITCH_KIND, {'base_id': None,
                              'surface_ids': [cap.id for cap in caps], 'mode': CAPPED_ROTATIONAL_STITCH}, side.id)
        result = native.inserting(len(native.features), [step])
        self.assertEqual(feature_dependencies(step), {side.id, *(cap.id for cap in caps)})
        self.assertAlmostEqual(result.latest_solid.volume, 36. * math.pi)
        with TemporaryDirectory() as loc:
            path = Path(loc) / 'capped.fcad'
            save_snapshot(path, result.latest_solid, [], [], feature_graph=result)
            self.assertEqual(archive_version(path), 142)
            restored = load_snapshot(path, include_feature_graph=True)[-1]
            self.assertAlmostEqual(restored.latest_solid.volume, result.latest_solid.volume)
