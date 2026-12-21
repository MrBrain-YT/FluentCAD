from math import radians, tan
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import build123d as cad

from UI.model.chamfer_operations import ChamferSpec, chamfer_groups, chamfer_reference_faces
from UI.model.circular_chamfer import CIRCULAR_CHAMFER
from UI.model.feature_graph import Feature, FeatureGraph, RebuildError
from UI.model.geometry_references import make_reference
from UI.model.snapshot import load_snapshot, save_snapshot
from test_sheet_base_flange import archive_version


def top_rim(shape, radius):
    options = chamfer_reference_faces(shape, circular=True)
    edge, = [i for i in options if shape.edges()[i].geom_type == cad.GeomType.CIRCLE
             and abs(shape.edges()[i].radius - radius) < 1.e-8 and shape.edges()[i].center().Z > 0.]
    cap, = (i for i in options[edge] if shape.faces()[i].geom_type == cad.GeomType.PLANE)
    wall, = (i for i in options[edge] if shape.faces()[i].geom_type == cad.GeomType.CYLINDER)
    return edge, cap, wall


class CircularChamferTest(unittest.TestCase):
    def assert_dimensions(self, output, *pairs):
        self.assertTrue(output.is_valid)
        circles = [e for e in output.edges() if e.geom_type == cad.GeomType.CIRCLE]
        for z, r in pairs:
            self.assertEqual(sum(abs(e.center().Z-z) < 1.e-6 and abs(e.radius-r) < 1.e-6 for e in circles), 1)

    def test_flipping_switches_actual_distances_not_the_witness(self):
        body = cad.Cylinder(5, 12)
        edge, cap, wall = top_rim(body, 5)
        for side, flip, dr, dz in ((cap, False, 1, 2), (wall, False, 2, 1), (cap, True, 2, 1)):
            out = chamfer_groups(body, [ChamferSpec(((edge,side),), 'two', 1, 2, flip=flip, circular=True)])
            self.assert_dimensions(out, (6,5-dr), (6-dz,5), (-6,5))

    def test_angle_from_hole_wall_uses_axial_primary_distance(self):
        body = cad.Box(16,16,12).cut(cad.Solid.make_cylinder(3,12,cad.Plane((0,0,-6))))
        edge, cap, wall = top_rim(body, 3)
        other = tan(radians(30))
        for side, dr, dz in ((wall,other,1), (cap,1,other)):
            out = chamfer_groups(body, [ChamferSpec(((edge,side),), 'angle', 1., angle=30., circular=True)])
            self.assert_dimensions(out, (6,3+dr), (6-dz,3), (-6,3))
        sector = cad.Solid.make_cylinder(5, 12, angle=130)
        self.assertFalse(any(sector.edges()[i].geom_type == cad.GeomType.CIRCLE
                             for i in chamfer_reference_faces(sector, circular=True)))

    def test_archive_version_with_body_local_reviewed_side(self):
        stock = Feature.create('Stock','primitive', {'type':'cylinder','dimensions':[5.,12.]})
        start = FeatureGraph([stock])
        body = start.results[stock.id]
        edge, cap, _ = top_rim(body, 5)
        ref = lambda kind, i: make_reference(stock.id, body, kind, i, start.body_names[stock.id], body_frame=True)
        group = {'mode':'two','distance':1.,'second_distance':2.,'reviewed_edges':True,
                 'picks':[{'edge':ref('edge',edge),'side':ref('face',cap)}]}
        with self.assertRaises(RebuildError):
            FeatureGraph([stock,Feature.create('Old chamfer','chamfer',{'edge_groups':[group]},stock.id)])
        group[CIRCULAR_CHAMFER] = True
        chamfer = Feature.create('Circular Chamfer','chamfer',{'edge_groups':[group]},stock.id)
        model = FeatureGraph([stock,chamfer])
        with TemporaryDirectory() as root:
            path = Path(root)/'circular-chamfer.fcad'
            save_snapshot(path, model.latest_solid, [], [], feature_graph=model)
            self.assertEqual(archive_version(path),276)
            opened = load_snapshot(path, include_feature_graph=True)[-1]
            self.assertAlmostEqual(opened.latest_solid.volume, model.latest_solid.volume)
