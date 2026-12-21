"""Round opposite same-body strips and complete annular lips."""
from math import pi, tau
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface

from UI.model.feature_graph import Feature, FeatureGraph, RebuildError
from UI.model.full_round_fillet import full_round_references, preview_full_round, preview_full_round_sets
from UI.model.geometry_references import make_reference
from UI.model.legacy_conversion import encode_body
from UI.model.snapshot import load_snapshot, save_snapshot
from test_sheet_base_flange import archive_version


def tube(height=10.):
    return cad.Solid.make_cylinder(9., height).cut(cad.Solid.make_cylinder(5., height))


def tube_roles(shape, top=True):
    normal = cad.Vector(0, 0, 1 if top else -1)
    center, = [i for i, face in enumerate(shape.faces())
               if face.geom_type == cad.GeomType.PLANE and face.normal_at().dot(normal) > .99]
    i, j = [i for i, face in enumerate(shape.faces()) if face.geom_type == cad.GeomType.CYLINDER]
    return center, i, j


class ExtendedRoundGeometryTest(unittest.TestCase):
    def test_two_tube_lips_become_exact_tori_and_leave_the_same_solid(self):
        stock = tube()
        sets = tube_roles(stock), tube_roles(stock, top=False)
        base = stock.faces()[sets[1][0]]
        one, _ = preview_full_round(stock, sets[0])
        self.assertTrue(any(f.is_same(base) for f in one.faces()))
        for order in (sets, sets[::-1]):
            result, _ = preview_full_round_sets(stock, order)
            self.assertTrue(result.is_valid)
            self.assertEqual(len(result.solids()), 1)
            loss = 2*pi*(81-25) - tau*7*.5*pi*4
            self.assertAlmostEqual(stock.volume - result.volume, 2*loss)
            tori = [BRepAdaptor_Surface(f.wrapped,True) for f in result.faces() if f.geom_type == cad.GeomType.TORUS]
            self.assertEqual(len(tori), 2)
            for face in tori:
                self.assertAlmostEqual(face.Torus().MajorRadius(), 7.)
                self.assertAlmostEqual(face.Torus().MinorRadius(), 2.)
                self.assertAlmostEqual(face.LastUParameter() - face.FirstUParameter(), tau)
                self.assertAlmostEqual(face.LastVParameter() - face.FirstVParameter(), pi)

    def test_flat_tube_and_one_set_duplicated_are_rejected(self):
        short = tube(2.)
        with self.assertRaisesRegex(ValueError, 'extend below'):
            preview_full_round(short, tube_roles(short))
        normal = tube()
        repeated = tube_roles(normal)
        with self.assertRaisesRegex(ValueError, 'separated rounding bands'):
            preview_full_round_sets(normal, (repeated, repeated))
        self.assertTrue(normal.is_valid)

    def test_two_flat_opposed_rounds_on_box_preserve_the_middle(self):
        stock = cad.Box(10, 8, 12)
        pick = lambda d: next(i for i, f in enumerate(stock.faces()) if f.normal_at().dot(cad.Vector(d)) > .99)
        sides = (pick((0, 1, 0)), pick((0, -1, 0)))
        groups = ((pick((0, 0, 1)), *sides), (pick((0, 0, -1)), *sides))
        result, _ = preview_full_round_sets(stock, groups)
        self.assertAlmostEqual(result.volume, (8 * 4 + pi * 4**2) * 10)
        self.assertTrue(result.is_valid)
        self.assertEqual(sum(f.geom_type == cad.GeomType.CYLINDER for f in result.faces()), 2)

    def test_archive_marks_extended_path_and_legacy_never_guesses_new_mode(self):
        stock = Feature.create('Tube', 'frozen_body', {'brep': encode_body(cad.Part([tube()]))})
        prefix = FeatureGraph([stock])
        source = prefix.results[stock.id]
        groups = [full_round_references(tube_roles(source, top=top), lambda i: make_reference(
            stock.id, source, 'face', i, prefix.body_names[stock.id])) for top in (True, False)]
        invalid = Feature.create('Old Round', 'fillet', {'full_round_sets': groups}, stock.id)
        with self.assertRaises(RebuildError):
            FeatureGraph([stock, invalid])
        operation = Feature.create('Full Round', 'fillet', {'full_round_sets':groups, 'extended_full_round':True}, stock.id)
        result = FeatureGraph([stock, operation])
        with TemporaryDirectory() as root:
            path = Path(root) / 'annular-round.fcad'
            save_snapshot(path, result.latest_solid, [], [], feature_graph=result)
            self.assertEqual(archive_version(path), 275)
            loaded = load_snapshot(path, include_feature_graph=True)[-1]
            self.assertAlmostEqual(loaded.latest_solid.volume, result.latest_solid.volume)


class ObliqueRoundGeometryTest(unittest.TestCase):
    def test_tapered_ends_clip_the_round_without_filling_a_hidden_void(self):
        outline = cad.Face(cad.Wire.make_polygon([(0,-4,10), (10,-4,10), (7,-4,0), (1,-4,0)], close=True))
        original = cad.Solid.extrude(outline, (0,8,0))
        find = lambda shape, d: next(i for i, f in enumerate(shape.faces())
                                     if f.normal_at().dot(cad.Vector(d)) > .999)
        selection = lambda shape: tuple(find(shape,d) for d in ((0,0,1),(0,-1,0),(0,1,0)))
        roles = selection(original)
        for group in (roles, (roles[0], roles[2], roles[1])):
            result, _ = preview_full_round(original, group)
            loss = 32 * 9.2 - 8 * pi * (6 + .4 * (6 + 16/(3*pi)))
            self.assertAlmostEqual(original.volume - result.volume, loss)
            self.assertTrue(result.is_valid)
        drilled = original.cut(cad.Solid.make_box(1.,1.,1.,cad.Plane((4,0,7))))
        with self.assertRaisesRegex(ValueError, 'intact material'):
            preview_full_round(drilled, selection(drilled))
