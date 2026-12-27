"""Named sketch circles retain separate periodic branches at their common seam."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
from PySide6 import QtCore, QtTest, QtWidgets

from UI.main.sketch_intersection_review import SketchIntersectionReview
from UI.model.exact_matched_conic_sketch_section import (
    EXACT_MATCHED_CLOSED_CONIC_SKETCH_ARCHIVE, EXACT_MATCHED_CLOSED_CONIC_SKETCH_SECTION,
)
from UI.model.project_to_surface import validate_surface_projection
from UI.model.sketch_lost_projections import lost_projections
from UI.model.snapshot import load_snapshot, save_snapshot
from test_exact_closed_conic_sketch_section import linked_fixture, linked_recipe
import test_sketch_scene_constraints as viewport_fixture
import test_zz_sketch_intersection_groups as controls


def design():
    graph, first, second, receiver = linked_fixture()
    graph.edit(second.id, parameters={
        'points': {'center': [0., 8.]},
        'entities': [{'type': 'circle', 'center': 'center', 'radius': 'radius_control'}],
    })
    return graph, first, second, receiver


class ExactMatchedClosedConicLinksTest(TestCase):
    def test_periodic_branches_stay_distinct_after_shared_radius_edit(self):
        graph, first, second, receiver = design()
        link, previous = linked_recipe(graph, first, second)
        self.assertEqual(link['direction_mode'], EXACT_MATCHED_CLOSED_CONIC_SKETCH_SECTION)
        self.assertEqual(link['section_roles'], ['same-period', 'reflected-period'])
        self.assertEqual(link['section_topology'], [{'closed': True, 'types': ['ELLIPSE']}]*2)
        with self.assertRaisesRegex(ValueError, 'two ordered periodic'):
            validate_surface_projection({**link, 'section_roles': link['section_roles'][::-1]})
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        graph.set_parameters({'radius_control': '3.5 mm'})
        self.assertFalse(lost_projections(graph, receiver.id))
        updated = graph.results[receiver.id].linked_edges
        self.assertEqual([name for name,_ in updated], [name for name,_ in previous.edges])
        for (_, edge), sign in zip(updated,(1.,-1.),strict=True):
            self.assertTrue(edge.is_closed)
            self.assertLess((edge.position_at(0.)-cad.Vector(3.5,0.,8.)).length,2.e-8)
            for t in (.19,.61,.89):
                x,y,z=edge.position_at(t)
                self.assertAlmostEqual(x*x+y*y,3.5**2,places=8)
                self.assertAlmostEqual(z,8.+sign*y,places=8)
        graph.edit(second.id, parameters={
            'points': {'center': [.2,8.]},
            'entities': [{'type':'circle','center':'center','radius':'radius_control'}],
        })
        self.assertTrue(lost_projections(graph,receiver.id))
        self.assertEqual(len(graph.results[receiver.id].linked_edges),2)

    def test_archive_refuses_to_load_periodic_pair_as_old_open_arc_recipe(self):
        graph, first, second, receiver = design()
        link, _ = linked_recipe(graph, first, second)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        with TemporaryDirectory() as folder:
            path,old=(Path(folder)/name for name in ('Две замкнутые ветви.fcad','Не v791.fcad'))
            save_snapshot(path,None,[],[],feature_graph=graph)
            opened=load_snapshot(path,include_feature_graph=True)[-1]
            self.assertEqual(opened.to_data(),graph.to_data())
            self.assertFalse(lost_projections(opened,receiver.id))
            with ZipFile(path) as src, ZipFile(old,'w') as dst:
                for name in src.namelist():
                    data=src.read(name)
                    if name=='manifest.json':
                        manifest=json.loads(data)
                        self.assertEqual(manifest['version'],EXACT_MATCHED_CLOSED_CONIC_SKETCH_ARCHIVE)
                        manifest['version']=EXACT_MATCHED_CLOSED_CONIC_SKETCH_ARCHIVE-1
                        data=json.dumps(manifest)
                    dst.writestr(name,data)
            with self.assertRaisesRegex(ValueError,'projection archive'):
                load_snapshot(old)

    def test_pair_review_keeps_two_rows_despite_the_shared_seam(self):
        self.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph,first,second,receiver=design()
        manager,_=viewport_fixture.SketchSceneConstraintsTest.viewport(self,receiver,graph)
        owner,errors=controls.SectionReviewControlsTest.owner(self,manager)
        controls.SectionReviewControlsTest.choose(self,owner,first,second,second_title='Choose the Second Sketch')
        self.assertTrue(owner.start_sketch_surface_projection(sketch_pair=True))
        panel=owner.sketch_modifier_panel
        panel.findChild(QtWidgets.QCheckBox,'sketchIntersectionExactAffine').setChecked(True)
        session=manager.sketch_modifier
        session._picked_source=lambda:next(iter(session.lines))
        session._picked_target=lambda:next(iter(session.target_actors.values()))
        manager._on_click()
        manager._on_click()
        self.assertEqual(session.preview_link['direction_mode'],EXACT_MATCHED_CLOSED_CONIC_SKETCH_SECTION)
        self.assertEqual(panel.findChild(SketchIntersectionReview).rows.topLevelItemCount(),2)
        QtTest.QTest.mouseClick(panel.apply_button,QtCore.Qt.LeftButton)
        applied=manager.history_edit_graph
        self.assertEqual(len(applied.results[receiver.id].linked_edges),2)
        QtTest.QTest.mouseClick(panel.done_button,QtCore.Qt.LeftButton)
        self.assertFalse(errors)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.results[receiver.id].linked_edges,())
