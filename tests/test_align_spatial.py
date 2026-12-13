"""Exact Solid Align anchors, cap directions and quarter-turn placement."""
import json
import math
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Curve

from UI.model.align_faces import (align_circles, align_frames, align_vertices, make_spatial_align_anchor,
                                  referenced_alignment)
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.transforms import move_copy_bodies


def placed_rim(shape, solid_index, direction):
    chosen = next(face for face in shape.solids()[solid_index].faces()
                  if face.geom_type == cad.GeomType.PLANE and face.normal_at().dot(direction) > .99)
    return next(i for i, edge in enumerate(shape.edges())
                if edge.geom_type == cad.GeomType.CIRCLE and any(edge.is_same(local) for local in chosen.edges()))


def rim_center(edge):
    return cad.Vector(*BRepAdaptor_Curve(edge.wrapped).Circle().Location().Coord())


class AlignSpatialTest(unittest.TestCase):
    def setUp(self):
        self.shape = cad.Part([cad.Cylinder(2., 4.).moved(cad.Pos(4, -2, 1)),
                               cad.Cylinder(3., 6.).moved(cad.Pos(13, 7, 2) * cad.Rot(0, 90, 0))])
        self.origin = placed_rim(self.shape, 0, cad.Vector(0, 0, 1))
        self.target = placed_rim(self.shape, 1, cad.Vector(1, 0, 0))

    def test_exact_center_direction_and_quarter_turn_without_scaling(self):
        for flip in (False, True):
            with self.subTest(flip=flip):
                expected_normal = cad.Vector(1 if flip else -1, 0, 0)
                outcomes = []
                for roll in (0, 1):
                    translation, rotation, pivot = align_circles(self.shape, (0,), self.origin, self.target,
                                                                  flip=flip, roll=roll)
                    result = move_copy_bodies(self.shape, (0,), translation, rotation, pivot)
                    self.assertTrue(result.solids()[1].is_same(self.shape.solids()[1]))
                    self.assertAlmostEqual(result.solids()[0].volume, math.pi * 16)
                    rim = result.edges()[placed_rim(result, 0, expected_normal)]
                    self.assertLess((rim_center(rim) - rim_center(self.shape.edges()[self.target])).length, 1.e-8)
                    self.assertAlmostEqual(BRepAdaptor_Curve(rim.wrapped).Circle().Radius(), 2.)
                    point = cad.Vertex(4., -1., 3.)
                    location = cad.Pos(*(a+b for a,b in zip(pivot, translation))) * cad.Rot(*rotation) * cad.Pos(*(-x for x in pivot))
                    outcomes.append((point.moved(location).center() - rim_center(rim)).normalized())
                self.assertAlmostEqual(outcomes[0].dot(outcomes[1]), 0.)
                self.assertGreater(outcomes[0].cross(outcomes[1]).dot(expected_normal), .999999)

    def test_saved_rim_refs_reject_same_owner_wrong_geometry_and_invalid_roll(self):
        names = ('Stock', 'Target')
        args = {'align_mode': 'circle',
                'align_origin': make_spatial_align_anchor(self.shape, 'solid', names, self.origin, (0,), True, 'circle'),
                'align_destination': make_spatial_align_anchor(self.shape, 'solid', names, self.target, (0,), False, 'circle')}
        self.assertEqual(referenced_alignment(self.shape, 'solid', names, (0,), args),
                         align_circles(self.shape, (0,), self.origin, self.target))
        with self.assertRaisesRegex(ValueError, 'stationary'):
            align_circles(self.shape, (0,), self.origin, self.origin)
        line = next(i for i, edge in enumerate(self.shape.edges()) if edge.geom_type == cad.GeomType.LINE)
        with self.assertRaisesRegex(ValueError, 'complete circular'):
            align_circles(self.shape, (0,), line, self.target)
        with self.assertRaisesRegex(ValueError, 'orientation'):
            referenced_alignment(self.shape, 'solid', names, (0,), dict(args, align_roll=True))

    def test_exact_points_only_translate_and_resolve_against_named_bodies(self):
        part = cad.Part([cad.Box(2, 4, 6), cad.Box(5, 6, 8).moved(cad.Pos(11, 12, 13))])
        vertices, bodies = list(part.vertices()), list(part.solids())
        ids = [next(i for i, v in enumerate(vertices) if any(v.is_same(vv) for vv in body.vertices())) for body in bodies]
        names = ('Moving box', 'Stationary box')
        origin, target = ids
        params = {'align_mode': 'vertex',
                  'align_origin': make_spatial_align_anchor(part, 'solid', names, origin, (0,), True, 'vertex'),
                  'align_destination': make_spatial_align_anchor(part, 'solid', names, target, (0,), False, 'vertex')}
        result = referenced_alignment(part, 'solid', names, (0,), params)
        self.assertEqual(result, align_vertices(part, (0,), origin, target))
        self.assertEqual(result[1], (0., 0., 0.))
        moved = move_copy_bodies(part, (0,), *result)
        self.assertTrue(moved.solids()[1].is_same(bodies[1]))
        self.assertTrue(any((v.center()-vertices[target].center()).length < 1.e-8 for v in moved.solids()[0].vertices()))
        with self.assertRaisesRegex(ValueError, 'no rotation axis'):
            referenced_alignment(part, 'solid', names, (0,), dict(params, flip=True))

    def test_named_stationary_point_rebuilds_and_is_required_in_undo_redo_snapshots(self):
        stock = Feature.create('Stock', 'primitive', {'type': 'box', 'dimensions': [2., 4., 6.]})
        datum = Feature.create('Target', 'datum_point',
                               {'method': 'point', 'references': [{'kind': 'coordinates', 'point': [7., 8., 9.]}]})
        prefix = FeatureGraph([stock, datum])
        original = prefix.results[stock.id]
        names = prefix.body_names[stock.id]
        anchor = make_spatial_align_anchor(original, stock.id, names, 0, (0,), True, 'vertex')
        aligned = Feature.create('Align', 'move', {
            'align_mode': 'vertex', 'align_origin': anchor, 'body_targets': [names[0]], 'copy': False,
            'align_destination': {'kind': 'align_datum', 'feature_id': datum.id}, 'flip': False,
        }, stock.id)
        graph = FeatureGraph([stock, datum, aligned], previous=prefix)
        self.assertEqual(feature_dependencies(aligned), {stock.id, datum.id})
        self.assertTrue(any((v.center()-cad.Vector(7., 8., 9.)).length < 1.e-8 for v in graph.latest_solid.vertices()))
        changed = graph.replacing(replace(datum, parameters={
            'method': 'point', 'references': [{'kind': 'coordinates', 'point': [7., 8., 15.]}]}))
        self.assertTrue(any((v.center()-cad.Vector(7., 8., 15.)).length < 1.e-8 for v in changed.latest_solid.vertices()))
        self.assertIn('suppressed', graph.replacing(replace(datum, suppressed=True)).blocked[aligned.id])
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'align.fcad'
            for slot in ('undo', 'redo'):
                history = {key: [graph.to_data()] if key == slot else [] for key in ('undo', 'redo')}
                save_snapshot(path, original, [], [], feature_graph=prefix, graph_history=history)
                load_snapshot(path, include_feature_graph=True, include_graph_history=True)
                bad = path.with_name('wrong-version.fcad')
                with ZipFile(path) as archive, ZipFile(bad, 'w') as mislabeled:
                    for name in archive.namelist():
                        value = archive.read(name)
                        if name == 'manifest.json':
                            data = json.loads(value)
                            self.assertEqual(data['version'], 51)
                            data['version'] = 1
                            value = json.dumps(data)
                        mislabeled.writestr(name, value)
                with self.assertRaisesRegex(ValueError, 'spatial Align data version'):
                    load_snapshot(bad)

    def test_world_plane_keeps_face_center_and_uses_flip_for_plane_normal(self):
        from UI.model.geometry_references import make_reference

        shape = cad.Box(4., 6., 8.).moved(cad.Pos(4., 7., 9.))
        i = next(i for i, face in enumerate(shape.faces()) if face.normal_at().Z > .9)
        ref = make_reference('body', shape, 'face', i, ('Stock',), body_frame=True)
        args = {'align_mode': 'face', 'align_origin': ref, 'align_destination': {'kind': 'align_world', 'target': 'XY'}}
        for flip in (False, True):
            with self.subTest(flip=flip):
                values = referenced_alignment(shape, 'body', ('Stock',), (0,), dict(args, flip=flip))
                moved = move_copy_bodies(shape, (0,), *values)
                landed = min(moved.faces(), key=lambda face: face.center().length)
                self.assertLess(landed.center().length, 1.e-8)
                self.assertAlmostEqual(landed.normal_at().Z, 1. if flip else -1.)


    def test_full_frame_alignment_maps_all_three_axes_with_local_flip_and_roll(self):
        from UI.model.user_coordinate_system import coordinate_frame

        source = coordinate_frame((3., -4., 7.), angles=(31., -21., 60.))
        target = coordinate_frame((9., 7., -4.), angles=(-51., 29., 11.))
        for flip in (False, True):
            for roll in (0, 1, 2, 3):
                with self.subTest(flip=flip, roll=roll):
                    translation, rotation, pivot = align_frames(source, target, flip=flip, roll=roll)
                    location = (cad.Pos(*(a+b for a,b in zip(pivot, translation))) * cad.Rot(*rotation)
                                * cad.Pos(*(-x for x in pivot)))
                    landed = cad.Vertex(*source.origin).moved(location).center()
                    self.assertLess((landed - target.origin).length, 1.e-8)
                    local = cad.Rot(180. if flip else 0., 0., 0.) * cad.Rot(0., 0., roll*90.)
                    for i, vector in enumerate((source.x_dir, source.y_dir, source.z_dir)):
                        endpoint = cad.Vertex(*(source.origin+vector)).moved(location).center()
                        basis_vector = [float(j == i) for j in range(3)]
                        expected = cad.Vertex(*basis_vector).moved(target.location * local).center()
                        self.assertLess((endpoint - expected).length, 1.e-8)
