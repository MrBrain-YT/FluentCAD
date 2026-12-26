"""A named earlier planar sketch curve stays in world space under Redefine."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad
import numpy as np

import test_sketch_redefine_included_brep as brep_fixture
from UI.model.curve_spans import native_curve
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sketch_links import make_sketch_link
from UI.model.sketch_redefine_plane import compatible_redefine_planes, redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot


def design(*, circle=False):
    support = Feature.create('Original tilted sketch support','datum_plane',{
        'origin':[12., 1., 5.], 'normal':[.45,.1,1.], 'x_dir':[1.,0.,-.45],
    })
    target = Feature.create('Earlier tilted receiving datum','datum_plane',{
        'origin':[4.,-3.,8.], 'normal':[.2,.8,1.], 'x_dir':[1.,-.25,0.],
    })
    old = Feature.create('Original receiving datum','datum_plane',{})
    if circle:
        params = {'points':{'origin':[1.,2.]},'entities':[{
            'type':'circle','center':'origin','radius':'radius',
        }]}
    else:
        params = {'points':{'a':[0.,0.],'b':['width',2.],'c':[4.,5.],'d':[8.,1.],'e':[10.,0.]},
                  'entities':[{'type':'nurbs','points':['a','b','c','d','e'],'degree':3,
                                'knots':[0.,0.,0.,0.,.45,1.,1.,1.,1.],
                                'weights':[1.,.8,1.25,1.65,1.]}]}
    source = Feature.create('Earlier native reference sketch','planar_sketch',params,support.id)
    root = FeatureGraph([support,target,old,source], parameters={'width':2.8,'radius':3.5})
    link,geometry = make_sketch_link('include','sketch_curve',source.id,root.results[source.id],0,None,root.results[old.id])
    own = {'points':{'c':[38.,-3.]},'entities':[{'type':'circle','center':'c','radius':2.8}], 'links':[link]}
    sketch = Feature.create('Receiving profile with named Include','planar_sketch',own,old.id)
    graph = root.inserting(4,[sketch])
    extrude = Feature.create('Independent local extrusion','extrude',{
        'profile_index':0,'profile_key':graph.results[sketch.id].profile_keys[0],'distance':4.,'operation':'new_body',
    },sketch.id)
    return graph.inserting(len(graph.features),[extrude]),source,support,target,sketch,extrude,geometry.edges[0][0]


class RedefineIncludedNamedCurveTest(TestCase):
    assert_stationary = brep_fixture.RedefineIncludedBRepTest.assert_stationary

    def test_exact_named_weighted_curve_and_circle_stay_world_fixed_under_redirection(self):
        for circle in (False,True):
            with self.subTest(circle=circle):
                graph,source,_,target,sketch,extrude,name=design(circle=circle)
                before=graph.to_data()
                original=graph.results[sketch.id]
                edge=dict(original.spatial_edges)[name]
                self.assertEqual(len(graph.results[source.id].projectable_curves),1)
                self.assertIn(name,original.off_plane_edge_names)
                self.assertIn(target.id,{c.identifier for c in compatible_redefine_planes(graph,sketch.id,allow_reorient=True)})
                review=redefine_sketch_plane(graph,sketch.id,target.id,allow_reorient=True)
                self.assertEqual(review.fixed_live_curves,(name,))
                changed=review.graph.results[sketch.id]
                self.assert_stationary(edge,dict(changed.spatial_edges)[name])
                self.assertEqual(changed.profile_keys,original.profile_keys)
                self.assertEqual(review.graph.feature_step(extrude.id),graph.feature_step(extrude.id))
                self.assertEqual(graph.to_data(),before)
                self.assertAlmostEqual(review.graph.latest_solid.volume,graph.latest_solid.volume,places=7)
                with TemporaryDirectory() as work:
                    snapshot=Path(work,'Included native sketch curve.fcad')
                    save_snapshot(snapshot,review.graph.latest_solid,[],[],feature_graph=review.graph)
                    opened=load_snapshot(snapshot,include_feature_graph=True)[-1]
                self.assertEqual(opened.to_data(),review.graph.to_data())
                self.assert_stationary(edge,dict(opened.results[sketch.id].spatial_edges)[name])
                opened.set_parameters({'width':4.2,'radius':5.})
                native,=tuple(e for _,e in opened.results[source.id].projectable_curves)
                updated=dict(opened.results[sketch.id].spatial_edges)[name]
                self.assert_stationary(native,updated)
                if circle:
                    self.assertAlmostEqual(updated.radius,5.,places=8)
                else:
                    before_native = native_curve(edge)[0]
                    after_native = native_curve(updated)[0]
                    expected_shift = opened.results[source.id].plane.x_dir * 1.4
                    np.testing.assert_allclose(np.subtract(after_native.Pole(2).Coord(),before_native.Pole(2).Coord()),
                                               tuple(expected_shift),atol=1.e-8)

    def test_existing_source_plane_cannot_become_receiver_profile_and_cache_is_not_live(self):
        graph,source,support,target,sketch,_,_=design()
        baseline=graph.to_data()
        with self.assertRaisesRegex(ValueError,'planar profile boundary'):
            redefine_sketch_plane(graph,sketch.id,support.id,allow_reorient=True)
        self.assertEqual(graph.to_data(),baseline)
        graph.edit(source.id,parameters={'entities': []})
        before=graph.to_data()
        with self.assertRaisesRegex(ValueError,'lost projections'):
            redefine_sketch_plane(graph,sketch.id,target.id,allow_reorient=True)
        self.assertEqual(graph.to_data(),before)

    def test_native_russian_review_keeps_named_source_read_only(self):
        from types import SimpleNamespace
        from PySide6 import QtCore, QtTest, QtWidgets
        from UI.main.shell_language import ShellLanguage
        from UI.main.sketch_redefine_plane_dialog import SketchRedefinePlaneDialog

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph,source,_,target,sketch,_,name = design()
        host=QtWidgets.QWidget()
        self.addCleanup(host.deleteLater)
        language=ShellLanguage(SimpleNamespace(window=host))
        language.locale='Russian'
        previews=[]
        dialog=SketchRedefinePlaneDialog(graph,sketch.id,parent=host,preview=previews.append,translate=language.text)
        self.addCleanup(dialog.deleteLater)
        baseline=graph.to_data()
        dialog.show()
        dialog.allow_reorient.setChecked(True)
        dialog.plane.setCurrentIndex(dialog.plane.findData(target.id))
        self.assertIsNotNone(dialog.plan,dialog.review_label.text())
        self.assertEqual(dialog.plan.fixed_live_curves,(name,))
        self.assertIs(dialog.plan.graph.results[source.id],graph.results[source.id])
        self.assertIs(previews[-1],dialog.plan)
        self.assertIn('Связанные пространственные кривые останутся',dialog.review_label.text())
        self.assertEqual(graph.to_data(),baseline)
        QtTest.QTest.keyClick(dialog,QtCore.Qt.Key_Escape)
        self.assertIsNone(previews[-1])
        self.assertEqual(graph.to_data(),baseline)
