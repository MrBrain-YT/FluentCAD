import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import zipfile

import build123d as cad
import numpy as np
from PySide6 import QtCore, QtTest, QtWidgets
import test_independent_sketch_projection as projection_fixture
import test_sketch_scene_constraints as native_fixture

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.project_to_surface import (closest_projection_on_cylinder, exact_projection_on_planar_face,
                                         intersection_curve_on_conical_face,
                                         exact_curve_projection_on_parallel_face,
                                         has_sketch_surface_projection_manifest, intersection_curve_on_cylindrical_face,
                                         intersection_curve_on_planar_face, intersection_curve_on_spherical_face,
                                         make_surface_projection, named_surface_projection_curves,
                                         named_surface_projection_lines)
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.sketch_lost_projections import (
    break_lost_projection, detach_sketch_links, lost_projections, relink_lost_projection,
)
from UI.model.sketch_projection_curves import projectable_sketch_curves


def model():
    stock = Feature.create('Stock', 'primitive', {'type': 'box', 'dimensions': ['width', 8, 'height']})
    above = Feature.create('Above', 'datum_plane', {'origin': [0, 0, 5]})
    source = Feature.create('Drawing', 'planar_sketch', {
        'points': {'a': [-2, 1], 'b': ['end', 1]},
        'entities': [{'type': 'line', 'points': ['a', 'b']}],
    }, above.id)
    plane = Feature.create('XY', 'datum_plane', {})
    sketch = Feature.create('Destination', 'planar_sketch', {'entities': []}, plane.id)
    graph = FeatureGraph([stock, above, source, plane, sketch], {'width': 12., 'height': 3., 'end': 2.})
    return stock, source, sketch, graph


def link_for(graph, stock, source, vector=None):
    shape = graph.results[stock.id]
    face_index = max(range(len(shape.faces())), key=lambda i: shape.faces()[i].center().Z)
    src = graph.results[source.id]
    key = named_surface_projection_lines(src)[0][0]
    link, _ = make_surface_projection(source.id, src, key, stock.id, shape, face_index, graph.body_names[stock.id], vector)
    return link


def endpoints(edge):
    return sorted(tuple(edge.position_at(t)) for t in (0., 1.))


class ProjectToSurfaceTest(unittest.TestCase):
    def test_lost_surface_projection_relinks_with_same_spatial_identity_and_mode(self):
        stock, source, dest, plain = model()
        replacement = Feature.create('New source', 'planar_sketch', {
            'points': {'a': [-2., 2.], 'b': [2., 2.]},
            'entities': [{'type': 'line', 'points': ['a', 'b']}],
        }, source.input_id)
        graph = plain.inserting(len(plain.features) - 1, [replacement])
        original = link_for(graph, stock, source)
        graph.edit(dest.id, parameters={'entities': [], 'links': [original]})
        broken = graph.without_features([source])
        before = broken.to_data()
        row, = lost_projections(broken, dest.id)
        self.assertTrue(row.surface_projection)
        self.assertTrue(row.can_relink)
        self.assertTrue(row.can_break)
        old_link_name = broken.results[dest.id].linked_edges[0][0]
        shape = broken.results[stock.id]
        face = max(range(len(shape.faces())), key=lambda i: shape.faces()[i].center().Z)
        new_sketch = broken.results[replacement.id]
        (name, _), = named_surface_projection_lines(new_sketch)

        def make(vector):
            return make_surface_projection(replacement.id, new_sketch, name, stock.id, shape, face,
                                           broken.body_names[stock.id], vector, link_id=row.identifier)

        with self.assertRaisesRegex(ValueError, 'keep the original'):
            relink_lost_projection(broken, dest.id, row.identifier, *make([0., 0., -1.]))
        repaired = relink_lost_projection(broken, dest.id, row.identifier, *make(None))
        self.assertEqual(broken.to_data(), before)
        self.assertFalse(lost_projections(repaired, dest.id))
        name, edge = repaired.results[dest.id].linked_edges[0]
        self.assertEqual(name, old_link_name)
        np.testing.assert_allclose(endpoints(edge), [(-2., 2., 1.5), (2., 2., 1.5)])

    def test_break_surface_link_keeps_model_space_curve_live_or_after_source_loss(self):
        stock, source, sketch, graph = model()
        link = link_for(graph, stock, source)
        graph.edit(sketch.id, parameters={'entities': [], 'links': [link]})
        original = graph.to_data()
        name, edge = graph.results[sketch.id].linked_edges[0]
        for parent in (None, source, stock):
            with self.subTest(parent=parent.name if parent else 'live'):
                candidate = graph if parent is None else graph.without_features([parent])
                snapshot = candidate.to_data()
                if parent is None:
                    frozen = detach_sketch_links(candidate, sketch.id, (link['id'],))
                else:
                    row, = lost_projections(candidate, sketch.id)
                    self.assertTrue(row.can_break)
                    self.assertIn(name, candidate.results[sketch.id].off_plane_edge_names)
                    frozen = break_lost_projection(candidate, sketch.id, row.identifier)
                self.assertEqual(candidate.to_data(), snapshot)
                self.assertFalse(lost_projections(frozen, sketch.id))

                # Delete both dependencies and reconstruct from the saved native geometry.
                independent = frozen.without_features([stock, source])
                reopened = FeatureGraph.from_data(independent.to_data())
                result = reopened.results[sketch.id]
                self.assertEqual(result.off_plane_edge_names, frozenset({name}))
                self.assertFalse(result.profiles)
                self.assertFalse(result.linked_edges)
                ((detached_name, curve),) = result.detached_edges
                self.assertEqual(detached_name, name)
                self.assertEqual(curve.geom_type, edge.geom_type)
                np.testing.assert_allclose(endpoints(curve), endpoints(edge), atol=1e-8)
                self.assertEqual([key for key, _ in projectable_sketch_curves(result)], [f'derived:{name}'])
        self.assertEqual(graph.to_data(), original)

    def test_native_circle_and_ellipse_translate_exactly_without_clipping(self):
        face = cad.Face(cad.Wire.make_rect(10, 8), [cad.Wire.make_circle(1)])
        plane = cad.Plane(origin=(0, 0, 6))
        circle = cad.Edge.make_circle(2., plane)
        down = exact_curve_projection_on_parallel_face(circle, (0., 0., 1.), face)
        self.assertEqual(down.geom_type, cad.GeomType.CIRCLE)
        self.assertTrue(down.is_closed)
        self.assertAlmostEqual(down.length, 4. * np.pi)
        ellipse = cad.Edge.make_ellipse(2.5, 2., plane)
        offset = exact_curve_projection_on_parallel_face(ellipse, (0., 0., 1.), face, [.5, 0., -6.])
        self.assertEqual(offset.geom_type, cad.GeomType.ELLIPSE)
        for t in (0., .22, .55, .75):
            np.testing.assert_allclose(tuple(offset.position_at(t)),
                                       np.array(tuple(ellipse.position_at(t))) + [.5, 0., -6.], atol=1.e-8)
        intersects_hole = circle.moved(cad.Pos(1.5, 0., 0.))
        with self.assertRaisesRegex(ValueError, 'outside holes'):
            exact_curve_projection_on_parallel_face(intersects_hole, (0., 0., 1.), face)
        with self.assertRaisesRegex(ValueError, 'parallel to the source sketch'):
            exact_curve_projection_on_parallel_face(circle, (0., 0., 1.), cad.Rot(20, 0, 0) * face)

    def test_associative_circle_projection_reopens_as_native_curve_and_recovers_parameter(self):
        stock = Feature.create('Stock', 'primitive', {'type': 'box', 'dimensions': [12., 10., 2.]})
        datum = Feature.create('Above', 'datum_plane', {'origin': [0., 0., 5.]})
        source = Feature.create('Circle', 'planar_sketch', {
            'points': {'center': [0., 0.]},
            'entities': [{'type': 'circle', 'center': 'center', 'radius': 'r'}],
        }, datum.id)
        plane = Feature.create('XY', 'datum_plane', {})
        dest = Feature.create('Arrival', 'planar_sketch', {'entities': []}, plane.id)
        graph = FeatureGraph([stock, datum, source, plane, dest], {'r': 1.5})
        faces = graph.latest_solid.faces()
        target = max(range(len(faces)), key=lambda i: faces[i].center().Z)
        (key, _), = named_surface_projection_curves(graph.results[source.id])
        link, _ = make_surface_projection(source.id, graph.results[source.id], key, stock.id, graph.latest_solid,
                                          target, graph.body_names[stock.id])
        self.assertEqual(link['direction_mode'], 'normal_curve')
        graph.edit(dest.id, parameters={'entities': [], 'links': [link]})
        name, edge = graph.results[dest.id].linked_edges[0]
        self.assertEqual(edge.geom_type, cad.GeomType.CIRCLE)
        self.assertAlmostEqual(edge.length, 3. * np.pi)
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'Circle projection.fcad'
            save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph)
            with zipfile.ZipFile(path) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 109)
            restored = load_snapshot(path, include_feature_graph=True)[-1]
        restored.set_parameters({'r': 2.})
        restored_name, rebuilt = restored.results[dest.id].linked_edges[0]
        self.assertEqual(restored_name, name)
        self.assertAlmostEqual(rebuilt.length, 4. * np.pi)

    def test_multi_target_projection_is_atomic_and_each_face_retains_its_own_link(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        stock, source, sketch, graph = model()
        before = graph.to_data()
        manager, _ = native_fixture.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        owner = projection_fixture.IndependentSketchProjectionTest.owner(self, manager)
        self.assertTrue(owner.start_sketch_surface_projection())
        panel, session = owner.sketch_modifier_panel, manager.sketch_modifier
        multi = panel.findChild(QtWidgets.QCheckBox, 'sketchProjectionMultipleFaces')
        self.assertIsNotNone(multi)
        multi.setChecked(True)
        (source_key, _), = named_surface_projection_lines(graph.results[source.id])
        with patch.object(session, '_picked_source', return_value=source_key):
            session.apply()
        faces = list(graph.results[stock.id].faces())
        top = max(range(len(faces)), key=lambda i: faces[i].center().Z)
        bottom = min(range(len(faces)), key=lambda i: faces[i].center().Z)
        invalid = next(i for i in range(len(faces)) if i not in (top, bottom))

        def click(index):
            with patch.object(session, '_picked_face', return_value=index):
                session.apply()

        click(top)
        click(bottom)
        self.assertEqual(len(session.preview), 2)
        self.assertEqual(manager.history_edit_graph.to_data(), before)
        click(invalid)
        self.assertFalse(session.confirm())
        self.assertEqual(manager.history_edit_graph.to_data(), before)
        self.assertFalse(session.preview_links)
        click(invalid)
        self.assertEqual(session.faces, [top, bottom])
        self.assertEqual(len(session.preview_links), 2)
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        result = manager.history_edit_graph.results[sketch.id]
        self.assertEqual(len(result.linked_edges), 2)
        self.assertEqual(len({name for name, _ in result.linked_edges}), 2)
        self.assertEqual(len({round(edge.position_at(.5).Z, 5) for _, edge in result.linked_edges}), 2)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), before)
        self.assertTrue(manager.redo_solid())
        self.assertEqual(len(manager.history_edit_graph.results[sketch.id].linked_edges), 2)

    def test_analytic_line_projection_respects_exact_trim_and_hole_and_vector_ray(self):
        face = cad.Face(cad.Wire.make_rect(8, 6), [cad.Wire.make_circle(1)])
        valid = cad.Edge.make_line((-3, 2, 6), (3, 2, 6))
        line = exact_projection_on_planar_face(valid, face)
        np.testing.assert_allclose(endpoints(line), [(-3., 2., 0.), (3., 2., 0.)])
        directed = exact_projection_on_planar_face(valid, face, [1, 0, -6])
        np.testing.assert_allclose(endpoints(directed), [(-2., 2., 0.), (4., 2., 0.)])
        for coordinates in (((-3, 0, 5), (3, 0, 5)), ((-5, 2, 5), (2, 2, 5))):
            with self.subTest(coordinates=coordinates), self.assertRaisesRegex(ValueError, 'trimmed face'):
                exact_projection_on_planar_face(cad.Edge.make_line(*coordinates), face)
        for vector, message in (([1, 0, 0], 'parallel'), ([0, 0, 1], 'behind'), ([0, 0, 0], 'nonzero')):
            with self.subTest(vector=vector), self.assertRaisesRegex(ValueError, message):
                exact_projection_on_planar_face(valid, face, vector)
        curved = next(side for side in cad.Solid.make_cylinder(3, 5).faces() if side.geom_type == cad.GeomType.CYLINDER)
        with self.assertRaisesRegex(ValueError, 'planar solid face'):
            exact_projection_on_planar_face(valid, curved)

    def test_rebuild_reopen_and_deletion_order_use_both_real_sources(self):
        stock, source, sketch, graph = model()
        link = link_for(graph, stock, source, [1, 0, -2])
        graph.edit(sketch.id, parameters={'entities': [], 'links': [link]})
        before = graph.results[sketch.id]
        name, line = before.linked_edges[0]
        self.assertIn(name, before.off_plane_edge_names)
        self.assertFalse(before.profiles)
        np.testing.assert_allclose(endpoints(line), [(-.25, 1, 1.5), (3.75, 1, 1.5)])
        self.assertEqual(graph.deletion_order(stock.id)[-1].id, sketch.id)
        self.assertEqual(graph.deletion_order(source.id)[-1].id, sketch.id)
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'Projection.fcad'
            save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph)
            restored = load_snapshot(path, include_feature_graph=True)[-1]
        restored.set_parameters({'width': 12, 'height': 4, 'end': 3})
        rebound_id, rebound = restored.results[sketch.id].linked_edges[0]
        self.assertEqual(rebound_id, name)
        np.testing.assert_allclose(endpoints(rebound), [(-.5, 1, 2), (4.5, 1, 2)])
        last_saved = restored.to_data()
        with self.assertRaisesRegex(ValueError, 'trimmed face'):
            restored.set_parameters({'width': 5, 'height': 4, 'end': 3})
        self.assertEqual(restored.to_data(), last_saved)

    def test_native_select_segment_then_face_vector_preview_cancel_apply_undo(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        stock, source, sketch, graph = model()
        manager, hover = native_fixture.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        owner = projection_fixture.IndependentSketchProjectionTest.owner(self, manager)
        original = graph.to_data()

        def open_tool():
            self.assertTrue(owner.start_sketch_surface_projection())
            panel = owner.sketch_modifier_panel
            mode = panel.findChild(QtWidgets.QComboBox)
            mode.setCurrentIndex(mode.findData('vector'))
            panel.numbers[0].setValue(1.)
            panel.numbers[2].setValue(-2.)
            hover(0, 1)
            manager._on_click()
            self.assertIsNotNone(manager.sketch_modifier.source)
            hover(0, 0)
            self.assertEqual(len(manager.sketch_modifier.preview), 1)
            manager._on_click()
            self.assertIsNotNone(manager.sketch_modifier.face)
            self.assertEqual(manager.history_edit_graph.to_data(), original)
            self.assertEqual(manager.sketch_modifier.preview_link['target_face']['feature_id'], stock.id)
            return panel

        panel = open_tool()
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        self.assertIsNone(manager.sketch_modifier)
        self.assertEqual(manager.history_edit_graph.to_data(), original)
        panel = open_tool()
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        result = manager.history_edit_graph.results[sketch.id]
        np.testing.assert_allclose(endpoints(result.linked_edges[0][1]), [(-.25, 1, 1.5), (3.75, 1, 1.5)])
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), original)
        self.assertTrue(manager.redo_solid())
        self.assertEqual(len(manager.history_edit_graph.results[sketch.id].linked_edges), 1)

    def test_closest_point_has_exact_generatrix_and_arc_and_rejects_ambiguous_cases(self):
        def side(solid):
            return next(face for face in solid.faces() if face.geom_type == cad.GeomType.CYLINDER)

        face = side(cad.Solid.make_cylinder(3, 5))
        result = closest_projection_on_cylinder(cad.Edge.make_line((6, 8, 1), (6, 8, 4)), face)
        np.testing.assert_allclose(endpoints(result), [(1.8, 2.4, 1), (1.8, 2.4, 4)])
        arc = closest_projection_on_cylinder(cad.Edge.make_line((-4, 4, 2), (4, 4, 2)), face)
        self.assertEqual(arc.geom_type, cad.GeomType.CIRCLE)
        self.assertAlmostEqual(arc.length, 3 * np.pi / 2)
        np.testing.assert_allclose(tuple(arc.position_at(.5)), (0., 3., 2.), atol=1e-8)
        shifted = side(cad.Solid.make_cylinder(3, 5, plane=cad.Plane(origin=(7, -4, 12), z_dir=(1, 0, 0))))
        exact = closest_projection_on_cylinder(cad.Edge.make_line((8, 2, 20), (11, 2, 20)), shifted)
        np.testing.assert_allclose(endpoints(exact), [(8, -2.2, 14.4), (11, -2.2, 14.4)], atol=1.e-8)
        for pts, reason in (
                (((0, 0, 1), (0, 0, 4)), 'ambiguous'),
                (((-4, 0, 2), (4, 0, 2)), 'ambiguous'),
                (((4, 0, 2), (6, 0, 2)), 'point, not a curve'),
                (((5, 1, 1), (7, 2, 4)), 'parallel or perpendicular'),
                (((5, 1, -.02), (5, 1, 4)), 'between the cylindrical rims')):
            with self.subTest(pts=pts), self.assertRaisesRegex(ValueError, reason):
                closest_projection_on_cylinder(cad.Edge.make_line(*pts), face)
        with self.assertRaisesRegex(ValueError, 'not a sector'):
            closest_projection_on_cylinder(cad.Edge.make_line((5, 1, 1), (5, 1, 4)),
                                           side(cad.Solid.make_cylinder(3, 5, angle=180)))

    def test_trimmed_cylindrical_closest_projection_uses_finite_rims_and_sector_boundaries(self):
        from UI.model.project_to_surface import closest_projection_on_trimmed_cylinder

        def side(solid):
            return next(face for face in solid.faces() if face.geom_type == cad.GeomType.CYLINDER)

        full = side(cad.Solid.make_cylinder(3, 5))
        line = cad.Edge.make_line((6, 8, 8), (6, 8, -2))
        clipped = closest_projection_on_trimmed_cylinder(line, full)
        np.testing.assert_allclose([tuple(clipped.position_at(t)) for t in (0., 1.)],
                                   [(1.8, 2.4, 5), (1.8, 2.4, 0)], atol=1e-8)
        chord = cad.Edge.make_line((-4, 4, 8), (4, 4, 8))
        arc = closest_projection_on_trimmed_cylinder(chord, full)
        self.assertAlmostEqual(arc.length, 3 * np.pi / 2)
        np.testing.assert_allclose(tuple(arc.position_at(.5)), (0., 3., 5.), atol=1e-8)
        sector = side(cad.Solid.make_cylinder(3, 5, angle=90))
        outside = cad.Edge.make_line((-5, 2, 1), (-5, 2, 8))
        clipped = closest_projection_on_trimmed_cylinder(outside, sector)
        np.testing.assert_allclose(endpoints(clipped), [(0, 3, 1), (0, 3, 5)], atol=1e-8)
        inside = cad.Edge.make_line((4, 4, 2), (4, 4, 4))
        result = closest_projection_on_trimmed_cylinder(inside, sector)
        axial = 3. / np.sqrt(2.)
        np.testing.assert_allclose(endpoints(result), [(axial, axial, 2), (axial, axial, 4)], atol=1e-8)
        with self.assertRaisesRegex(ValueError, 'ambiguous between'):
            closest_projection_on_trimmed_cylinder(cad.Edge.make_line((-5, -5, 1), (-5, -5, 4)), sector)
        with self.assertRaisesRegex(ValueError, 'nondegenerate curve'):
            closest_projection_on_trimmed_cylinder(cad.Edge.make_line((6, 8, 6), (6, 8, 9)), full)

    def test_transverse_chord_on_sector_clips_arc_at_generator_and_rim(self):
        from UI.model.project_to_surface import closest_projection_arc_on_sector

        solid = cad.Solid.make_cylinder(3, 5, angle=90)
        sector = next(face for face in solid.faces() if face.geom_type == cad.GeomType.CYLINDER)
        chord = cad.Edge.make_line((-4, 4, 9), (4, 4, 9))
        arc = closest_projection_arc_on_sector(chord, sector)
        radial = 3. / np.sqrt(2.)
        np.testing.assert_allclose(endpoints(arc), [(0., 3., 5.), (radial, radial, 5.)], atol=1e-8)
        self.assertAlmostEqual(arc.length, 3. * np.pi / 4.)
        reversed_arc = closest_projection_arc_on_sector(cad.Edge.make_line((4, 4, -2), (-4, 4, -2)), sector)
        np.testing.assert_allclose([tuple(reversed_arc.position_at(t)) for t in (0., 1.)],
                                   [(radial, radial, 0.), (0., 3., 0.)], atol=1e-8)

        for points, error in (
                (((-5, -2, 1), (-2, -5, 1)), 'ambiguous between'),
                (((-3, 0, 1), (3, 0, 1)), 'reaches the cylinder axis'),
                (((-6, 2, 1), (-4, 4, 1)), 'nondegenerate curve'),
                (((-4, 4, 4), (4, 4, 3)), 'parallel or perpendicular')):
            with self.subTest(points=points), self.assertRaisesRegex(ValueError, error):
                closest_projection_arc_on_sector(cad.Edge.make_line(*points), sector)

    def test_sector_arc_association_reopens_at_v192(self):
        from UI.model.legacy_conversion import encode_body
        from UI.model.project_to_surface import CLOSEST_CYLINDER_SECTOR_ARC

        sector = cad.Solid.make_cylinder(3., 5., angle=90.)
        stock = Feature.create('Sector', 'frozen_body', {'brep': encode_body(sector)})
        datum = Feature.create('Source plane', 'datum_plane', {'origin': [0, 0, 9]})
        chord = Feature.create('Chord', 'planar_sketch', {
            'points': {'a': [-4., 4.], 'b': [4., 4.]},
            'entities': [{'type': 'line', 'points': ['a', 'b']}],
        }, datum.id)
        base = FeatureGraph([stock, datum, chord])
        face_idx = next(i for i, face in enumerate(base.latest_solid.faces())
                        if face.geom_type == cad.GeomType.CYLINDER)
        (curve, _), = named_surface_projection_lines(base.results[chord.id])
        link, geometry = make_surface_projection(chord.id, base.results[chord.id], curve, stock.id,
                                                  base.latest_solid, face_idx, base.body_names[stock.id], closest=True)
        self.assertEqual(link['direction_mode'], CLOSEST_CYLINDER_SECTOR_ARC)
        relinked, _ = make_surface_projection(
            chord.id, base.results[chord.id], curve, stock.id, base.latest_solid, face_idx,
            base.body_names[stock.id], closest=True, link_id=link['id'], preserve_sector_arc=True)
        self.assertEqual(link, relinked)
        dest = Feature.create('Destination', 'planar_sketch', {'entities': [], 'links': [link]}, datum.id)
        graph = base.inserting(len(base.features), [dest])
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'Sector projection.fcad'
            save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph)
            with zipfile.ZipFile(path) as archive:
                manifest = json.loads(archive.read('manifest.json'))
            self.assertEqual(manifest['version'], 192)
            *_, restored = load_snapshot(path, include_feature_graph=True)
        (name, rim_arc), = restored.results[dest.id].linked_edges
        self.assertEqual(name, link['id'] + ':arc')
        np.testing.assert_allclose(endpoints(rim_arc), endpoints(geometry.edges[0][1]), atol=1e-8)

    def test_rim_arc_association_reopens_at_v186(self):
        from UI.model.project_to_surface import CLOSEST_CYLINDER_TRIM, named_surface_projection_lines

        cyl = Feature.create('Cylinder', 'primitive', {'type': 'cylinder', 'dimensions': [3., 6.]})
        datum = Feature.create('Source plane', 'datum_plane', {'origin': [0, 0, 12]})
        chord = Feature.create('Chord', 'planar_sketch', {
            'points': {'a': [-4., 4.], 'b': [4., 4.]},
            'entities': [{'type': 'line', 'points': ['a', 'b']}],
        }, datum.id)
        base = FeatureGraph([cyl, datum, chord])
        face_idx = next(i for i, face in enumerate(base.latest_solid.faces())
                        if face.geom_type == cad.GeomType.CYLINDER)
        (curve, _), = named_surface_projection_lines(base.results[chord.id])
        link, _ = make_surface_projection(chord.id, base.results[chord.id], curve, cyl.id,
                                          base.latest_solid, face_idx, base.body_names[cyl.id], closest=True)
        self.assertEqual(link['direction_mode'], CLOSEST_CYLINDER_TRIM)
        dest = Feature.create('Destination', 'planar_sketch', {'entities': [], 'links': [link]}, datum.id)
        graph = base.inserting(len(base.features), [dest])
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'Rim projection.fcad'
            save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph)
            with zipfile.ZipFile(path) as archive:
                manifest = json.loads(archive.read('manifest.json'))
            self.assertEqual(manifest['version'], 186)
            *_, restored = load_snapshot(path, include_feature_graph=True)
        (name, rim_arc), = restored.results[dest.id].linked_edges
        self.assertEqual(name, link['id'] + ':arc')
        np.testing.assert_allclose(tuple(rim_arc.position_at(.5)),
                                   (0., 3., graph.latest_solid.bounding_box().max.Z), atol=1e-8)

    def test_spherical_closest_point_has_exact_great_circle_and_replays_named_link(self):
        from UI.model.project_to_surface import closest_projection_on_sphere, named_surface_projection_lines

        def side(solid):
            return next(face for face in solid.faces() if face.geom_type == cad.GeomType.SPHERE)

        center = np.array([3., 4., 7.])
        spherical_face = side(cad.Solid.make_sphere(5., plane=cad.Plane(origin=tuple(center))))
        a, b = center + (-4., 4., 0.), center + (4., 4., 0.)
        arc = closest_projection_on_sphere(cad.Edge.make_line(tuple(a), tuple(b)), spherical_face)
        self.assertAlmostEqual(arc.length, 5. * np.pi / 2.)
        np.testing.assert_allclose(tuple(arc.position_at(.5)), (3., 9., 7.), atol=1.e-9)
        for t in (0., .14, .72, 1.):
            self.assertAlmostEqual(np.linalg.norm(np.asarray(tuple(arc.position_at(t))) - center), 5.)
        with self.assertRaisesRegex(ValueError, 'sphere center'):
            closest_projection_on_sphere(cad.Edge.make_line((1., 4., 7.), (7., 4., 7.)), spherical_face)
        with self.assertRaisesRegex(ValueError, 'point, not a curve'):
            closest_projection_on_sphere(cad.Edge.make_line((3., 5., 7.), (3., 7., 7.)), spherical_face)
        cap = side(cad.Solid.make_sphere(5., angle1=0., angle2=90.))
        with self.assertRaisesRegex(ValueError, 'sector or cap'):
            closest_projection_on_sphere(cad.Edge.make_line((-4., 4., 0.), (4., 4., 0.)), cap)

        ball = Feature.create('Sphere', 'primitive', {'type': 'sphere', 'dimensions': [5.]})
        datum = Feature.create('Source plane', 'datum_plane', {'origin': [0, 0, 1]})
        chord = Feature.create('Chord', 'planar_sketch', {
            'points': {'a': [-4., 2.], 'b': [4., 2.]},
            'entities': [{'type': 'line', 'points': ['a', 'b']}],
        }, datum.id)
        initial = FeatureGraph([ball, datum, chord])
        face_idx = next(i for i, face in enumerate(initial.latest_solid.faces())
                        if face.geom_type == cad.GeomType.SPHERE)
        (curve, _), = named_surface_projection_lines(initial.results[chord.id])
        link, _ = make_surface_projection(chord.id, initial.results[chord.id], curve, ball.id,
                                          initial.latest_solid, face_idx, initial.body_names[ball.id], closest=True)
        self.assertEqual(link['direction_mode'], 'closest_sphere')
        dest = Feature.create('Destination', 'planar_sketch', {'entities': [], 'links': [link]}, datum.id)
        graph = initial.inserting(len(initial.features), [dest])
        witness = graph.results[dest.id].linked_edges[0][1]
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'Sphere projection.fcad'
            save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph)
            with zipfile.ZipFile(path) as archive:
                manifest = json.loads(archive.read('manifest.json'))
            self.assertEqual(manifest['version'], 107)
            *_, restored = load_snapshot(path, include_feature_graph=True)
        self.assertAlmostEqual(restored.results[dest.id].linked_edges[0][1].length, witness.length)

    def test_native_closest_arc_previews_applies_undoes_and_reopens_exactly(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        cylinder = Feature.create('Cylinder', 'primitive', {'type': 'cylinder', 'dimensions': ['r', 6]})
        datum = Feature.create('Source plane', 'datum_plane', {'origin': [0, 0, 1]})
        source = Feature.create('Chord', 'planar_sketch', {
            'points': {'a': [-4, 2], 'b': [4, 2]},
            'entities': [{'type': 'line', 'points': ['a', 'b']}],
        }, datum.id)
        plane = Feature.create('Target plane', 'datum_plane', {})
        sketch = Feature.create('Destination', 'planar_sketch', {'entities': []}, plane.id)
        graph = FeatureGraph([cylinder, datum, source, plane, sketch], {'r': 3.})
        original = graph.to_data()
        manager, _ = native_fixture.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        owner = projection_fixture.IndependentSketchProjectionTest.owner(self, manager)
        manager.plotter.view_xz()
        manager.plotter.camera.parallel_scale = 8
        manager.plotter.render()

        def click(x, y, z):
            renderer = manager.plotter.renderer
            renderer.SetWorldPoint(x, y, z, 1.)
            renderer.WorldToDisplay()
            px, py, _ = renderer.GetDisplayPoint()
            manager.plotter.iren.interactor.SetEventPosition(round(px), round(py))
            manager._on_hover()
            manager._on_click()

        self.assertTrue(owner.start_sketch_surface_projection())
        panel = owner.sketch_modifier_panel
        mode = panel.findChild(QtWidgets.QComboBox)
        mode.setCurrentIndex(mode.findData('closest'))
        self.assertTrue(all(not field.isEnabled() for field in panel.numbers))
        click(3.7, 2, 1)
        self.assertIsNotNone(manager.sketch_modifier.source)
        click(0, -3, .25)
        self.assertEqual(len(manager.sketch_modifier.preview), 1)
        self.assertEqual(manager.sketch_modifier.preview_link['direction_mode'], 'closest')
        self.assertEqual(manager.history_edit_graph.to_data(), original)
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        made = manager.history_edit_graph
        name, arc = made.results[sketch.id].linked_edges[0]
        self.assertIn(name, made.results[sketch.id].off_plane_edge_names)
        self.assertFalse(made.results[sketch.id].profiles)
        self.assertEqual(arc.geom_type, cad.GeomType.CIRCLE)
        np.testing.assert_allclose(tuple(arc.position_at(.5)), (0, 3, 1), atol=1e-8)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), original)
        self.assertTrue(manager.redo_solid())
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'Closest.fcad'
            save_snapshot(path, made.latest_solid, [], [], feature_graph=made)
            with zipfile.ZipFile(path) as archive:
                manifest = json.loads(archive.read('manifest.json'))
            self.assertEqual(manifest['version'], 94)
            self.assertTrue(has_sketch_surface_projection_manifest(manifest, 'closest'))
            restored = load_snapshot(path, include_feature_graph=True)[-1]
            downgraded = path.with_name('Mislabeled.fcad')
            with zipfile.ZipFile(path) as old, zipfile.ZipFile(downgraded, 'w') as new:
                # Use a supported older archive version, so this tests the
                # feature capability gate instead of the format whitelist.
                manifest['version'] = 79
                for item in old.namelist():
                    new.writestr(item, json.dumps(manifest) if item == 'manifest.json' else old.read(item))
            with self.assertRaisesRegex(ValueError, 'Unsupported surface projection archive data'):
                load_snapshot(downgraded, include_feature_graph=True)
        restored.set_parameters({'r': 3.5})
        rebound_name, rebound = restored.results[sketch.id].linked_edges[0]
        self.assertEqual(name, rebound_name)
        np.testing.assert_allclose(tuple(rebound.position_at(.5)), (0, 3.5, 1), atol=1e-8)

    def test_intersection_curve_clips_to_tilted_face_and_rejects_split_geometry(self):
        support = cad.Face(cad.Wire.make_rect(8, 6), [cad.Wire.make_circle(1)])
        inclined = cad.Rot(45, 0, 0) * support
        line = cad.Edge.make_line((-7, 1.5, 6), (7, 1.5, 6))
        result = intersection_curve_on_planar_face(line, (0, 0, 1), inclined)
        np.testing.assert_allclose(endpoints(result), [(-4, 1.5, 1.5), (4, 1.5, 1.5)], atol=1e-8)
        reverse = intersection_curve_on_planar_face(line, (0, 0, -1), inclined)
        np.testing.assert_allclose(endpoints(reverse), endpoints(result))
        self.assertAlmostEqual(result.length, 8.)
        split = cad.Edge.make_line((-5, 0, 6), (5, 0, 6))
        with self.assertRaisesRegex(ValueError, 'connected segment'):
            intersection_curve_on_planar_face(split, (0, 0, 1), inclined)
        with self.assertRaisesRegex(ValueError, 'parallel'):
            intersection_curve_on_planar_face(split, (1, 0, 0), inclined)
        with self.assertRaises(ValueError):
            intersection_curve_on_planar_face(line, (0, 0, 1), cad.Pos(40, 0, 0) * inclined)

    def test_intersection_curve_returns_exact_closed_circle_and_oblique_ellipse(self):
        def side(solid):
            return next(face for face in solid.faces() if face.geom_type == cad.GeomType.CYLINDER)

        face = side(cad.Solid.make_cylinder(3., 10.))
        normal = (0., 1., 0.)
        flat = cad.Edge.make_line((-4., -8., 5.), (4., -8., 5.))
        tilted = cad.Edge.make_line((-4., -8., 3.), (4., -8., 7.))
        radius = 3.
        circle = intersection_curve_on_cylindrical_face(flat, normal, face)
        self.assertEqual(circle.geom_type, cad.GeomType.CIRCLE)
        self.assertTrue(circle.is_closed)
        self.assertAlmostEqual(circle.length, 2. * np.pi * radius)
        ellipse = intersection_curve_on_cylindrical_face(tilted, normal, face)
        self.assertEqual(ellipse.geom_type, cad.GeomType.ELLIPSE)
        self.assertTrue(ellipse.is_closed)
        for t in (0., .14, .25, .48, .67, .75, .93):
            x, y, z = tuple(ellipse.position_at(t))
            self.assertAlmostEqual(x * x + y * y, radius ** 2)
            self.assertAlmostEqual(z, 5. + .5 * x)
        for segment, reason in (
                (cad.Edge.make_line((-2., 0., 5.), (2., 0., 5.)), 'too short'),
                (cad.Edge.make_line((-4., 0., 7.), (4., 0., 11.)), 'between'),
                (cad.Edge.make_line((1., 0., 2.), (1., 0., 8.)), 'run parallel')):
            with self.assertRaisesRegex(ValueError, reason):
                intersection_curve_on_cylindrical_face(segment, normal, face)
        with self.assertRaisesRegex(ValueError, 'complete cylindrical side'):
            intersection_curve_on_cylindrical_face(flat, normal, side(cad.Solid.make_cylinder(3., 10., angle=180)))

    def test_cylindrical_intersection_rebuilds_using_both_sources_and_reopens(self):
        stock = Feature.create('Stock', 'primitive', {'type': 'cylinder', 'dimensions': ['r', 12.]})
        datum = Feature.create('XZ at section', 'datum_plane', {
            'origin': [0., -5., 2.], 'normal': [0., 1., 0.], 'x_dir': [1., 0., 0.],
        })
        source = Feature.create('Strip segment', 'planar_sketch', {
            'points': {'a': [-5., 0.], 'b': [5., 0.]},
            'entities': [{'type': 'line', 'points': ['a', 'b']}],
        }, datum.id)
        target_plane = Feature.create('XY', 'datum_plane', {})
        sketch = Feature.create('Section', 'planar_sketch', {'entities': []}, target_plane.id)
        graph = FeatureGraph([stock, datum, source, target_plane, sketch], {'r': 3.})
        shape = graph.results[stock.id]
        index = next(i for i, face in enumerate(shape.faces()) if face.geom_type == cad.GeomType.CYLINDER)
        (key, _), = named_surface_projection_lines(graph.results[source.id])
        link, _ = make_surface_projection(source.id, graph.results[source.id], key, stock.id, shape, index,
                                          graph.body_names[stock.id], intersection=True)
        self.assertEqual(link['direction_mode'], 'intersection_cylinder')
        graph.edit(sketch.id, parameters={'entities': [], 'links': [link]})
        name, section = graph.results[sketch.id].linked_edges[0]
        self.assertIn(name, graph.results[sketch.id].off_plane_edge_names)
        self.assertAlmostEqual(section.length, 6. * np.pi)
        for dependency in (source, stock):
            self.assertEqual(graph.deletion_order(dependency.id)[-1].id, sketch.id)
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'Cylindrical section.fcad'
            save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph)
            with zipfile.ZipFile(path) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 108)
            restored = load_snapshot(path, include_feature_graph=True)[-1]
        restored.set_parameters({'r': 3.5})
        rebound_name, rebound = restored.results[sketch.id].linked_edges[0]
        self.assertEqual(rebound_name, name)
        self.assertAlmostEqual(rebound.length, 7. * np.pi)

    def test_spherical_intersection_returns_exact_full_circle_or_one_contiguous_arc(self):
        solid = cad.Solid.make_sphere(5., plane=cad.Plane(origin=(3., 4., 7.)))
        face = next(face for face in solid.faces() if face.geom_type == cad.GeomType.SPHERE)
        normal = (0., 0., 1.)
        circle = intersection_curve_on_spherical_face(cad.Edge.make_line((-2., 1., 0.), (8., 1., 0.)),
                                                       normal, face)
        self.assertTrue(circle.is_closed)
        self.assertAlmostEqual(circle.length, 8. * np.pi)
        arc = intersection_curve_on_spherical_face(cad.Edge.make_line((-2., 1., 0.), (3., 1., 0.)), normal, face)
        self.assertFalse(arc.is_closed)
        self.assertAlmostEqual(arc.length, 4. * np.pi)
        for t in (0., .15, .5, .66, 1.):
            point = np.asarray(tuple(arc.position_at(t)))
            self.assertAlmostEqual(np.linalg.norm(point - [3., 4., 7.]), 5.)
            self.assertAlmostEqual(point[1], 1.)
            self.assertLessEqual(point[0], 3. + 1.e-8)
        with self.assertRaisesRegex(ValueError, 'two separate arcs'):
            intersection_curve_on_spherical_face(cad.Edge.make_line((2., 1., 0.), (4., 1., 0.)), normal, face)
        with self.assertRaisesRegex(ValueError, 'tangent'):
            intersection_curve_on_spherical_face(cad.Edge.make_line((-2., 9., 0.), (8., 9., 0.)), normal, face)

    def test_spherical_intersection_link_rebuild_and_snapshot(self):
        ball = Feature.create('Sphere', 'primitive', {'type': 'sphere', 'dimensions': ['r']})
        datum = Feature.create('Above', 'datum_plane', {'origin': [0, 0, 8]})
        chord = Feature.create('Chord', 'planar_sketch', {
            'points': {'a': [-8., 3.], 'b': [8., 3.]},
            'entities': [{'type': 'line', 'points': ['a', 'b']}],
        }, datum.id)
        base = FeatureGraph([ball, datum, chord], {'r': '5'})
        face = next(i for i, item in enumerate(base.latest_solid.faces()) if item.geom_type == cad.GeomType.SPHERE)
        (key, _), = named_surface_projection_lines(base.results[chord.id])
        link, _ = make_surface_projection(chord.id, base.results[chord.id], key, ball.id, base.latest_solid, face,
                                          base.body_names[ball.id], intersection=True)
        self.assertEqual(link['direction_mode'], 'intersection_sphere')
        dest = Feature.create('Section', 'planar_sketch', {'entities': [], 'links': [link]}, datum.id)
        graph = base.inserting(len(base.features), [dest])
        name, section = graph.results[dest.id].linked_edges[0]
        self.assertAlmostEqual(section.length, 8. * np.pi)
        self.assertIn(name, graph.results[dest.id].off_plane_edge_names)
        with TemporaryDirectory() as loc:
            path = Path(loc) / 'spherical-section.fcad'
            save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph)
            with zipfile.ZipFile(path) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 135)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
        reopened.set_parameters({'r': '6'})
        current_name, current_section = reopened.results[dest.id].linked_edges[0]
        self.assertEqual(current_name, name)
        self.assertAlmostEqual(current_section.length, 2. * np.pi * np.sqrt(27.))

    def test_complete_frustum_strip_emits_native_circle_and_oblique_ellipse(self):
        def side(solid):
            return next(face for face in solid.faces() if face.geom_type == cad.GeomType.CONE)

        stock = cad.Cone(6., 2., 12.)
        low, high = stock.bounding_box().min.Z, stock.bounding_box().max.Z
        mid = (low + high) / 2.
        face = side(stock)
        cross = (0., 1., 0.)
        flat = cad.Edge.make_line((-9., -10., mid), (9., -10., mid))
        circle = intersection_curve_on_conical_face(flat, cross, face)
        self.assertEqual(circle.geom_type, cad.GeomType.CIRCLE)
        self.assertTrue(circle.is_closed)
        self.assertAlmostEqual(circle.radius, 4.)
        oblique = cad.Edge.make_line((-9., -10., mid - 1.8), (9., -10., mid + 1.8))
        ellipse = intersection_curve_on_conical_face(oblique, cross, face)
        self.assertEqual(ellipse.geom_type, cad.GeomType.ELLIPSE)
        self.assertTrue(ellipse.is_closed)
        for t in (0., .1, .25, .48, .67, .75, .93):
            x, y, z = tuple(ellipse.position_at(t))
            radius = 6. - 4. * (z - low) / (high - low)
            self.assertAlmostEqual(x * x + y * y, radius ** 2, places=7)
            self.assertAlmostEqual(z, mid + .2 * x, places=7)
        for segment, reason in (
                (cad.Edge.make_line((-1., 0., mid), (1., 0., mid)), 'too short'),
                (cad.Edge.make_line((-9., 0., high - 2.), (9., 0., high + 1.6)), 'between'),
                (cad.Edge.make_line((1., 0., low + 1.), (1., 0., high - 1.)), 'closed elliptical')):
            with self.assertRaisesRegex(ValueError, reason):
                intersection_curve_on_conical_face(segment, cross, face)
        with self.assertRaisesRegex(ValueError, 'complete conical side'):
            intersection_curve_on_conical_face(flat, cross, side(cad.Cone(6., 0., 12.)))

    def test_conical_intersection_reopens_and_keeps_identity_after_source_edit(self):
        stock = Feature.create('Stock', 'primitive', {'type': 'cone', 'dimensions': [6., 2., 12.]})
        datum = Feature.create('Curtain plane', 'datum_plane', {
            'origin': [0., -8., 1.], 'normal': [0., 1., 0.], 'x_dir': [1., 0., 0.],
        })
        source = Feature.create('Strip segment', 'planar_sketch', {
            'points': {'a': [-8., 0.], 'b': [8., 0.]},
            'entities': [{'type': 'line', 'points': ['a', 'b']}],
        }, datum.id)
        plane = Feature.create('Destination plane', 'datum_plane', {})
        graph = FeatureGraph([stock, datum, source, plane])
        shape = graph.latest_solid
        index = next(i for i, face in enumerate(shape.faces()) if face.geom_type == cad.GeomType.CONE)
        (key, _), = named_surface_projection_lines(graph.results[source.id])
        link, _ = make_surface_projection(source.id, graph.results[source.id], key, stock.id, shape, index,
                                          graph.body_names[stock.id], intersection=True)
        self.assertEqual(link['direction_mode'], 'intersection_cone')
        dest = Feature.create('Conical section', 'planar_sketch', {'entities': [], 'links': [link]}, plane.id)
        graph = graph.inserting(len(graph.features), [dest])
        name, section = graph.results[dest.id].linked_edges[0]
        self.assertAlmostEqual(section.radius, 4. - 1. / 3.)
        self.assertIn(name, graph.results[dest.id].off_plane_edge_names)
        with TemporaryDirectory() as loc:
            path = Path(loc, 'conical-section.fcad')
            save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph)
            with zipfile.ZipFile(path) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 170)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
        reopened.edit(datum.id, parameters={**datum.parameters, 'origin': [0., -8., 2.]})
        new_name, current = reopened.results[dest.id].linked_edges[0]
        self.assertEqual(new_name, name)
        self.assertAlmostEqual(current.radius, 4. - 2. / 3.)

    def test_native_intersection_curve_clips_rebuilds_and_reopens_separately_from_projection(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        stock, source, sketch, graph = model()
        graph.set_parameters({'width': 3., 'height': 3., 'end': 2.})
        original = graph.to_data()
        manager, hover = native_fixture.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        owner = projection_fixture.IndependentSketchProjectionTest.owner(self, manager)

        def select():
            self.assertTrue(owner.start_sketch_surface_projection(intersection=True))
            panel = owner.sketch_modifier_panel
            self.assertEqual(panel.windowTitle(), 'Intersection Curve')
            self.assertEqual(panel.apply_button.text(), 'Apply Intersection')
            hover(0, 1)
            manager._on_click()
            hover(0, 0)
            manager._on_click()
            self.assertEqual(manager.sketch_modifier.preview_link['direction_mode'], 'intersection')
            self.assertEqual(manager.history_edit_graph.to_data(), original)
            return panel

        panel = select()
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        self.assertEqual(manager.history_edit_graph.to_data(), original)
        panel = select()
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        made = manager.history_edit_graph
        name, edge = made.results[sketch.id].linked_edges[0]
        np.testing.assert_allclose(endpoints(edge), [(-1.5, 1, 1.5), (1.5, 1, 1.5)])
        self.assertIn(name, made.results[sketch.id].off_plane_edge_names)
        self.assertFalse(made.results[sketch.id].profiles)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), original)
        self.assertTrue(manager.redo_solid())
        self.assertEqual(made.deletion_order(stock.id)[-1].id, sketch.id)
        self.assertEqual(made.deletion_order(source.id)[-1].id, sketch.id)
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'Intersection.fcad'
            save_snapshot(path, made.latest_solid, [], [], feature_graph=made)
            with zipfile.ZipFile(path) as archive:
                manifest = json.loads(archive.read('manifest.json'))
                self.assertEqual(manifest['version'], 95)
            restored = load_snapshot(path, include_feature_graph=True)[-1]
        restored.set_parameters({'width': 4.5, 'height': 4, 'end': 2.})
        rebound_name, rebound = restored.results[sketch.id].linked_edges[0]
        self.assertEqual(name, rebound_name)
        np.testing.assert_allclose(endpoints(rebound), [(-2, 1, 2), (2, 1, 2)])

    def test_manifest_capability_detects_real_archives_in_all_graph_slots(self):
        stock, source, sketch, plain = model()
        changed = FeatureGraph.from_data(plain.to_data())
        changed.edit(sketch.id, parameters={'entities': [], 'links': [link_for(changed, stock, source)]})
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'Projection.fcad'
            for location in ('plain', 'live', 'undo', 'redo', 'draft'):
                kwargs = {'feature_graph': changed if location == 'live' else plain}
                if location in ('undo', 'redo'):
                    kwargs['graph_history'] = {key: [changed.to_data()] if key == location else [] for key in ('undo', 'redo')}
                if location == 'draft':
                    kwargs['sketch_draft'] = {'graph': changed.to_data(), 'sketch_id': sketch.id, 'is_new': False}
                save_snapshot(path, plain.latest_solid, [], [], **kwargs)
                with zipfile.ZipFile(path) as archive:
                    manifest = json.loads(archive.read('manifest.json'))
                self.assertEqual(has_sketch_surface_projection_manifest(manifest), location != 'plain')
                if location != 'plain':
                    self.assertEqual(manifest['version'], 21)


class AdvancedProjectionArchiveTest(unittest.TestCase):
    def test_highest_projection_capability_applies_in_live_undo_redo_and_draft(self):
        from UI.model.snapshot import _advanced_projection_archive_version

        def graph(*links):
            return {'features': [{'kind': 'planar_sketch', 'parameters': {'links': list(links)}}]}

        def projection(mode):
            return {'operation': 'project_surface', 'direction_mode': mode}

        origin = {'operation': 'project', 'kind': 'component_origin'}
        cases = (
            (94, {'feature_graph': graph(projection('closest'))}),
            (96, {'graph_history': {'undo': [graph(origin), graph(projection('intersection'))]}}),
            (109, {'feature_graph': graph(origin), 'sketch_draft': {'graph': graph(projection('vector_curve'))}}),
            (143, {'graph_history': {'undo': [graph(projection('intersection_sphere'))],
                                     'redo': [graph(projection('closest_circle_cylinder'))]}}),
            (170, {'feature_graph': graph(projection('closest_circle_cylinder')),
                   'sketch_draft': {'graph': graph(projection('intersection_cone'))}}),
        )
        for expected, data in cases:
            with self.subTest(version=expected):
                self.assertEqual(_advanced_projection_archive_version(data), expected)
