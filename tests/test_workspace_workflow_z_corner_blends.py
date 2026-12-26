"""Checked trihedral Setback and Blend faces, identity, timeline, and archive."""

from dataclasses import replace
import io
import json
import math
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock
import zipfile

import build123d as cad
import pyvista as pv
from OCP.BRepAdaptor import BRepAdaptor_Surface
from PySide6 import QtCore, QtWidgets

from UI.main.chamfer_dialog import ChamferDialog
from UI.main.extrude_dialog import SolidFeatureDialog
from UI.main.feature_editor import FeatureEditor
from UI.main.parametric_operations import commit_parametric_operation
from UI.model.ActionManager import ActionManager
from UI.model.chamfer_operations import ChamferSpec, chamfer_groups
from UI.model.feature_graph import Feature, FeatureGraph, RebuildError
from UI.model.geometry_references import make_reference
from UI.model.legacy_conversion import encode_body
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.trihedral_corner import (CHAMFER_BLEND, CORNER_SPAN, SETBACK_FILLET, build_corner_transition,
                                       corner_at_three_edges, corner_treatment, setback_edge_groups)


def make_box(lengths=(14., 16., 18.)):
    return cad.Solid.make_box(*lengths)


def edges_at(shape, point):
    return [i for i, edge in enumerate(shape.edges())
            if edge.geom_type == cad.GeomType.LINE
            and any((vertex.center() - point).length < 1e-7 for vertex in edge.vertices())]


def build_reference_groups(graph, indices, *, bevel, values):
    source = graph.latest_solid_id
    shape = graph.latest_solid
    names = graph.body_names[source]
    refs = [make_reference(source, shape, 'edge', i, names, body_frame=True) for i in indices]
    if bevel:
        return [{'picks': [{'edge': ref}], 'mode': 'equal', 'distance': value}
                for ref, value in zip(refs, values, strict=True)]
    return [{'edges': [ref], 'radius': value} for ref, value in zip(refs, values, strict=True)]


def assert_rolling_corner(case, shape, center, radius):
    spheres = [f for f in shape.faces() if f.geom_type == cad.GeomType.SPHERE]
    matches = []
    for face in spheres:
        sphere = BRepAdaptor_Surface(face.wrapped).Sphere()
        if (cad.Vector(*sphere.Location().Coord()) - center).length < 1.e-8:
            matches.append((face, sphere))
    case.assertEqual(len(matches), 1)
    face, sphere = matches[0]
    case.assertAlmostEqual(sphere.Radius(), radius, places=8)
    case.assertAlmostEqual(face.area, math.pi * radius ** 2 / 2., places=8)
    strips = [f for f in shape.faces() if f.geom_type == cad.GeomType.CYLINDER]
    case.assertEqual(len(face.edges()), 3)
    for edge in face.edges():
        case.assertEqual(edge.geom_type, cad.GeomType.CIRCLE)
        case.assertAlmostEqual(edge.length, math.pi * radius / 2., places=8)
        strip, = [f for f in strips if any(other.is_same(edge) for other in f.edges())]
        case.assertAlmostEqual(BRepAdaptor_Surface(strip.wrapped).Cylinder().Radius(), radius, places=8)
        for t in (.15, .41, .83):
            sample = edge.position_at(t)
            case.assertAlmostEqual((sample - center).length, radius, places=8)
            case.assertGreater(face.normal_at(sample).dot(strip.normal_at(sample)), 1. - 1.e-8)


class TrihedralCornerGeometryTests(unittest.TestCase):
    def setUp(self):
        self.body = make_box()
        self.ids = edges_at(self.body, cad.Vector(0, 0, 0))

    def test_setback_is_not_spherical_and_meets_all_six_native_supports_tangentially(self):
        original = encode_body(self.body)
        spec = corner_at_three_edges(self.body, self.body, [(i, 2.) for i in self.ids])
        corner = build_corner_transition(spec)
        faces = corner.shape.faces()
        self.assertEqual(len(faces), 10)
        self.assertTrue(corner.shape.is_valid)
        self.assertEqual(sum(f.geom_type == cad.GeomType.CYLINDER for f in faces), 3)
        self.assertEqual(sum(f.geom_type == cad.GeomType.BSPLINE for f in faces), 1)
        self.assertFalse(any(f.geom_type == cad.GeomType.SPHERE for f in faces))
        rolling = self.body.fillet(2., [self.body.edges()[i] for i in self.ids])
        self.assertGreater(abs(rolling.volume - corner.shape.volume), .1)
        # Signature of the three exact strips and source plane transitions.
        self.assertAlmostEqual(spec.width, 5.)
        for edge, support in zip(corner.boundaries, corner.supports, strict=True):
            for t in (.11, .33, .57, .81):
                point = edge.position_at(t)
                self.assertLess(corner.patch.distance_to(cad.Vertex(*point)), 2e-5)
                self.assertGreater(abs(corner.patch.normal_at(point).dot(support.normal_at(point))), .9995)
        self.assertEqual(encode_body(self.body), original)

    def test_blend_changes_only_the_local_bevel_end_not_the_three_flat_strips(self):
        d = 2.
        specs = (ChamferSpec(tuple((i, None) for i in self.ids), 'equal', d),)
        classic = chamfer_groups(self.body, specs)
        sharp = chamfer_groups(self.body, specs, corner='miter')
        rounded = chamfer_groups(self.body, specs, corner=CHAMFER_BLEND)
        self.assertTrue(classic.is_valid and sharp.is_valid and rounded.is_valid)
        self.assertGreater(abs(rounded.volume - sharp.volume), .05)
        self.assertGreater(abs(rounded.volume - classic.volume), .05)
        self.assertEqual(sum(face.geom_type == cad.GeomType.BSPLINE for face in rounded.faces()), 1)
        self.assertEqual(sum(face.geom_type == cad.GeomType.PLANE for face in rounded.faces()), 9)
        patch = build_corner_transition(corner_at_three_edges(self.body, self.body, [(i, d) for i in self.ids]), bevel=True)
        for i in (0, 2, 4):
            q = patch.boundaries[i].position_at(.37)
            self.assertGreater(abs(patch.patch.normal_at(q).dot(patch.supports[i].normal_at(q))), .9999)
        for p in ((8., .4, .4), (.4, 8., .4), (.4, .4, 8.)):
            self.assertFalse(rounded.is_inside(p))
        for p in ((8., 1.5, 1.5), (1.5, 8., 1.5), (1.5, 1.5, 8.)):
            self.assertTrue(rounded.is_inside(p))

    def test_unequal_sizes_and_custom_span_survive_a_rigid_transform(self):
        original = [(i, size) for i, size in zip(self.ids, (1.7, 2., 2.2), strict=True)]
        frame = cad.Plane(origin=(23., -12, 8), x_dir=(1, 1, 0), z_dir=(-1, 1, 2))
        transformed = self.body.moved(frame.location)
        destination = frame.origin
        mapping = {}
        for i, size in original:
            source_vector = max((v.center() for v in self.body.edges()[i].vertices()), key=lambda v: v.length)
            expected = frame.from_local_coords(source_vector)
            idx, = [j for j in edges_at(transformed, destination) if any(
                (v.center() - expected).length < 1e-6 for v in transformed.edges()[j].vertices())]
            mapping[idx] = size
        for bevel in (False, True):
            with self.subTest(bevel=bevel):
                initial = corner_treatment(self.body, original, bevel=bevel, setback=5.8)
                mirrored = corner_treatment(transformed, list(reversed(tuple(mapping.items()))),
                                            bevel=bevel, setback=5.8)
                self.assertTrue(mirrored.is_valid)
                self.assertAlmostEqual(initial.volume, mirrored.volume, delta=.015)
                bigger = corner_treatment(self.body, original, bevel=bevel, setback=6.8)
                self.assertGreater(abs(bigger.volume - initial.volume), .05)

    def test_two_box_selections_keep_other_brep_in_the_middle(self):
        untouched = cad.Solid.make_cylinder(3, 5).translate((22, 0, 0))
        second = make_box().translate((32, 0, 0))
        stock = cad.Part([self.body, untouched, second])
        ids = edges_at(stock, cad.Vector(0, 0, 0)) + edges_at(stock, cad.Vector(32, 0, 0))
        treated = corner_treatment(stock, [(i, 2.) for i in ids])
        self.assertEqual(len(treated.solids()), 3)
        self.assertTrue(treated.solids()[1].is_same(stock.solids()[1]))
        self.assertAlmostEqual(treated.solids()[0].volume, treated.solids()[2].volume, places=5)
        self.assertLess(treated.solids()[0].volume, self.body.volume)

    def test_corner_review_limits_destination_body_count(self):
        bodies = [self.body.translate((30. * i, 0, 0)) for i in range(13)]
        stock = cad.Part(bodies)
        seeds = [edge for i in range(13) for edge in edges_at(stock, cad.Vector(30. * i, 0, 0))]
        self.assertEqual(len(seeds), 39)
        with self.assertRaisesRegex(ValueError, 'at most 12 bodies'):
            corner_treatment(stock, [(i, 2.) for i in seeds])

    def test_two_disjoint_opposite_corners_share_one_closed_solid(self):
        opposite = edges_at(self.body, cad.Vector(14., 16., 18.))
        for bevel in (False, True):
            with self.subTest(bevel=bevel):
                a = [(i, 1.8) for i in self.ids]
                b = [(i, 2.15) for i in opposite]
                one = corner_treatment(self.body, a, bevel=bevel)
                two = corner_treatment(self.body, b, bevel=bevel)
                both = corner_treatment(self.body, a+b, bevel=bevel)
                self.assertEqual(len(both.solids()), 1)
                self.assertTrue(both.is_valid)
                self.assertEqual(sum(f.geom_type == cad.GeomType.BSPLINE for f in both.faces()), 2)
                self.assertAlmostEqual(both.volume + self.body.volume, one.volume + two.volume, delta=.01)
                self.assertFalse(both.is_inside((.05,.05,.05)))
                self.assertFalse(both.is_inside((13.95,15.95,17.95)))
                self.assertTrue(both.is_inside((7.,8.,9.)))

    def test_pairs_with_adjacent_vertices_or_overlapping_setbacks_are_refused(self):
        different = edges_at(self.body, cad.Vector(14., 16., 0.))
        opposite = edges_at(self.body, cad.Vector(14., 16., 18.))
        with self.assertRaisesRegex(ValueError, 'opposite corners'):
            corner_treatment(self.body, [(i, 2.) for i in self.ids+different])
        with self.assertRaisesRegex(ValueError, 'nonoverlapping'):
            corner_treatment(self.body, [(i, 2.) for i in self.ids+opposite], setback=7.6)

    def test_remote_round_through_holes_keep_exact_radius_and_volume(self):
        stock = self.body.cut(cad.Solid.make_cylinder(1.25, 20., cad.Plane((7., 10., -1.))))
        # The hole may be close to one side of the corner box if its
        # other transverse coordinate keeps it out of the corner patch.
        stock = stock.cut(cad.Solid.make_cylinder(.75, 20., cad.Plane((3.5, 12.5, -1.))))
        ids = edges_at(stock, cad.Vector(0, 0, 0))
        for bevel in (False, True):
            with self.subTest(bevel=bevel):
                result = corner_treatment(stock, [(i, 2.) for i in ids], bevel=bevel)
                baseline = corner_treatment(self.body, [(i, 2.) for i in self.ids], bevel=bevel)
                self.assertTrue(result.is_valid)
                self.assertAlmostEqual(result.volume - baseline.volume, stock.volume - self.body.volume, delta=1e-4)
                self.assertFalse(result.is_inside((7., 10., 9.)))
                self.assertFalse(result.is_inside((3.5, 12.5, 9.)))
                self.assertTrue(result.is_inside((7., 8.6, 9.)))

    def test_rejects_near_corner_holes_blind_bores_off_angle_or_bad_sizes(self):
        complete = [(i, 2.) for i in self.ids]
        for pairs, span, message in (
                (complete[:2], None, 'three perpendicular'),
                ([*complete[:2], complete[0]], None, 'only one selection set'),
                ([(self.ids[0], 1.), *complete[1:]], None, '1.65 times'),
                (complete, 3.2, 'Corner setback'),
                (complete, 20., 'Corner setback')):
            with self.subTest(pairs=pairs, span=span), self.assertRaisesRegex(ValueError, message):
                corner_treatment(self.body, pairs, setback=span)
        for pos, depth in (((3., 3., -1.), 20.), ((7., 9., 7.), 15.)):
            with self.subTest(pos=pos):
                stock = self.body.cut(cad.Solid.make_cylinder(1., depth, cad.Plane(pos)))
                ids = edges_at(stock, cad.Vector(0,0,0))
                with self.assertRaises(ValueError):
                    corner_treatment(stock, [(i, 2.) for i in ids])
        with self.assertRaisesRegex(ValueError, 'constant radii'):
            setback_edge_groups(self.body, [(self.ids, 2., 3.)])
        with self.assertRaisesRegex(ValueError, 'equal-distance'):
            chamfer_groups(self.body, (ChamferSpec(tuple((i, 0) for i in self.ids), 'two', 2.),), corner='blend')
        face = cad.Face(cad.Wire.make_polygon([(0.,0.,0.), (12.,0.,0.), (10.,10.,0.), (0,10,0)]))
        bad = cad.Solid.extrude(face, (0,0,12))
        with self.assertRaisesRegex(ValueError, 'rectangular solid'):
            corner_treatment(bad, [(i, 2.) for i in edges_at(bad, cad.Vector(0,0,0))])


class TrihedralCornerHistoryTests(unittest.TestCase):
    def setUp(self):
        self.stock = Feature.create('Stock', 'primitive', {'type': 'box', 'dimensions': [14., 16., 18.]})
        self.prefix = FeatureGraph([self.stock], {'r': 2., 'station': 5.2})
        corner = min(self.prefix.latest_solid.vertices(), key=lambda item: tuple(item.center()))
        self.indices = edges_at(self.prefix.latest_solid, corner.center())

    def feature(self, bevel):
        groups = build_reference_groups(self.prefix, self.indices, bevel=bevel, values=('r', 'r', 'r'))
        return Feature.create('Corner', 'chamfer' if bevel else 'fillet', {
            'edge_groups': groups, 'corner_type': CHAMFER_BLEND if bevel else SETBACK_FILLET,
            CORNER_SPAN: 'station'}, self.stock.id)

    def test_formula_history_edit_suppression_and_atomic_rejection(self):
        for bevel in (False, True):
            with self.subTest(bevel=bevel):
                feat = self.feature(bevel)
                graph = self.prefix.inserting(1, [feat])
                names = graph.body_names[feat.id]
                self.assertEqual(names, self.prefix.body_names[self.stock.id])
                v = graph.latest_solid.volume
                graph.set_parameters({'r': 2.1, 'station': 5.8})
                edited = graph.latest_solid.volume
                self.assertLess(edited, v)
                with self.assertRaises(RebuildError):
                    graph.set_parameters({'r': 2.1, 'station': 18.})
                self.assertAlmostEqual(graph.latest_solid.volume, edited)
                disabled = graph.replacing(replace(feat, suppressed=True))
                self.assertAlmostEqual(disabled.latest_solid.volume, self.prefix.latest_solid.volume)
                reopened = FeatureGraph.from_data(graph.to_data())
                self.assertAlmostEqual(reopened.latest_solid.volume, edited, delta=.01)
                self.assertEqual(reopened.features[-1].parameters[CORNER_SPAN], 'station')

    def test_default_rolling_ball_has_two_analytic_opposed_corners_and_reopens(self):
        shape = self.prefix.latest_solid
        lower, upper = shape.bounding_box().min, shape.bounding_box().max
        groups = []
        for point, expression in ((lower, 'r'), (upper, 'r / 2')):
            indices = edges_at(shape, point)
            self.assertEqual(len(indices), 3)
            refs = [make_reference(self.stock.id, shape, 'edge', i, self.prefix.body_names[self.stock.id],
                                   body_frame=True) for i in indices]
            groups.append({'edges': refs, 'radius': expression})
        feature = Feature.create('Opposite rolling-ball corners', 'fillet', {'edge_groups': groups}, self.stock.id)
        graph = self.prefix.inserting(1, [feature])
        original = self.prefix.to_data()
        self.assertEqual(len(graph.latest_solid.solids()), 1)
        self.assertTrue(graph.latest_solid.is_valid)
        self.assertEqual(graph.body_names[feature.id], self.prefix.body_names[self.stock.id])
        graph.set_parameters({'r': 2.4})
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder, 'rolling-ball-corners.fcad')
            save_snapshot(target, graph.latest_solid, [], [], feature_graph=graph)
            replay = load_snapshot(target, include_feature_graph=True)[-1]
        for model in (graph, replay):
            current = model.latest_solid
            self.assertEqual(sum(f.geom_type == cad.GeomType.SPHERE for f in current.faces()), 2)
            self.assertEqual(sum(f.geom_type == cad.GeomType.CYLINDER for f in current.faces()), 6)
            assert_rolling_corner(self, current, lower + cad.Vector(2.4, 2.4, 2.4), 2.4)
            assert_rolling_corner(self, current, upper - cad.Vector(1.2, 1.2, 1.2), 1.2)
            self.assertEqual(model.feature_step(feature.id), graph.feature_step(feature.id))
            self.assertEqual(model.body_names[feature.id], graph.body_names[feature.id])
        self.assertEqual(self.prefix.to_data(), original)

    def test_v233_in_active_or_redo_and_reject_forged_old_header(self):
        graph = self.prefix.inserting(1, [self.feature(True)])
        for active in (True, False):
            with self.subTest(active=active), tempfile.TemporaryDirectory() as folder:
                target = Path(folder) / 'corner.fcad'
                main = graph if active else self.prefix
                save_snapshot(target, main.latest_solid, [], [], feature_graph=main,
                              graph_history={'undo': [self.prefix.to_data()] if active else [],
                                             'redo': [] if active else [graph.to_data()]})
                _, _, _, loaded, history = load_snapshot(target, include_feature_graph=True, include_graph_history=True)
                loaded = loaded if active else FeatureGraph.from_data(history['redo'][0])
                self.assertAlmostEqual(loaded.latest_solid.volume, graph.latest_solid.volume, delta=.01)
                with zipfile.ZipFile(target) as archive:
                    contents = {entry: archive.read(entry) for entry in archive.namelist()}
                manifest = json.loads(contents['manifest.json'])
                self.assertEqual(manifest['version'], 233)
                manifest['version'] = 232
                bad = io.BytesIO()
                with zipfile.ZipFile(bad, 'w') as archive:
                    for key,value in contents.items():
                        archive.writestr(key,json.dumps(manifest) if key == 'manifest.json' else value)
                target.write_bytes(bad.getvalue())
                with self.assertRaises(ValueError):
                    load_snapshot(target)


class TrihedralCornerDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        stock = Feature.create('Stock', 'primitive', {'type': 'box', 'dimensions': [14., 16., 18.]})
        self.graph = FeatureGraph([stock], {'corner': 5.6})
        corner = min(self.graph.latest_solid.vertices(), key=lambda item: tuple(item.center()))
        self.indices = edges_at(self.graph.latest_solid, corner.center())
        self.plotter = pv.Plotter(off_screen=True, window_size=(600, 450))
        self.addCleanup(self.plotter.close)
        self.manager = ActionManager(self.plotter)
        self.manager.install_parametric_graph(self.graph, record=False)
        self.window = QtWidgets.QMainWindow()

        def delete_window():
            self.window.close()
            self.window.deleteLater()
            QtCore.QCoreApplication.sendPostedEvents(self.window, QtCore.QEvent.DeferredDelete)

        self.addCleanup(delete_window)

    def _assert_preview_cancel_or_apply(self, dialog, mode, do_apply):
        control = dialog.corner_transition
        control.mode.setCurrentIndex(control.mode.findData(mode))
        control.custom.setChecked(True)
        control.distance.load_parameter('corner', self.graph.values_for())
        dialog.update_preview()
        self.assertIsNotNone(dialog.result_shape, dialog.message.text())
        self.assertIs(self.manager.parametric_graph, self.graph)
        self.assertTrue(control.active)
        self.assertEqual(control.parameters(), {'corner_type': mode, CORNER_SPAN: 'corner'})
        if not do_apply:
            dialog.reject()
            self.assertFalse(self.manager.graph_undo)
            return
        expected = dialog.result_shape.volume
        commit_parametric_operation(self.manager, dialog)
        dialog.accept()
        actual, = self.manager.parametric_graph.features[-1:]
        self.assertEqual(actual.parameters[CORNER_SPAN], 'corner')
        if actual.kind == 'chamfer':
            refs = [pick['edge'] for group in actual.parameters['edge_groups'] for pick in group['picks']]
        else:
            refs = actual.parameters['edges']
        self.assertTrue(all(ref['body_frame'] for ref in refs))
        self.assertAlmostEqual(self.manager.current_part.volume, expected, delta=.01)
        self.assertEqual(len(self.manager.graph_undo), 1)
        self.assertTrue(self.manager.undo_solid())
        self.assertAlmostEqual(self.manager.current_part.volume, self.graph.latest_solid.volume)
        self.assertTrue(self.manager.redo_solid())
        self.assertAlmostEqual(self.manager.current_part.volume, expected, delta=.01)

    def test_fillet_setback_preview_cancel_and_commit(self):
        for do_apply in (False, True):
            dialog = SolidFeatureDialog(self.manager, 'fillet_selected', self.window, edge_indices=self.indices)
            dialog.controls['value'].setValue(2.)
            dialog.picking_geometry = False
            self._assert_preview_cancel_or_apply(dialog, SETBACK_FILLET, do_apply)

    def test_rolling_ball_preview_commits_same_sphere_and_timeline_switch_can_be_cancelled(self):
        lower = self.graph.latest_solid.bounding_box().min
        for apply in (False, True):
            dialog = SolidFeatureDialog(self.manager, 'fillet_selected', self.window, edge_indices=self.indices)
            dialog.controls['value'].setValue(1.75)
            dialog.picking_geometry = False
            control = dialog.corner_transition
            self.assertEqual(control.mode.currentText(), 'Rolling Ball')
            self.assertEqual(control.parameters(), {})
            dialog.update_preview()
            self.assertIsNotNone(dialog.result_shape, dialog.message.text())
            assert_rolling_corner(self, dialog.result_shape, lower + cad.Vector(1.75, 1.75, 1.75), 1.75)
            self.assertIs(self.manager.parametric_graph, self.graph)
            if not apply:
                dialog.reject()
                self.assertFalse(self.manager.graph_undo)
                continue
            commit_parametric_operation(self.manager, dialog)
            dialog.accept()
        actual = self.manager.parametric_graph.features[-1]
        self.assertNotIn('corner_type', actual.parameters)
        assert_rolling_corner(self, self.manager.current_part, lower + cad.Vector(1.75, 1.75, 1.75), 1.75)
        owner = SimpleNamespace(action_manager=self.manager, window=self.window, report_status=Mock())
        editor = FeatureEditor(owner, actual)
        control = editor.corner_transition
        self.assertEqual(control.mode.currentText(), 'Rolling Ball')
        control.mode.setCurrentIndex(control.mode.findData(SETBACK_FILLET))
        editor.refresh()
        self.assertIsNotNone(editor.edited, editor.message.text())
        self.assertEqual(editor.edited.parameters['corner_type'], SETBACK_FILLET)
        editor.reject()
        self.assertEqual(self.manager.parametric_graph.features[-1], actual)
        self.assertEqual(len(self.manager.graph_undo), 1)
        self.assertTrue(self.manager.undo_solid())
        self.assertAlmostEqual(self.manager.current_part.volume, self.graph.latest_solid.volume, places=8)

    def test_chamfer_blend_and_timeline_style_switch(self):
        self.manager.selected_edge_indices = set(self.indices)
        dialog = ChamferDialog(self.manager, self.window)
        dialog.distance.setValue(2.)
        dialog.picking_geometry = False
        self._assert_preview_cancel_or_apply(dialog, CHAMFER_BLEND, True)
        feature = self.manager.parametric_graph.features[-1]
        owner = SimpleNamespace(action_manager=self.manager, window=self.window, report_status=Mock())
        editor = FeatureEditor(owner, feature)
        control = editor.corner_transition
        self.assertEqual(control.kind, CHAMFER_BLEND)
        self.assertIsNotNone(editor.edited, editor.message.text())
        control.mode.setCurrentIndex(control.mode.findData('miter'))
        editor.refresh()
        self.assertEqual(editor.edited.parameters['corner_type'], 'miter')
        self.assertNotIn(CORNER_SPAN, editor.edited.parameters)
        editor.reject()
        self.assertEqual(self.manager.parametric_graph.features[-1].parameters['corner_type'], CHAMFER_BLEND)
