"""The mixed matched-conic recipe distinguishes true open branches in sketch history."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
from PySide6 import QtCore, QtTest, QtWidgets

from UI.main.sketch_intersection_review import SketchIntersectionReview
from UI.model.exact_matched_conic_sketch_section import (
    EXACT_MATCHED_MIXED_CONIC_SKETCH_ARCHIVE, EXACT_MATCHED_MIXED_CONIC_SKETCH_SECTION,
)
from UI.model.project_to_surface import validate_surface_projection
from UI.model.sketch_lost_projections import lost_projections
from UI.model.snapshot import load_snapshot, save_snapshot
from test_exact_closed_conic_sketch_section import linked_recipe
from test_exact_matched_closed_conic_sketch_links import design as closed_pair
from test_exact_open_conic_sketch_rail_links import set_arc
import test_sketch_scene_constraints as viewport_fixture
import test_zz_sketch_intersection_groups as controls


def design():
    graph, first, second, receiver = closed_pair()
    set_arc(graph, first, 28., 139.)
    return graph, first, second, receiver


class ExactMatchedMixedConicLinksTest(TestCase):
    def test_periodic_selection_order_does_not_change_directed_finite_trim(self):
        graph, first, second, receiver = design()
        link, initial = linked_recipe(graph, first, second)
        alternate, reordered = linked_recipe(graph, second, first)
        self.assertEqual(link['direction_mode'], EXACT_MATCHED_MIXED_CONIC_SKETCH_SECTION)
        self.assertEqual(alternate['direction_mode'], link['direction_mode'])
        self.assertEqual(alternate['section_roles'], link['section_roles'])
        for (_, a),(_, b) in zip(initial.edges,reordered.edges,strict=True):
            self.assertEqual(a.geom_type,cad.GeomType.ELLIPSE)
            self.assertFalse(a.is_closed)
            for t in (0.,.4,1.):
                self.assertLess((a.position_at(t)-b.position_at(t)).length,2.e-8)
        with self.assertRaisesRegex(ValueError,'two ordered branches'):
            validate_surface_projection({**link,'section_roles':link['section_roles'][::-1]})
        graph.edit(receiver.id,parameters={'entities':[],'links':[link]})
        graph.set_parameters({'radius_control':'3.4 mm'})
        self.assertFalse(lost_projections(graph,receiver.id))
        updated=graph.results[receiver.id].linked_edges
        self.assertEqual([key for key,_ in updated],[key for key,_ in initial.edges])
        set_arc(graph,first,140.,205.)
        self.assertTrue(lost_projections(graph,receiver.id))
        for (_, cached),(_, last) in zip(graph.results[receiver.id].linked_edges,updated,strict=True):
            self.assertLess((cached.position_at(.5)-last.position_at(.5)).length,2.e-8)

    def test_archive_requires_v793_and_does_not_widen_the_trim_on_reopen(self):
        graph,first,second,receiver=design()
        link,_=linked_recipe(graph,first,second)
        graph.edit(receiver.id,parameters={'entities':[],'links':[link]})
        with TemporaryDirectory() as folder:
            path,old=(Path(folder)/name for name in ('Дуга и окружность.fcad','Не v792.fcad'))
            save_snapshot(path,None,[],[],feature_graph=graph)
            restored=load_snapshot(path,include_feature_graph=True)[-1]
            self.assertEqual(restored.to_data(),graph.to_data())
            self.assertTrue(all(not edge.is_closed for _,edge in restored.results[receiver.id].linked_edges))
            with ZipFile(path) as src,ZipFile(old,'w') as dst:
                for name in src.namelist():
                    data=src.read(name)
                    if name=='manifest.json':
                        manifest=json.loads(data)
                        self.assertEqual(manifest['version'],EXACT_MATCHED_MIXED_CONIC_SKETCH_ARCHIVE)
                        manifest['version']=EXACT_MATCHED_MIXED_CONIC_SKETCH_ARCHIVE-1
                        data=json.dumps(manifest)
                    dst.writestr(name,data)
            with self.assertRaisesRegex(ValueError,'projection archive'):
                load_snapshot(old)

    def test_panel_reviews_both_open_sections_and_undoes_in_one_action(self):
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
        self.assertEqual(session.preview_link['direction_mode'],EXACT_MATCHED_MIXED_CONIC_SKETCH_SECTION)
        self.assertEqual(panel.findChild(SketchIntersectionReview).rows.topLevelItemCount(),2)
        QtTest.QTest.mouseClick(panel.apply_button,QtCore.Qt.LeftButton)
        self.assertEqual(len(manager.history_edit_graph.results[receiver.id].linked_edges),2)
        QtTest.QTest.mouseClick(panel.done_button,QtCore.Qt.LeftButton)
        self.assertFalse(errors)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.results[receiver.id].linked_edges,())
