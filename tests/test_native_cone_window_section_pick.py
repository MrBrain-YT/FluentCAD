"""Drive the reviewed conical section modes through native X11 world-space picking."""
import math
from unittest import TestCase

import numpy as np
from PySide6 import QtCore, QtTest, QtWidgets

from UI.main.sketch_intersection_review import SketchIntersectionReview
from UI.model.cone_window_section_links import (
    CONE_WINDOW_SECTION, CONE_TWO_WINDOW_SECTION, CONE_ENDPOINT_DONORS,
    CONE_CLIPPED_WINDOW_SECTION, CONE_CLIPPED_TWO_WINDOW_SECTION,
)
from UI.model.geometry_references import resolve_reference
from test_cone_window_section_links import cone_operand, fixture, project
from test_cylinder_opening_plane_links import operands
import test_native_spherical_patch_pair_pick as native
import test_cone_window_plate_clipped_links as clipped_fixture
from test_zz_sketch_intersection_groups import assert_same_named_geometry


class NativeConeWindowSectionPickTest(TestCase):
    setUp = native.NativeSphericalPatchPairPickTest.setUp
    cleanup_sketch = native.NativeSphericalPatchPairPickTest.cleanup_sketch
    click_world = native.NativeSphericalPatchPairPickTest.click_world

    def open_tool(self, first, second, *, two, clipped):
        def choose(kind,title,allowed=None):
            second_titles = {self.owner.shell_language.text(label)
                             for label in ('Choose the Second Body','Choose the Second Solid')}
            key = second.id if title in second_titles else first.id
            if allowed is not None:
                self.assertIn(key,allowed)
            return key

        self.owner.choose_sketch_link_source = choose
        self.assertTrue(self.owner.start_sketch_surface_projection(face_pair=True),
                        self.window.statusBar().currentMessage())
        session = self.manager.sketch_modifier
        self.assertEqual((session.source_id,session.target_id),(first.id,second.id))
        panel = self.owner.sketch_modifier_panel
        suffix = 'ConeTwoWindow' if two else 'ConeWindow'
        prefix = 'sketchFacePairClipped' if clipped else 'sketchFacePairExact'
        choice = panel.findChild(QtWidgets.QCheckBox,prefix+suffix)
        self.assertIsNotNone(choice)
        self.assertFalse(choice.isChecked())
        QtTest.QTest.mouseClick(choice,QtCore.Qt.LeftButton)
        self.assertTrue(choice.isChecked())
        self.assertFalse(panel.apply_button.isEnabled())
        return panel,session

    def check_review(self, panel, session, graph, cone, plate, *, swap, two, clipped):
        link = session.preview_link
        geometry, = session.preview_geometry
        create = clipped_fixture.project if clipped else project
        modes = (CONE_CLIPPED_WINDOW_SECTION,CONE_CLIPPED_TWO_WINDOW_SECTION) if clipped else (
                 CONE_WINDOW_SECTION,CONE_TWO_WINDOW_SECTION)
        self.assertEqual(link['direction_mode'],modes[two])
        original,expected = create(graph,cone,plate,swap=swap,two=two,link_id=link['id'])
        self.assertEqual(original[CONE_ENDPOINT_DONORS],link[CONE_ENDPOINT_DONORS])
        assert_same_named_geometry(expected.edges,geometry.edges)
        cone_body = cone_operand(graph,cone)
        plate_body = operands(graph,*plate)
        if clipped:
            self.assertEqual((link['section_roles'][0],link['section_roles'][-1]),('plate-edge','plate-edge'))
        else:
            self.assertNotIn('plate-edge',link['section_roles'])
        table = panel.findChild(SketchIntersectionReview)
        self.assertEqual(table.rows.topLevelItemCount(),3 if two else 2)
        overlay = session.two_window_witness
        self.assertFalse(overlay.actors)
        view = self.plotter.camera_position
        donors = tuple(link[CONE_ENDPOINT_DONORS].values())
        for i,(_,arc) in enumerate(geometry.edges):
            item = table.rows.topLevelItem(i)
            table.rows.setCurrentItem(item)
            self.assertEqual(session.highlighted_section,session.review_rows[i].key)
            self.assertIn('Янтарным выделено ребро начала',item.toolTip(0))
            parts = overlay.actors
            self.assertEqual(len(parts),4)
            self.assertTrue(all(not actor.GetPickable() and not actor.GetUseBounds() for actor in parts))
            for end in (0,1):
                offset = 2*i+end
                ref = donors[offset]
                plate_owned = link['section_roles'][offset] == 'plate-edge'
                feature,shape,names,face_idx = plate_body if plate_owned else cone_body
                self.assertEqual(ref['feature_id'],feature)
                index = resolve_reference(ref,shape,feature,tolerance=1.e-6,body_names=names)
                native_edge = shape.edges()[index]
                self.assertEqual(sum(edge.is_same(native_edge) for edge in shape.faces()[face_idx].edges()),1)
                if plate_owned:
                    self.assertIn('Прямое ребро пластины',item.text(0))
                coordinates = parts[2*end].GetMapper().GetInput().points
                stations = np.linspace(0.,1.,65 if native_edge.geom_type.name == 'CIRCLE' else 2)
                np.testing.assert_allclose(coordinates,[tuple(native_edge.position_at(float(t))) for t in stations],
                                           rtol=0.,atol=2.e-6)
                markers = parts[2*end+1].GetMapper().GetInput().points
                np.testing.assert_allclose(markers,[tuple(arc.position_at(end))],rtol=0.,atol=2.e-6)
            self.assertEqual(self.plotter.camera_position,view)

    def verify_pointer(self, *, two, clipped=False):
        structure,cone,plate,sketch = (clipped_fixture.fixture(two=two,visible_cut=True) if clipped
                                       else fixture(two=two))
        self.manager.install_parametric_graph(structure,reset_history=True)
        self.owner.edit_project_sketch(sketch)
        self.plotter.camera_position = [(28.,4.,33.),(0.,2.,6.),(0.,0.,1.)]
        self.plotter.enable_parallel_projection()
        self.plotter.camera.parallel_scale = 24.
        self.plotter.reset_camera_clipping_range()
        self.plotter.render()
        QtTest.QTest.qWait(120)
        graph = self.manager.history_edit_graph
        before = graph.to_data()
        cone_idx,plate_idx = cone_operand(graph,cone)[3],operands(graph,*plate)[3]

        u,phase = math.radians(8.),math.radians(100.)
        cone_point = (10.6*math.cos(u),10.6*math.sin(u),10.4)
        cap = (5.,2.,12.)
        x,y = (0.,15.) if clipped else (14.,1.)
        plate_point = (x,y,4.+.35*(x*math.cos(phase)+y*math.sin(phase)))
        for swap in (False,True):
            with self.subTest(two=two,clipped=clipped,swapped=swap):
                first,second = (plate[0],cone) if swap else (cone,plate[0])
                panel,session = self.open_tool(first,second,two=two,clipped=clipped)
                if swap:
                    self.click_world(plate_point)
                    self.assertEqual(session.source,plate_idx,self.window.statusBar().currentMessage())
                self.click_world(cap)
                status = self.window.statusBar().currentMessage()
                self.assertIsNone(session.face,status)
                self.assertFalse(panel.apply_button.isEnabled(),status)
                self.assertIn('отдельной твёрдой пластины' if clipped else
                              'сектора конуса с вырезами',status)
                if not swap:
                    self.assertIsNone(session.source,status)
                self.click_world(cone_point)
                if not swap:
                    self.assertEqual(session.source,cone_idx,self.window.statusBar().currentMessage())
                    self.click_world(plate_point)
                self.assertEqual(session.face,cone_idx if swap else plate_idx,self.window.statusBar().currentMessage())
                self.assertTrue(panel.apply_button.isEnabled(),self.window.statusBar().currentMessage())
                self.check_review(panel,session,graph,cone,plate,swap=swap,two=two,clipped=clipped)
                self.assertEqual(self.manager.history_edit_graph.to_data(),before)
                if swap:
                    self.click_world(cap)
                    self.assertIsNone(session.preview_link)
                    self.assertFalse(session.review_rows)
                    self.assertFalse(session.two_window_witness.actors)
                    self.assertFalse(panel.apply_button.isEnabled())
                    self.click_world(cone_point)
                    self.assertTrue(panel.apply_button.isEnabled(),self.window.statusBar().currentMessage())
                    selected, = session.preview_geometry
                    QtTest.QTest.mouseClick(panel.apply_button,QtCore.Qt.LeftButton)
                    assert_same_named_geometry(selected.edges,self.manager.history_edit_graph.results[sketch.id].linked_edges)
                QtTest.QTest.mouseClick(panel.done_button,QtCore.Qt.LeftButton)
                self.assertFalse(session.preview)
                self.assertFalse(session.two_window_witness.actors)
                if not swap:
                    self.assertEqual(self.manager.history_edit_graph.to_data(),before)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(),before)

    def test_native_mouse_picks_verified_one_window_sector(self):
        self.verify_pointer(two=False)

    def test_native_mouse_picks_verified_two_window_sector(self):
        self.verify_pointer(two=True)

    def test_native_mouse_picks_verified_clipped_one_window_sector(self):
        self.verify_pointer(two=False,clipped=True)

    def test_native_mouse_picks_verified_clipped_two_window_sector(self):
        self.verify_pointer(two=True,clipped=True)
