from math import sqrt
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface

from UI.model.feature_graph import Feature, FeatureGraph, RebuildError
from UI.model.fillet_radius_law import arc_station_positions, radius_point_endpoints
from UI.model.geometry_references import make_reference
from UI.model.legacy_conversion import encode_body
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_operations import fillet_edge_groups
from test_sheet_base_flange import archive_version
from test_zz_circular_chamfer import top_rim


def at_top(shape):
    return next(i for i, edge in enumerate(shape.edges()) if edge.geom_type == cad.GeomType.CIRCLE
                and abs(edge.center().Z - 10.) < 1.e-7)


class CurvedFilletLawTest(unittest.TestCase):
    def test_positions_on_arc_not_chord_and_rigid_pose_keeps_the_start(self):
        stock = cad.Solid.make_cylinder(8, 10, angle=140)
        index = at_top(stock)
        p = (0., 25., 60., 100.)
        points = arc_station_positions(stock, index, *radius_point_endpoints(stock, index, circular=True), p)
        self.assertAlmostEqual(cad.Vector(*points[0][:2], 0.).get_angle(cad.Vector(*points[1][:2], 0.)),35.)
        for x, y, z in points:
            self.assertAlmostEqual(sqrt(x*x + y*y),8.)
            self.assertAlmostEqual(z,10.)
        pose = cad.Location((20, 8, 0), (0, 0, 182))
        moved = stock.moved(pose)
        index = at_top(moved)
        actual = arc_station_positions(moved, index, *radius_point_endpoints(moved, index, circular=True), p)
        for local, world in zip(points, actual):
            self.assertLess((cad.Vertex(*local).moved(pose).center() - cad.Vector(world)).length, 1.e-7)

    def test_native_arc_law_changes_the_blend_and_keeps_other_body(self):
        original = cad.Solid.make_cylinder(8, 10, angle=140)
        other = cad.Solid.make_box(2, 3, 4, cad.Plane((20, 0, 0)))
        stock = cad.Part([original, other])
        index = at_top(stock)
        values = lambda r: [((index,), .7, .9, ((42.,r),), False, True, True)]
        low, high = [fillet_edge_groups(stock,values(r)) for r in (.9,1.35)]
        self.assertGreater(low.volume,high.volume)
        self.assertTrue(high.solids()[1].is_same(other))
        closed = cad.Solid.make_cylinder(8,10)
        with self.assertRaisesRegex(ValueError,'open circular arc'):
            radius_point_endpoints(closed,at_top(closed),circular=True)

    def test_circle_chord_produces_exact_torus_on_external_and_internal_rims(self):
        for inside in (False, True):
            body = (cad.Box(16,16,12).cut(cad.Solid.make_cylinder(5,12,cad.Plane((0,0,-6))))
                    if inside else cad.Cylinder(5,12))
            index, _, _ = top_rim(body,5)
            result = fillet_edge_groups(body,[((index,),sqrt(2.),None,(),True,True,False,True)])
            face, = [f for f in result.faces() if f.geom_type == cad.GeomType.TORUS]
            torus = BRepAdaptor_Surface(face.wrapped,True).Torus()
            self.assertAlmostEqual(torus.MajorRadius(),6. if inside else 4.)
            self.assertAlmostEqual(torus.MinorRadius(),1.)
            self.assertAlmostEqual(torus.Location().Z(),5.)

    def test_explicit_modes_save_rebuild_and_reject_false_flags(self):
        cases = ((cad.Solid.make_cylinder(8,10,angle=140),at_top,
                  {'radius':.7,'end_radius':.9,'radius_points':[{'position_percent':42.,'radius':1.25}]},
                  'arc_radius_law',277),
                 (cad.Cylinder(5,12),lambda shape:top_rim(shape,5)[0],
                  {'chord_length':1.4},'circular_chord',278))
        for shape, locate, settings, flag, version in cases:
            stock = Feature.create('Stock','frozen_body',{'brep':encode_body(cad.Part(shape.solids()))})
            base = FeatureGraph([stock])
            original = base.results[stock.id]
            ref = make_reference(stock.id, original, 'edge', locate(original), base.body_names[stock.id], body_frame=True)
            group = dict(settings,edges=[ref],reviewed_edges=True)
            group[flag] = True
            action = Feature.create('Round','fillet',{'edge_groups':[group]},stock.id)
            graph = FeatureGraph([stock, action])
            with TemporaryDirectory() as root:
                file = Path(root)/'curved-law.fcad'
                save_snapshot(file,graph.latest_solid,[],[],feature_graph=graph)
                self.assertEqual(archive_version(file),version)
                loaded = load_snapshot(file,include_feature_graph=True)[-1]
                self.assertAlmostEqual(loaded.latest_solid.volume,graph.latest_solid.volume)
                before = loaded.to_data()
                with self.assertRaises(RebuildError):
                    loaded.edit(action.id,parameters={'edge_groups':[dict(group,**{flag:False})]})
                self.assertEqual(loaded.to_data(),before)
