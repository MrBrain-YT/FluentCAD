"""A moving compact plate either retains all directed branches or loses the whole group."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad
from PySide6 import QtCore, QtTest, QtWidgets

from UI.main.sketch_intersection_review import SketchIntersectionReview
from UI.model.exact_cylinder_opening_plane_section import CylinderSectorPlateClearance
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sketch_lost_projections import lost_projections, relink_lost_projection
from UI.model.snapshot import load_snapshot, save_snapshot
from test_cylinder_sector_opening_plane_links import PHASE, ROLES, project, sector_window_solid
from test_zz_sketch_intersection_groups import assert_same_named_geometry
from test_zz_sweep_native_guides import frozen
import test_cylinder_opening_plane_panel as _panels


def assembly():
    x, y = .3*math.cos(PHASE), .3*math.sin(PHASE)
    frame = cad.Plane((0., 0., 5.), x_dir=(1., 0., x), z_dir=(-x, -y, 1.))
    frame = cad.Plane(frame.origin + frame.y_dir*4.5, x_dir=frame.x_dir, z_dir=frame.z_dir)
    face = cad.Face.make_rect(25., 19., frame)
    support = cad.Solid.extrude(face, -frame.z_dir*.25)
    sector = sector_window_solid()
    tool = frozen('Компактная грань', support)
    moving = Feature.create('Вдоль плоской грани', 'move',
                            {'translation': [0., 'slide', f'{y} * slide']}, tool.id)
    bad = frozen('Смещённая грань', support.moved(cad.Pos(0., 5., 5.*y)))
    alternate = frozen('Грань с тем же покрытием', support.moved(cad.Pos(1., 0., x)))
    datum = Feature.create('Sketch support', 'datum_plane', {})
    sketch = Feature.create('Linked three arcs', 'planar_sketch', {'entities': []}, datum.id)
    graph = FeatureGraph([sector, tool, moving, bad, alternate, datum, sketch], {'slide': '0 mm'})
    return graph, sector, (moving,frame.z_dir), (bad,frame.z_dir), (alternate,frame.z_dir), sketch


class CylinderSectorCompactPlateReviewTest(TestCase):
    def test_in_plane_translation_marks_plate_clearance_and_roundtrips_all_cached_arcs(self):
        graph, wall, plate, wrong_plate, alternate, receiver = assembly()
        record, exact = project(graph, wall, plate)
        self.assertEqual(record['section_roles'], ROLES)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [record]})
        self.assertFalse(lost_projections(graph, receiver.id))
        graph.set_parameters({'slide': '1 mm'})
        assert_same_named_geometry(exact.edges, graph.results[receiver.id].linked_edges)
        graph.set_parameters({'slide': '5 mm'})
        (lost,) = lost_projections(graph, receiver.id)
        self.assertEqual(lost.identifier, record['id'])
        self.assertTrue(lost.can_relink)
        self.assertIn('strictly contain all three retained sector arcs', lost.issue)
        assert_same_named_geometry(exact.edges, graph.results[receiver.id].linked_edges)

        with self.assertRaises(CylinderSectorPlateClearance):
            project(graph, wall, wrong_plate)
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'Compact plate clearance warning.fcad'
            save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph)
            loaded = load_snapshot(path, include_feature_graph=True)[-1]
        self.assertIn('strictly contain all three retained sector arcs', lost_projections(loaded, receiver.id)[0].issue)
        assert_same_named_geometry(exact.edges, loaded.results[receiver.id].linked_edges)

        fixed, proof = project(loaded, wall, alternate, link_id=record['id'])
        updated = relink_lost_projection(loaded, receiver.id, record['id'], fixed, proof)
        self.assertFalse(lost_projections(updated, receiver.id))
        saved, = updated.feature_step(receiver.id).parameters['links']
        self.assertEqual((saved['id'], saved['section_roles']), (record['id'], ROLES))
        assert_same_named_geometry(exact.edges, updated.results[receiver.id].linked_edges)
        loaded.set_parameters({'slide': '0 mm'})
        self.assertFalse(lost_projections(loaded, receiver.id))
        assert_same_named_geometry(exact.edges, loaded.results[receiver.id].linked_edges)

    prepare = _panels.CylinderOpeningPlanePanelTest.prepare
    choose = _panels.CylinderOpeningPlanePanelTest.choose
    select_faces = _panels.CylinderOpeningPlanePanelTest.select_faces

    def test_russian_review_disables_apply_for_clipped_plate_and_accepts_exact_compact_plate(self):
        graph, wall, allowed, clipped, _, receiver = assembly()
        before = graph.to_data()
        owner, manager, errors, messages = self.prepare(graph, receiver)
        for plate, accepted in ((clipped, False), (allowed, True)):
            self.choose(owner, wall, plate)
            self.assertTrue(owner.start_sketch_surface_projection(face_pair=True))
            panel = owner.sketch_modifier_panel
            option = panel.findChild(QtWidgets.QCheckBox, 'sketchFacePairExactCylinderSectorOpeningPlane')
            option.setChecked(True)
            session = self.select_faces(manager, graph, wall, plate)
            rows = panel.findChild(SketchIntersectionReview).rows
            self.assertEqual(rows.topLevelItemCount(), 3 if accepted else 0)
            self.assertEqual(panel.apply_button.isEnabled(), accepted)
            self.assertEqual(manager.history_edit_graph.to_data(), before)
            if accepted:
                self.assertEqual(session.preview_link['section_roles'], ROLES)
                QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
                self.assertEqual(len(manager.history_edit_graph.results[receiver.id].linked_edges), 3)
            else:
                self.assertIsNone(session.preview_link)
                self.assertTrue(any('Все три сохраняемые дуги должны лежать строго внутри' in line for line in messages))
            QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        self.assertFalse(errors)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), before)
