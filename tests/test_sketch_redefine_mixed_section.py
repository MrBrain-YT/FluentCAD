"""Stationary exact intersection groups can coexist with reviewed planar reprojection."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad

import test_sketch_redefine_live_two_sketch_reference as group_fixture
from UI.model.exact_closed_conic_sketch_section import EXACT_CLOSED_CONIC_SKETCH_SECTION
from UI.model.feature_graph import Feature
from UI.model.sketch_links import make_sketch_link
from UI.model.sketch_plane_reprojection import can_reproject_live_links
from UI.model.sketch_redefine_plane import redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot


def design():
    graph,first,second,receiver,target,group = group_fixture.receiving_plane(
        group_fixture.conic_curves,EXACT_CLOSED_CONIC_SKETCH_SECTION)
    receiver_step = graph.feature_step(receiver.id)
    previous = graph.results[receiver.id]
    source_plane = Feature.create('Earlier nonparallel circle support','datum_plane',{
        'origin':[0.,0.,20.], 'normal':[0.,.15,1.], 'x_dir':[1.,0.,0.],
    })
    source = Feature.create('Separate planar circle for reprojection','planar_sketch',{
        'points':{'c':[38.,0.]},'entities':[{'type':'circle','center':'c','radius':5.}],
    },source_plane.id)
    position=next(i for i,step in enumerate(graph.features) if step.id == receiver.id)
    graph=graph.inserting(position,[source_plane,source])
    link,_=make_sketch_link('project','sketch_curve',source.id,graph.results[source.id],
                            0,None,previous.plane,link_id='separate_ring',exact_conic=True)
    graph.edit(receiver.id,parameters={**receiver_step.parameters,'links':[*receiver_step.parameters['links'],link]})
    return graph,first,second,receiver,target,source_plane


class RedefineMixedSectionTest(TestCase):
    assert_directed_curves_equal=group_fixture.RedefineTwoSketchIntersectionTest.assert_directed_curves_equal

    def test_exact_section_branches_stay_fixed_when_planar_project_is_resized(self):
        graph,first,second,receiver,target,source_plane=design()
        baseline=graph.to_data()
        self.assertTrue(can_reproject_live_links(graph.feature_step(receiver.id).parameters))
        with self.assertRaisesRegex(ValueError,'recipe changed|projected geometry'):
            redefine_sketch_plane(graph,receiver.id,target.id,allow_reorient=True)
        self.assertEqual(graph.to_data(),baseline)
        old=graph.results[receiver.id]
        ratio=abs(graph.results[source_plane.id].z_dir.dot(graph.results[target.id].z_dir))
        result=redefine_sketch_plane(graph,receiver.id,target.id,allow_reorient=True,allow_reproject=True)
        new=result.graph.results[receiver.id]
        names=old.reference_section_curves
        self.assertTrue(names)
        self.assertEqual(set(result.fixed_live_curves),names)
        self.assertEqual(new.reference_section_curves,names)
        self.assert_directed_curves_equal(tuple(row for row in old.linked_edges if row[0] in names),
                                         tuple(row for row in new.linked_edges if row[0] in names))
        self.assertEqual(result.reprojected_links,('separate_ring',))
        self.assertEqual(dict(new.linked_edges)['separate_ring:link'].geom_type,cad.GeomType.ELLIPSE)
        self.assertEqual(len(new.profiles),2)
        self.assertEqual(set(new.profile_keys),set(old.profile_keys))
        self.assertAlmostEqual(sum(face.area for face in new.profiles),math.pi*(25.*ratio+2.25),places=7)
        self.assertEqual(result.graph.feature_step(receiver.id).parameters['links'][0],
                         graph.feature_step(receiver.id).parameters['links'][0])
        for item in (first,second):
            self.assertEqual(result.graph.feature_step(item.id),graph.feature_step(item.id))
        self.assertEqual(graph.to_data(),baseline)
        with TemporaryDirectory() as work:
            snapshot=Path(work,'Fixed section and reprojected ellipse.fcad')
            save_snapshot(snapshot,result.graph.latest_solid,[],[],feature_graph=result.graph)
            opened=load_snapshot(snapshot,include_feature_graph=True)[-1]
        self.assertEqual(opened.to_data(),result.graph.to_data())
        self.assertAlmostEqual(sum(face.area for face in opened.results[receiver.id].profiles),
                               math.pi*(25.*ratio+2.25),places=7)

    def test_native_review_keeps_every_exact_section_branch_in_coplanar_target(self):
        from types import SimpleNamespace
        from PySide6 import QtCore, QtTest, QtWidgets
        from UI.main.shell_language import ShellLanguage
        from UI.main.sketch_redefine_plane_dialog import SketchRedefinePlaneDialog

        app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph,_,_,receiver,target,_=design()
        state=graph.results[receiver.id]
        baseline=graph.to_data()
        host=QtWidgets.QWidget()
        self.addCleanup(host.deleteLater)
        language=ShellLanguage(SimpleNamespace(window=host))
        language.locale='Russian'
        previews=[]
        dialog=SketchRedefinePlaneDialog(graph,receiver.id,parent=host,preview=previews.append,translate=language.text)
        self.addCleanup(dialog.deleteLater)
        dialog.show()
        self.assertFalse(dialog.allow_reproject.isHidden())
        self.assertIn('не перемещая пространственные кривые',dialog.allow_reproject.text())
        dialog.allow_reorient.setChecked(True)
        dialog.allow_reproject.setChecked(True)
        dialog.plane.setCurrentIndex(dialog.plane.findData(target.id))
        self.assertTrue(dialog.confirm.isEnabled(),dialog.review_label.text())
        plan=dialog.plan
        self.assertEqual(set(plan.fixed_live_curves),state.reference_section_curves)
        self.assertEqual(plan.reprojected_links,('separate_ring',))
        self.assertTrue(state.reference_section_curves)
        self.assertFalse(state.reference_section_curves & plan.graph.results[receiver.id].off_plane_edge_names)
        self.assertIn('Связанные пространственные кривые останутся',dialog.review_label.text())
        self.assertIs(previews[-1],plan)
        self.assertEqual(graph.to_data(),baseline)
        QtTest.QTest.keyClick(dialog,QtCore.Qt.Key_Escape)
        self.assertIsNone(previews[-1])
        self.assertEqual(graph.to_data(),baseline)
