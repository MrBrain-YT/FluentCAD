"""Review a planar reprojection without moving an included native world curve."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad
import numpy as np

import test_sketch_redefine_included_brep as fixture
from test_sketch_redefine_live_projection import projected_ring
from UI.model.feature_graph import Feature
from UI.model.sketch_links import make_sketch_link
from UI.model.sketch_plane_reprojection import can_reproject_live_links
from UI.model.sketch_redefine_plane import redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot


def design():
    graph,sketch,target,tilt,extrude=projected_ring()
    support=Feature.create('Support for included world spline','datum_plane',{'origin':[17.,3.,5.]})
    source=Feature.create('Included named spline','planar_sketch',{
        'points':{'a':[0.,0.],'b':[1.,2.],'c':[4.,5.],'d':[8.,1.],'e':[10.,0.]},
        'entities':[{'type':'nurbs','points':['a','b','c','d','e'],'degree':3,
                     'knots':[0.,0.,0.,0.,.45,1.,1.,1.,1.],
                     'weights':[1.,.8,1.25,1.65,1.]}],
    },support.id)
    pos=next(i for i,step in enumerate(graph.features) if step.id == sketch.id)
    graph=graph.inserting(pos,[support,source])
    current=graph.feature_step(sketch.id)
    link,geometry=make_sketch_link('include','sketch_curve',source.id,graph.results[source.id],0,None,
                                   graph.results[sketch.id].plane,link_id='fixed_spline')
    graph.edit(sketch.id,parameters={**current.parameters,'links':[*current.parameters['links'],link]})
    return graph,sketch,target,tilt,extrude,source,geometry.edges[0][0]


class MixedIncludeReprojectionTest(TestCase):
    assert_stationary=fixture.RedefineIncludedBRepTest.assert_stationary

    def test_explicit_reprojection_keeps_include_exact_and_resizes_only_projected_profile(self):
        graph,sketch,target,_,extrude,source,name=design()
        base=graph.to_data()
        self.assertTrue(can_reproject_live_links(graph.feature_step(sketch.id).parameters))
        with self.assertRaisesRegex(ValueError,'recipe changed|projected geometry'):
            redefine_sketch_plane(graph,sketch.id,target.id,allow_reorient=True)
        self.assertEqual(graph.to_data(),base)
        before=graph.results[sketch.id]
        link1,link2=graph.feature_step(sketch.id).parameters['links']
        result=redefine_sketch_plane(graph,sketch.id,target.id,allow_reorient=True,allow_reproject=True)
        after=result.graph.results[sketch.id]
        self.assertEqual(result.fixed_live_curves,(name,))
        self.assertEqual(result.reprojected_links,('ring',))
        self.assertEqual(after.profile_keys,before.profile_keys)
        self.assertEqual(len(after.profiles),1)
        self.assertIn(name,after.off_plane_edge_names)
        self.assert_stationary(dict(before.spatial_edges)[name],dict(after.spatial_edges)[name])
        self.assertEqual(dict(after.linked_edges)['ring:link'].geom_type,cad.GeomType.ELLIPSE)
        for k in ('a','b'):
            np.testing.assert_array_equal(before.constraint_status.points[k],after.constraint_status.points[k])
        changed1,changed2=result.graph.feature_step(sketch.id).parameters['links']
        self.assertEqual(changed2,link2)
        self.assertNotEqual(changed1['fallback'],link1['fallback'])
        self.assertEqual({k:v for k,v in changed1.items() if k != 'fallback'},
                         {k:v for k,v in link1.items() if k != 'fallback'})
        shrink,=result.resized_extrusions
        self.assertAlmostEqual(shrink.old_volume,math.pi*50.)
        self.assertAlmostEqual(shrink.new_volume,math.pi*50./math.sqrt(2.))
        self.assertEqual(result.graph.body_names[extrude.id],graph.body_names[extrude.id])
        self.assertEqual(graph.to_data(),base)
        with TemporaryDirectory() as work:
            snapshot=Path(work,'Fixed include and projected ellipse.fcad')
            save_snapshot(snapshot,result.graph.latest_solid,[],[],feature_graph=result.graph)
            reopened=load_snapshot(snapshot,include_feature_graph=True)[-1]
        self.assertEqual(reopened.to_data(),result.graph.to_data())
        reopened.set_parameters({'r':7.})
        self.assertAlmostEqual(reopened.latest_solid.volume,math.pi*98./math.sqrt(2.))
        self.assert_stationary(dict(reopened.results[sketch.id].spatial_edges)[name],
                               dict(before.spatial_edges)[name])
        self.assertIsNotNone(reopened.results[source.id])

    def test_collapsed_projected_profile_and_lost_include_cannot_pass_mixed_review(self):
        graph,sketch,target,tilt,_,source,_=design()
        original=graph.to_data()
        with self.assertRaises(ValueError):
            redefine_sketch_plane(graph,sketch.id,tilt.id,allow_reorient=True,allow_reproject=True)
        self.assertEqual(graph.to_data(),original)
        graph.edit(source.id,parameters={'entities': []})
        before=graph.to_data()
        self.assertIn(sketch.id,graph.link_issues)
        with self.assertRaisesRegex(ValueError,'lost projections'):
            redefine_sketch_plane(graph,sketch.id,target.id,allow_reorient=True,allow_reproject=True)
        self.assertEqual(graph.to_data(),before)

    def test_native_russian_review_explicitly_separates_fixed_and_reprojected_links(self):
        from types import SimpleNamespace
        from PySide6 import QtCore, QtTest, QtWidgets
        from UI.main.shell_language import ShellLanguage
        from UI.main.sketch_redefine_plane_dialog import SketchRedefinePlaneDialog

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph,sketch,target,_,_,_,name=design()
        host=QtWidgets.QWidget()
        self.addCleanup(host.deleteLater)
        language=ShellLanguage(SimpleNamespace(window=host))
        language.locale='Russian'
        previews=[]
        dialog=SketchRedefinePlaneDialog(graph,sketch.id,parent=host,preview=previews.append,translate=language.text)
        self.addCleanup(dialog.deleteLater)
        baseline=graph.to_data()
        dialog.show()
        self.assertFalse(dialog.allow_reproject.isHidden())
        self.assertFalse(dialog.allow_reproject.isChecked())
        dialog.allow_reorient.setChecked(True)
        dialog.plane.setCurrentIndex(dialog.plane.findData(target.id))
        self.assertFalse(dialog.confirm.isEnabled())
        dialog.allow_reproject.setChecked(True)
        dialog.plane.setCurrentIndex(dialog.plane.findData(target.id))
        self.assertTrue(dialog.confirm.isEnabled(),dialog.review_label.text())
        self.assertEqual(dialog.plan.fixed_live_curves,(name,))
        self.assertEqual(dialog.plan.reprojected_links,('ring',))
        self.assertIn('Связанные пространственные кривые останутся',dialog.review_label.text())
        self.assertIs(previews[-1],dialog.plan)
        self.assertEqual(graph.to_data(),baseline)
        QtTest.QTest.keyClick(dialog,QtCore.Qt.Key_Escape)
        self.assertIsNone(previews[-1])
        self.assertEqual(graph.to_data(),baseline)
