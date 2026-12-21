"""Regression coverage for exact linked Section Analysis and read-only outputs."""

from dataclasses import replace
from io import StringIO
import csv
from math import hypot, pi, sqrt
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from zipfile import ZipFile
import json

import build123d as cad
import ezdxf
import numpy as np
from OCP.gp import gp_Dir
from PySide6 import QtCore, QtWidgets

from UI.main.section_contour_review import SectionContourReview, review_bounds
from UI.main.section_dialog import SectionDialog
from UI.main.section_station_review import SectionStationReview
from UI.model.face_appearance import FaceAppearanceIndex
from UI.model.section_analysis import SectionBook, SectionParameters, SectionPlane, SectionSupport
from UI.model.section_contour_output import (
    LocalSectionLoop, make_section_dxf, section_local_loops, section_review_paths, write_section_dxf,
)
from UI.model.section_measurement import measure_sections
from UI.model.section_station_series import (
    SectionStationPlan, check_section_station_work, measure_section_station, section_station_plane, station_csv,
)
from UI.model.section_support_geometry import capture_section_face, resolve_section_support
from UI.model.snapshot import load_snapshot, save_snapshot


def index(body, identity='solid', reverse=False):
    faces = tuple(body.faces())
    part = SimpleNamespace(faces=lambda: faces[::-1] if reverse else faces)
    return FaceAppearanceIndex(part, [body], [identity], [0] * len(faces))


def face_at_top(body):
    return next(i for i, face in enumerate(body.faces()) if face.geom_type == cad.GeomType.PLANE and face.normal_at().Z > .99)


def cut(offset=0., *, flip=False):
    return SectionParameters(offset=offset, flip=flip).orient(SectionPlane.principal('XY'))


def ring():
    return (cad.Cylinder(5., 8.) - cad.Cylinder(2., 9.)).solid()


def native(body, plane=None, *, unite=False):
    return measure_sections([(0, 'Body', body)], plane or cut(), unite=unite, include_contours=True).contours


class SectionSupportTest(unittest.TestCase):
    def test_face_reference_follows_rigid_pose_and_any_scene_order(self):
        body = cad.Box(10., 8., 4.).solid()
        face = face_at_top(body)
        plane = SectionPlane.from_cad(cad.Plane(body.faces()[face]))
        support = capture_section_face(index(body), face, plane)
        self.assertIsNotNone(support)
        self.assertEqual(resolve_section_support(support, None, index(body, reverse=True)), plane)
        pose = cad.Pos(12., -8., 7.) * cad.Rot(30., -20., 45.)
        rotated = body.moved(pose)
        live = resolve_section_support(support, None, index(rotated, reverse=True))
        transform = pose.wrapped.Transformation()
        np.testing.assert_allclose(live.origin, tuple((pose * cad.Pos(*plane.origin)).position), atol=1e-8)
        np.testing.assert_allclose(live.normal, gp_Dir(*plane.normal).Transformed(transform).Coord(), atol=1e-8)
        np.testing.assert_allclose(live.x_axis, gp_Dir(*plane.x_axis).Transformed(transform).Coord(), atol=1e-8)
        self.assertIsNone(resolve_section_support(support, None, index(rotated, 'other')))

    def test_exact_face_reference_refuses_new_trim_or_nonplanar_face(self):
        body = cad.Box(10., 8., 4.).solid()
        number = face_at_top(body)
        plane = SectionPlane.from_cad(cad.Plane(body.faces()[number]))
        support = capture_section_face(index(body), number, plane)
        holed = (body - cad.Cylinder(1.5, 6.)).solid()
        self.assertIsNone(resolve_section_support(support, None, index(holed)))
        barrel = cad.Cylinder(7., 8.).solid()
        wall = next(i for i, f in enumerate(barrel.faces()) if f.geom_type == cad.GeomType.CYLINDER)
        self.assertIsNone(capture_section_face(index(barrel), wall, plane))
        self.assertIsNone(capture_section_face(index(body, None), number, plane))

    def test_ambiguous_occurrence_and_tampered_local_frame_never_render_as_live(self):
        a = cad.Box(10., 8., 4.).solid()
        b = a.moved(cad.Pos(18., 0., 0.))
        part = cad.Compound(children=[a, b])
        names = FaceAppearanceIndex(part, [a, b], ['same', 'same'],
                                    [0] * len(a.faces()) + [1] * len(b.faces()))
        face = face_at_top(a)
        plane = SectionPlane.from_cad(cad.Plane(a.faces()[face]))
        self.assertIsNone(capture_section_face(names, face, plane))
        support = capture_section_face(index(a), face, plane)
        moved_off = replace(support, local_plane=replace(support.local_plane, origin=(0., 0., .1)))
        reversed_normal = replace(support, local_plane=replace(support.local_plane, normal=(0., 0., -1.)))
        self.assertIsNone(resolve_section_support(moved_off, None, index(a)))
        self.assertIsNone(resolve_section_support(reversed_normal, None, index(a)))

    def test_named_datum_recomputes_orientation_and_refuses_other_graph_objects(self):
        support = SectionSupport('datum', 'source-plane')
        initial = cad.Plane.XY
        moved = cad.Plane((3., 4., 5.), z_dir=(1., 1., 1.), x_dir=(1., -1., 0.))
        graph = SimpleNamespace(results={'source-plane': initial, 'neighbor': moved})
        a = resolve_section_support(support, graph)
        graph.results['source-plane'] = moved
        b = resolve_section_support(support, graph)
        self.assertNotEqual(a, b)
        self.assertEqual(b.origin, (3., 4., 5.))
        graph.results['source-plane'] = cad.Axis.Z
        self.assertIsNone(resolve_section_support(support, graph))
        del graph.results['source-plane']
        self.assertIsNone(resolve_section_support(support, graph))

    def test_archive_version_requires_strict_support_while_static_archive_stays_legacy(self):
        source = cad.Box(5., 6., 7.)
        plane = SectionPlane.principal('XY')
        plain = SectionBook().add(plane, SectionParameters())
        linked = plain.editing(plain.active, support=SectionSupport('datum', 'datum-a'))
        with tempfile.TemporaryDirectory() as work:
            for book in (plain, linked):
                with self.subTest(support=book.visible.support):
                    path = Path(work) / 'section.fcad'
                    save_snapshot(path, source, [], [], view={'section_analyses': book.serialize()})
                    with ZipFile(path) as archive:
                        raw = json.loads(archive.read('manifest.json'))
                        records = {name: archive.read(name) for name in archive.namelist()}
                    if book is plain:
                        self.assertLess(raw['version'], 263)
                    else:
                        self.assertEqual(raw['version'], 263)
                        raw['version'] = 1
                        wrong = Path(work) / 'downgraded.fcad'
                        records['manifest.json'] = json.dumps(raw).encode()
                        with ZipFile(wrong, 'w') as archive:
                            for name, value in records.items():
                                archive.writestr(name, value)
                        with self.assertRaises((ValueError, KeyError)):
                            load_snapshot(wrong, include_view=True)
                    data = load_snapshot(path, include_view=True)
                    self.assertEqual(SectionBook.load(data[-1]['section_analyses']), book)
                    self.assertAlmostEqual(data[0].volume, source.volume)

    def test_archive_rejects_malformed_or_null_support_and_unlink_is_explicit(self):
        plane = SectionPlane.principal('XY')
        book = SectionBook().add(plane, SectionParameters(), support=SectionSupport('datum', 'datum'))
        for unsupported in (None, {}, {'kind': 'datum', 'id': ''}, {'kind': 'datum', 'id': 'datum', 'extra': []},
                            {'kind': 'face', 'id': 'body', 'face': 'bad', 'local_plane': plane.serialize()}):
            data = book.serialize()
            data['entries'][0]['support'] = unsupported
            with self.subTest(unsupported=unsupported), self.assertRaises(ValueError):
                SectionBook.load(data)
        renamed = book.editing(book.active, name='Changed')
        self.assertEqual(renamed.visible.support, book.visible.support)
        changed = renamed.editing(book.active, support=None)
        self.assertIsNone(changed.visible.support)
        self.assertNotIn('support', changed.serialize()['entries'][0])


class NativeSectionExportTest(unittest.TestCase):
    def test_annulus_dxf_retains_exact_circles_on_outer_and_hole_layers(self):
        contours = native(ring())
        loops = section_local_loops(contours)
        self.assertEqual([x.hole for x in loops], [False, True])
        self.assertEqual([x.layer for x in loops], ['BODY_001_OUTER', 'BODY_001_HOLES'])
        drawing = make_section_dxf(loops)
        self.assertEqual(drawing.units, ezdxf.units.MM)
        space = list(drawing.modelspace())
        self.assertEqual([e.dxftype() for e in space], ['CIRCLE', 'CIRCLE'])
        self.assertEqual([e.dxf.radius for e in space], [5., 2.])
        self.assertEqual([e.dxf.layer for e in space], ['BODY_001_OUTER', 'BODY_001_HOLES'])
        for circle in space:
            self.assertLess(hypot(*circle.dxf.center), 1.e-7)
        paths = section_review_paths(loops)
        np.testing.assert_allclose(review_bounds(paths), (-5., -5., 5., 5.), atol=1e-7)

    def test_oblique_cylinder_keeps_native_elliptic_cut_in_local_xy(self):
        body = cad.Cylinder(5., 20.).solid()
        oblique = SectionParameters(angle_y=45.).orient(SectionPlane.principal('XY'))
        drawing = make_section_dxf(section_local_loops(native(body, oblique)))
        ellipses = tuple(drawing.modelspace().query('ELLIPSE'))
        self.assertGreaterEqual(len(ellipses), 1)
        for ellipse in ellipses:
            np.testing.assert_allclose(tuple(ellipse.dxf.center), (0., 0., 0.), atol=1e-8)
            self.assertAlmostEqual(ellipse.dxf.major_axis.magnitude, 5. * sqrt(2.))
            self.assertAlmostEqual(ellipse.dxf.ratio, 1. / sqrt(2.))
        self.assertAlmostEqual(sum(e.dxf.end_param - e.dxf.start_param for e in ellipses), 2. * pi)

    def test_arc_with_reversed_normal_preserves_locus_and_radius(self):
        plane = cad.Plane((2., 3., 0.), x_dir=(0., 1., 0.), z_dir=(0., 0., -1.))
        edge = cad.Edge.make_circle(3., plane, start_angle=28., end_angle=155.)
        original = [edge.position_at(t) for t in (0., .5, 1.)]
        loop = LocalSectionLoop(0, 'Body', 1, False, (edge,))
        arc, = make_section_dxf((loop,)).modelspace()
        self.assertEqual(arc.dxftype(), 'ARC')
        self.assertAlmostEqual(arc.dxf.radius, 3.)
        a, b = arc.dxf.start_angle, arc.dxf.end_angle
        m = a + .5 * ((b - a) % 360.)
        vertices = list(arc.vertices((a, m, b)))
        for point in original:
            self.assertLess(min((point - cad.Vector(*p)).length for p in vertices), 1.e-8)

    def test_exact_spline_keeps_rational_degree_and_finite_coordinates(self):
        edge = cad.Edge.make_bezier((0., 0., 0.), (2., 7., 0.), (8., 2., 0.), (12., 3., 0.),
                                    weights=[1., 2., 2., 1.])
        preview, = section_review_paths((LocalSectionLoop(0, 'Body', 1, False, (edge,)),))
        self.assertGreater(len(preview[1][0]), 10)
        spline, = make_section_dxf((preview[0],)).modelspace()
        self.assertEqual(spline.dxftype(), 'SPLINE')
        self.assertEqual(spline.dxf.degree, 3)
        self.assertEqual(tuple(spline.weights), (1., 2., 2., 1.))
        self.assertEqual(tuple(spline.control_points[0]), (0., 0., 0.))
        edge_3d = cad.Edge.make_line((0., 0., 0.), (3., 4., .1))
        with self.assertRaisesRegex(ValueError, 'leaves'):
            make_section_dxf((LocalSectionLoop(0, 'Wrong', 1, False, (edge_3d,)),))

    def test_combined_output_deduplicates_intersections_without_hidden_mode_fallback(self):
        a = cad.Box(4., 4., 4.).solid()
        b = a.moved(cad.Pos(2., 0., 0.))
        rows = [(0, 'A', a), (4, 'B', b)]
        separate = measure_sections(rows, cut(), include_contours=True).contours
        with self.assertRaisesRegex(ValueError, 'combined'):
            section_local_loops(separate, combined=True)
        measured = measure_sections(rows, cut(), unite=True, include_contours=True)
        self.assertAlmostEqual(measured.union.area_mm2, 24.)
        layers = {e.dxf.layer for e in make_section_dxf(section_local_loops(measured.contours)).modelspace()}
        self.assertEqual(layers, {'BODY_001_OUTER', 'BODY_005_OUTER'})
        entities = tuple(make_section_dxf(section_local_loops(measured.contours, combined=True)).modelspace())
        self.assertEqual(len(entities), 4)
        self.assertTrue(all(e.dxf.layer == 'COMBINED_OUTER' for e in entities))

    def test_export_is_atomic_and_refuses_changed_destination(self):
        drawing = make_section_dxf(section_local_loops(native(ring())))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'cut.dxf'
            path.write_bytes(b'old contents')
            def changed():
                raise ValueError('destination changed')
            with self.assertRaisesRegex(ValueError, 'destination changed'):
                write_section_dxf(path, drawing, verify_target=changed)
            self.assertEqual(path.read_bytes(), b'old contents')
            self.assertEqual(tuple(Path(directory).iterdir()), (path,))
            write_section_dxf(path, drawing)
            self.assertEqual(len(ezdxf.readfile(path).modelspace()), 2)


class NativeSectionStationTest(unittest.TestCase):
    def test_plan_bounds_and_closed_endpoints_are_exact(self):
        plan = SectionStationPlan(-3.25, 4.75, 5)
        self.assertEqual(plan.offsets, (-3.25, -1.25, .75, 2.75, 4.75))
        for args in ((1., 1., 3), (3., 2., 5), (0., 2.e-8, 3), (0., 2., 1),
                     (0., 2., 34), (True, 1., 3), (0., float('inf'), 3), (0., 2., 2.0)):
            with self.subTest(args=args), self.assertRaises(ValueError):
                SectionStationPlan(*args)
        body = cad.Box(2, 3, 4).solid()
        self.assertIsNone(check_section_station_work(SectionStationPlan(0., 4., 6), [(i, 'Body', body) for i in range(32)]))
        with self.assertRaisesRegex(ValueError, 'combinations'):
            check_section_station_work(SectionStationPlan(0., 4., 7), [(i, 'Body', body) for i in range(32)])

    def test_sphere_exact_area_taper_and_tangent_or_empty_are_zero(self):
        body = cad.Sphere(5.).solid()
        entries = [(0, 'Sphere', body)]
        rows = [measure_section_station(entries, cut(), offset) for offset in (-6., -5., -3., 0., 3., 5., 6.)]
        for row, area, perimeter in zip(rows, [0., 0., 16. * pi, 25. * pi, 16. * pi, 0., 0.],
                                        [0., 0., 8. * pi, 10. * pi, 8. * pi, 0., 0.], strict=True):
            self.assertAlmostEqual(row.area_mm2, area, places=6)
            self.assertAlmostEqual(row.perimeter_mm, perimeter, places=6)
            self.assertEqual(row.regions, int(area > 0.))

    def test_angled_series_retains_axes_and_is_independent_of_clip_flip(self):
        basis = SectionPlane((10., -4., 7.), (1., 2., 3.), (0., -1., .667))
        plane = SectionParameters(angle_x=17., angle_y=-31.).orient(basis)
        body = cad.Sphere(4.).solid().moved(cad.Pos(*basis.origin))
        selected = section_station_plane(plane, 2.)
        np.testing.assert_allclose(selected.origin, np.array(basis.origin) + 2. * np.array(plane.normal))
        self.assertEqual(selected.x_axis, plane.x_axis)
        opposite = replace(plane, retained_normal=tuple(-x for x in plane.retained_normal))
        entries = [(1, 'Sphere', body)]
        original = measure_section_station(entries, plane, 2.)
        self.assertAlmostEqual(original.area_mm2, 12. * pi)
        self.assertEqual(original, measure_section_station(entries, opposite, 2.))

    def test_series_totals_count_overlap_once_and_csv_uses_document_units(self):
        a = cad.Box(25.4, 25.4, 25.4).solid()
        b = a.moved(cad.Pos(12.7, 0., 0.))
        rows = tuple(measure_section_station([(0, 'A', a), (1, 'B', b)], cut(), x) for x in (-6.35, 0., 6.35))
        data = list(csv.reader(StringIO(station_csv(rows, 'in'))))
        self.assertEqual(data[0], ['offset_in', 'area_in2', 'perimeter_in', 'regions', 'holes'])
        self.assertEqual(data[1:], [[x, '1.5', '5', '1', '0'] for x in ('-0.25', '0', '0.25')])
        with self.assertRaisesRegex(ValueError, 'Complete'):
            station_csv(rows[:1], 'mm')


class SectionReviewUiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.window = QtWidgets.QWidget()
        self.host = SimpleNamespace(action_manager=SimpleNamespace(current_part=cad.Box(4, 6, 8), document_units='mm'),
                                    plotter=self.window, window=self.window)
        self.addCleanup(self.close, self.window)

    def close(self, widget):
        widget.close()
        widget.deleteLater()
        QtCore.QCoreApplication.sendPostedEvents(widget, QtCore.QEvent.DeferredDelete)

    def test_lost_support_is_not_saved_without_review_and_freeze_uses_explicit_cached_plane(self):
        last = SectionPlane((3., 5., 7.), (0., 0., 1.), (1., 0., 0.))
        book = SectionBook().add(SectionPlane.principal('XY'), SectionParameters(offset=1.),
                                 support=SectionSupport('datum', 'source'))
        panel = SectionDialog(self.host, lambda: None, entry=book.visible, resolve_support=lambda source: None,
                              last_plane=last)
        self.addCleanup(self.close, panel)
        self.assertFalse(panel.buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled())
        self.assertIsNone(panel.plane)
        panel.begin_pick()
        self.assertTrue(panel.cancel_geometry_pick())
        self.assertIsNone(panel.plane)
        panel.freeze.click()
        self.assertEqual(panel.plane, last)
        panel.accept_section()
        self.assertEqual(panel.accepted_cut, (last, book.visible.settings))
        self.assertIsNone(panel.accepted_support)
        self.assertIsNotNone(book.visible.support)

    def test_relinked_plane_change_between_preview_and_accept_requires_second_review(self):
        basis = SectionPlane.principal('XY')
        new = replace(basis, origin=(3., 4., 5.))
        live = basis
        source = SectionSupport('datum', 'new')
        panel = SectionDialog(self.host, lambda: (basis, 'New datum', source), resolve_support=lambda key: live)
        self.addCleanup(self.close, panel)
        self.assertTrue(panel.scene_click())
        self.assertEqual(panel.support, source)
        live = new
        panel.accept_section()
        self.assertIsNone(panel.accepted_cut)
        self.assertEqual(panel.plane, new)
        panel.accept_section()
        self.assertEqual(panel.accepted_support, source)
        self.assertEqual(panel.accepted_cut[0], new)

    def test_contour_review_region_focus_and_stale_export(self):
        current = True
        dialog = SectionContourReview(self.host, native(ring(), unite=True), lambda: current, self.window)
        self.addCleanup(self.close, dialog)
        self.assertTrue(dialog.export.isEnabled())
        self.assertEqual(dialog.regions.topLevelItem(0).text(2), '1')
        dialog.regions.setCurrentItem(dialog.regions.topLevelItem(0))
        self.assertEqual(dialog.canvas.focus_region, (0, 1))
        dialog.mode.setCurrentIndex(dialog.mode.findData('combined'))
        self.assertEqual([loop.layer for loop in dialog.loops], ['COMBINED_OUTER', 'COMBINED_HOLES'])
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / 'out.dxf'
            self.assertTrue(dialog.export_to(path))
            self.assertEqual(len(ezdxf.readfile(path).modelspace()), 2)
            current = False
            self.assertFalse(dialog.export_to(path))
            self.assertFalse(dialog.export.isEnabled())
            self.assertEqual(len(ezdxf.readfile(path).modelspace()), 2)

    def test_station_series_can_stop_or_apply_a_completed_row_only(self):
        source = cad.Box(10., 8., 4.).solid()
        current = ('before', ((0, 'Box', source),), cut(), (-2., 2.))
        selected = []
        dialog = SectionStationReview(self.host, lambda: current, 'mm', self.window, apply_offset=selected.append)
        self.addCleanup(self.close, dialog)
        dialog.count.setValue(3)
        self.assertTrue(dialog.start_measurement())
        dialog.step()
        self.assertEqual(dialog.table.topLevelItemCount(), 1)
        self.assertFalse(dialog.use_selected_offset())
        dialog.stop_measurement()
        self.assertEqual(dialog.table.topLevelItemCount(), 0)
        self.assertTrue(dialog.start_measurement())
        for _ in range(3):
            dialog.step()
        self.assertTrue(dialog.export.isEnabled())
        dialog.table.setCurrentItem(dialog.table.topLevelItem(2))
        self.assertEqual(dialog.chart.active, 2)
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / 'out.csv'
            self.assertTrue(dialog.export_to(path))
            self.assertIn('2,80,36,1,0', path.read_text())
        self.assertTrue(dialog.use_selected_offset())
        self.assertEqual(selected, [2.])

    def test_station_series_refuses_export_after_model_changed_even_with_same_station_offsets(self):
        old = cad.Box(10., 8., 4.).solid()
        current = ('old', ((0, 'Body', old),), cut(), (-2., 2.))
        dialog = SectionStationReview(self.host, lambda: current, 'mm', self.window, apply_offset=lambda x: None)
        self.addCleanup(self.close, dialog)
        dialog.count.setValue(2)
        self.assertTrue(dialog.start_measurement())
        dialog.step()
        dialog.step()
        self.assertTrue(dialog.export.isEnabled())
        current = ('new', current[1], current[2], current[3])
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / 'out.csv'
            self.assertFalse(dialog.export_to(path))
            self.assertFalse(path.exists())
        self.assertEqual(dialog.table.topLevelItemCount(), 0)


def _graph_geometry(graph, kind='primitive', **params):
    from UI.model.feature_graph import Feature
    return graph.inserting(len(graph.features), [Feature.create('Operation', kind, params)])


class SectionSketchCopyTest(unittest.TestCase):
    def setUp(self):
        from UI.model.feature_graph import FeatureGraph
        self.graph = _graph_geometry(FeatureGraph(), type='box', dimensions=[14., 12., 10.])

    def test_exact_annulus_profiles_and_hole_shape_are_preserved_on_a_frozen_plane(self):
        from UI.model.section_sketch_copy import prepare_section_sketch_copy

        basis = SectionPlane((10., -4., 7.), (1., 2., 3.), (0., -1., .667))
        plane = SectionParameters(angle_x=17., angle_y=-31.).orient(basis)
        location = cad.Plane(plane.origin, x_dir=plane.x_axis, z_dir=plane.normal).location
        contours = native(ring().moved(location), plane, unite=True)
        result = prepare_section_sketch_copy(self.graph, contours, combined=True)
        self.assertIs(result.base, self.graph)
        self.assertIs(result.graph.latest_solid, self.graph.latest_solid)
        self.assertEqual(len(result.graph.features), len(self.graph.features) + 2)
        self.assertEqual((result.region_count, result.curve_count), (1, 2))
        sketch = result.graph.results[result.sketch_id]
        self.assertEqual([entity['type'] for entity in sketch.entities], ['circle', 'circle'])
        area_profiles = sorted(round(profile.area / pi, 6) for profile in sketch.profiles)
        self.assertEqual(area_profiles, [4., 21.])
        np.testing.assert_allclose(tuple(sketch.plane.origin), plane.origin)
        np.testing.assert_allclose(tuple(sketch.plane.z_dir), plane.normal)
        archive_graph = result.graph.to_data()
        from UI.model.feature_graph import FeatureGraph
        replayed = FeatureGraph.from_data(archive_graph)
        self.assertEqual([entity['type'] for entity in replayed.results[result.sketch_id].entities],
                         ['circle', 'circle'])

    def test_multiple_bodies_require_explicit_one_body_or_union(self):
        from UI.model.section_sketch_copy import prepare_section_sketch_copy

        a = cad.Box(4., 4., 4.).solid()
        b = a.moved(cad.Pos(2., 0., 0.))
        contours = measure_sections([(0, 'One', a), (1, 'Two', b)], cut(),
                                   unite=True, include_contours=True).contours
        with self.assertRaisesRegex(ValueError, 'Select a body'):
            prepare_section_sketch_copy(self.graph, contours)
        one = prepare_section_sketch_copy(self.graph, contours, body=1)
        both = prepare_section_sketch_copy(self.graph, contours, combined=True)
        self.assertAlmostEqual(one.graph.results[one.sketch_id].profiles[0].area, 16.)
        self.assertAlmostEqual(both.graph.results[both.sketch_id].profiles[0].area, 24.)
        self.assertEqual(both.region_count, 1)


class LiveSectionEngineeringTest(unittest.TestCase):
    def setUp(self):
        from test_rendered_section import LiveSectionPanelTest

        self.fixture = LiveSectionPanelTest()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.layout = self.fixture.layout
        self.manager = self.fixture.manager
        self.sections = self.fixture.sections
        self.browser = self.fixture.browser
        self.plotter = self.fixture.plotter

    def replace_graph(self, graph):
        self.manager.install_parametric_graph(graph, preserve_camera=True)
        self.browser.refresh(self.manager)
        self.sections.refresh()

    def open(self):
        self.assertTrue(self.layout.inspect_solid_analysis('section'))
        return self.layout.active_operation_dialog

    def test_rebuilt_named_datum_moves_the_visual_and_lost_link_never_clips(self):
        graph = self.manager.parametric_graph
        frame = graph.features[-1]
        editor = self.open()
        found = editor.named_plane.findData(frame.id)
        self.assertGreater(found, 0)
        self.assertTrue(editor.choose_named_plane(found))
        self.assertFalse(editor.selecting_plane)
        self.assertEqual(editor.label, frame.name)
        self.assertEqual(editor.support, SectionSupport('datum', frame.id))
        editor.offset.setValue(-4.5)
        editor.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
        entry = self.sections.book.visible
        self.assertEqual(entry.support.identity, frame.id)
        self.assertAlmostEqual(self.sections.visual.plane.GetOrigin()[2], -.5)
        changed = graph.replacing(replace(frame, parameters={'origin': [0, 0, 5]}))
        self.replace_graph(changed)
        self.assertAlmostEqual(self.sections.visual.plane.GetOrigin()[2], .5)
        snapshot = SectionBook.load(self.sections.snapshot())
        self.assertEqual(snapshot.visible.plane.origin, (0., 0., 5.))
        self.replace_graph(changed.replacing(replace(frame, suppressed=True)))
        self.assertFalse(self.sections.visual.mappers)
        row = self.browser.groups['Analysis'].child(0)
        self.assertTrue(row.font(0).italic())
        self.assertIn('missing', row.toolTip(0))
        self.replace_graph(changed)
        self.assertFalse(row.font(0).italic())
        self.assertAlmostEqual(self.sections.visual.plane.GetOrigin()[2], .5)

    def test_model_face_link_moves_with_exact_body_and_hidden_body_keeps_reference(self):
        original = self.manager.parametric_graph
        editor = self.open()
        self.fixture.fixture.move((0., 0., 1.5))
        self.manager._on_click()
        self.assertEqual(editor.support.kind, 'face')
        editor.offset.setValue(-1.5)
        editor.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
        self.assertEqual(self.sections.book.visible.support.kind, 'face')
        self.assertAlmostEqual(self.sections.visual.plane.GetOrigin()[2], 0.)
        seed = original.features[0]
        updated = original.replacing(replace(seed, parameters={**seed.parameters, 'position': [5., 8., 2.]}))
        self.replace_graph(updated)
        self.assertIsNotNone(self.sections.visual.plane)
        snapshot = SectionBook.load(self.sections.snapshot())
        self.assertEqual(snapshot.visible.support, self.sections.book.visible.support)
        # A body color or hidden-state preview is not a lost topology reference.
        row = self.browser.groups['Analysis'].child(0)
        self.browser._set_object_checked(('body', 0), False)
        self.assertFalse(row.font(0).italic())
        self.browser._set_object_checked(('body', 0), True)
        resized = original.replacing(replace(seed, parameters={**seed.parameters, 'dimensions': [7., 4., 3.]}))
        self.replace_graph(resized)
        self.assertFalse(self.sections.visual.mappers)
        self.assertTrue(row.font(0).italic())

    def test_live_section_creates_one_undo_without_saving_pending_analysis(self):
        graph = self.manager.parametric_graph
        editor = self.open()
        editor.set_plane(SectionPlane.principal('XY'), 'XY')
        editor.measurement.setChecked(True)
        self.assertTrue(editor.measurement.measure())
        prior = len(self.manager.graph_undo)
        copy = self.sections.prepare_sketch(editor.measurement.results.contours, combined=False, body=0)
        self.assertTrue(self.sections.apply_sketch(copy))
        self.assertIsNone(self.layout.active_operation_dialog)
        self.assertFalse(self.sections.book.entries)
        self.assertIs(self.manager.parametric_graph, copy.graph)
        self.assertEqual(len(self.manager.graph_undo), prior + 1)
        self.assertEqual(self.manager.graph_undo[-1], graph.to_data())
        self.assertIs(self.manager.current_part, graph.latest_solid)
        self.assertAlmostEqual(self.manager.parametric_graph.results[copy.sketch_id].profiles[0].area, 24.)

    def test_station_source_survives_presentation_flags_but_not_angular_change(self):
        editor = self.open()
        editor.set_plane(SectionPlane.principal('XY'), 'XY')
        a = self.sections.station_source()
        self.assertIsNotNone(a)
        key = a[0]
        editor.offset.setValue(.5)
        editor.flip.setChecked(True)
        editor.hatch.setChecked(False)
        editor.flush_preview()
        self.assertEqual(self.sections.station_source()[0], key)
        editor.angle_y.setValue(30.)
        editor.flush_preview()
        self.assertNotEqual(self.sections.station_source()[0], key)
        self.browser._set_object_checked(('body', 0), False)
        self.assertIsNone(self.sections.station_source())
