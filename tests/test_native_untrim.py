"""Exact native untrim on planar and curved faces without modifying source topology."""
from copy import deepcopy
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import build123d as cad
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.gp import gp_Ax3, gp_Cylinder, gp_Dir, gp_Pnt

from test_planar_patch_surface import _brep
from test_sheet_base_flange import archive_version
from test_trim_surface import model
from UI.model.feature_graph import Feature
from UI.model.native_untrim import NATIVE_UNTRIM, native_untrim_choices, untrim_native_loop
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.solid_surface_trim import trim_surface_with_solid
from UI.model.surface_body import SurfaceBody, UNTRIM_KIND


class NativeUntrimTest(unittest.TestCase):
    def test_curved_face_regains_one_region_and_keeps_other_hole_and_topology(self):
        cylinder = gp_Cylinder(gp_Ax3(gp_Pnt(), gp_Dir(0., 0., 1.), gp_Dir(1., 0., 0.)), 4.)
        base = SurfaceBody(cad.Face(BRepBuilderAPI_MakeFace(cylinder, .2, 1.3, 0., 5.).Face()))
        tool = cad.Solid.make_box(1.9, 2.75, 1.).translate((2., 1.1, 1.))
        args = {'tool': {'feature_id': 'tool', 'body_id': 'body'}, 'operation': 'remove'}
        one_hole = trim_surface_with_solid(base, tool, ('body',), args)
        two_holes = trim_surface_with_solid(one_hole, tool.translate((0., 0., 2.)), ('body',), args)
        for face in (two_holes.face, -two_holes.face.translate((8., -3., 1.))):
            source = SurfaceBody(face)
            evidence = _brep(face)
            choices = native_untrim_choices(source)
            self.assertEqual(len(choices), 2)
            selected, _ = min(choices, key=lambda row: row[1].bounding_box().center().Z)
            fixed, _ = max(choices, key=lambda row: row[1].bounding_box().center().Z)
            repaired, patch = untrim_native_loop(source, selected)
            self.assertEqual(repaired.face.wrapped.Orientation(), face.wrapped.Orientation())
            self.assertEqual(patch.geom_type, cad.GeomType.CYLINDER)
            self.assertAlmostEqual(repaired.face.area, one_hole.face.area, places=6)
            self.assertAlmostEqual(patch.area, one_hole.face.area - two_holes.face.area, places=6)
            self.assertEqual(len(repaired.face.inner_wires()), 1)
            _, area_of_other_hole = untrim_native_loop(repaired, fixed)
            self.assertAlmostEqual(area_of_other_hole.area, patch.area, places=6)
            self.assertEqual(evidence, _brep(face))

    def test_planar_archive_and_fail_closed_when_selected_boundary_moves(self):
        graph, surface, *_ = model()
        signature, _ = native_untrim_choices(graph.results[surface.id])[0]
        changed = deepcopy(signature)
        changed[0]['samples'][0][0] += .2
        with self.assertRaisesRegex(ValueError, 'changed or is ambiguous'):
            untrim_native_loop(graph.results[surface.id], changed)
        step = Feature.create('Untrim', UNTRIM_KIND, {'remove': NATIVE_UNTRIM, 'hole': signature}, surface.id)
        draft = graph.inserting(len(graph.features), [step])
        self.assertAlmostEqual(draft.results[step.id].face.area, 25. * math.pi)
        self.assertEqual(len(draft.results[surface.id].face.inner_wires()), 1)
        with TemporaryDirectory() as loc:
            path = Path(loc, 'native-untrim.fcad')
            save_snapshot(path, None, [], [], feature_graph=draft)
            self.assertEqual(archive_version(path), 213)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
        self.assertEqual(reopened.to_data(), draft.to_data())
        self.assertAlmostEqual(reopened.results[step.id].face.area, 25. * math.pi)
