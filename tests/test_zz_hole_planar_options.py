"""Finite trimmed-face Hole limits and formula-driven axial clearance."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import build123d as cad

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.geometry_references import make_reference
from UI.model.hole_operation import HOLE_BODY_SCOPE
from UI.model.hole_planar_limit import FINITE_HOLE_END, HOLE_END_CLEARANCE
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_operations import _build_holes

from test_sheet_base_flange import archive_version


def stock_face(stock):
    return max(stock.faces(), key=lambda face: face.center().Z)


class HolePlanarOptionsGeometryTest(unittest.TestCase):
    def test_trimmed_end_with_hole_rejects_missing_cap_but_legacy_plane_does_not(self):
        stock = cad.Box(20, 18, 20)
        plane = cad.Plane((0, 0, 4))
        outside = cad.Face.make_rect(14, 14, plane)
        inner = cad.Wire(cad.Edge.make_circle(2., plane))
        annulus = cad.Face(outside.outer_wire(), [inner])
        end = _build_holes(stock, stock_face(stock), 2., 8., target=annulus)
        self.assertFalse(end.is_inside((0, 0, 5.)))
        self.assertTrue(end.is_inside((0, 0, 3.9)))
        with self.assertRaisesRegex(ValueError, 'cover the entire end'):
            _build_holes(stock, stock_face(stock), 2., 8., target=annulus, finite_hole_end=True)
        valid = _build_holes(stock, stock_face(stock), 2., 8., offset_u=4., target=annulus,
                             finite_hole_end=True, hole_end_clearance=1.)
        self.assertFalse(valid.is_inside((-4., 0, 5.1)))
        self.assertTrue(valid.is_inside((-4., 0, 4.9)))

    def test_tilted_planar_clearance_is_axial_not_normal_to_target(self):
        stock = cad.Box(20, 18, 20)
        plane = cad.Plane((0, 0, 3), z_dir=(1, 0, 1))
        target = cad.Face.make_rect(20, 20, plane)
        result = _build_holes(stock, stock_face(stock), 2., 8., target=target,
                              finite_hole_end=True, hole_end_clearance=2.)
        self.assertFalse(result.is_inside((0., 0., 5.1)))
        self.assertTrue(result.is_inside((0., 0., 4.9)))
        self.assertFalse(result.is_inside((.7, 0., 4.35)))
        self.assertTrue(result.is_inside((-.7, 0., 5.65)))
        with self.assertRaisesRegex(ValueError, 'ahead of the entire|beyond the complete'):
            _build_holes(stock, stock_face(stock), 2., 8., target=target,
                         finite_hole_end=True, hole_end_clearance=7.)
        with self.assertRaisesRegex(ValueError, 'selected planar face'):
            _build_holes(stock, stock_face(stock), 2., 8., target=plane, finite_hole_end=True)

    def test_formula_saved_and_recomputes_before_selected_stop(self):
        box = Feature.create('Stock', 'primitive', {'type':'box', 'dimensions':[20, 20, 20]})
        stop = Feature.create('Planar stop', 'primitive', {
            'type':'box', 'dimensions':[12, 12, 2], 'position':[0, 0, 3], 'operation':'new_body',
        }, box.id)
        graph = FeatureGraph([box, stop], {'allowance':1.})
        part = graph.latest_solid
        names = graph.body_names[stop.id]
        src, target = [max(enumerate(body.faces()), key=lambda item: item[1].center().Z)[1]
                       for body in part.solids()]
        start_idx, target_idx = [next(i for i, face in enumerate(part.faces()) if face.is_same(want))
                                 for want in (src, target)]
        z = target.center().Z
        hole = Feature.create('Clearance to planar stop', 'hole', {
            'face':make_reference(stop.id, part, 'face', start_idx, names, body_frame=True),
            'depth_target':{'kind':'face', 'reference':make_reference(stop.id, part, 'face', target_idx, names,
                                                                     body_frame=True)},
            'diameter':2., 'depth':5., HOLE_BODY_SCOPE:[names[0]],
            FINITE_HOLE_END: True, HOLE_END_CLEARANCE: 'allowance',
        }, stop.id)
        result = graph.inserting(2, [hole])
        self.assertFalse(result.latest_solid.solids()[0].is_inside((0, 0, z+1.5)))
        with TemporaryDirectory() as root:
            archive = Path(root)/'hole-end.fcad'
            save_snapshot(archive, result.latest_solid, [], [], feature_graph=result)
            self.assertEqual(archive_version(archive), 272)
            reopened = load_snapshot(archive, include_feature_graph=True)[-1]
            reopened.set_parameters({'allowance':2.})
            self.assertTrue(reopened.latest_solid.solids()[0].is_inside((0, 0, z+1.5)))
            self.assertFalse(reopened.latest_solid.solids()[0].is_inside((0, 0, z+2.5)))


if __name__ == '__main__':
    unittest.main()
