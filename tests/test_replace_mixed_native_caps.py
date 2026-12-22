"""One exact central body between mixed analytic and spline replacements."""
from pathlib import Path
from tempfile import TemporaryDirectory
import math
import unittest

import build123d as cad
from PySide6 import QtWidgets
import pyvista as pv

from UI.main.face_edit_dialog import FaceEditDialog
from UI.model.ActionManager import ActionManager
from UI.model.bezier_surface import BEZIER_SURFACE_KIND
from UI.model.feature_graph import Feature
from UI.model.geometry_references import make_reference
from UI.model.heal_blind_pockets import _volume
from UI.model.replace_round_prism_cap import replace_mixed_prismatic_caps,ROUND_PRISMATIC_CAP_ARCHIVE
from UI.model.replace_spline_cap import SPLINE_CAP_REPLACEMENT
from UI.model.snapshot import save_snapshot,load_snapshot
from test_replace_dual_spline_caps import bottom
from test_replace_round_prism_cap import fixture as upper_fixture,native,expected as round_volume
from test_replace_spline_cap import body,cap,spline,expected as spline_volume
from test_round_face_modifications import _brep
from test_sheet_base_flange import archive_version
from test_sketch_scene_constraints import dispose_viewport_test_widget
from test_spline_range_split_body import PARAMS


def fixture():
    graph,base,upper,index,first=upper_fixture()
    lower=Feature.create('Lower exact spline support',BEZIER_SURFACE_KIND,{**PARAMS,'origin':[0.,0.,-3.]})
    graph=graph.inserting(len(graph.features),[lower])
    stock=graph.latest_solid
    source=bottom(stock.solids()[0])
    i=next(i for i,f in enumerate(stock.faces()) if f.is_same(source))
    ref=dict(make_reference(base.id,stock,'face',i,graph.body_names[base.id],body_frame=True),track_survivors=False)
    other={'target_faces':[ref],'extend_replacement':False,'replacement':{'kind':'surface','feature_id':lower.id},
           SPLINE_CAP_REPLACEMENT:True}
    return graph,base,Feature.create('Mixed exact ends','replace_face',{'replacement_sets':[first.parameters,other]},base.id)


class ExactMixedCapsTest(unittest.TestCase):
    def test_round_spline_and_two_round_caps_keep_one_exact_pierced_solid(self):
        stock=body()
        bottom_source=bottom(stock)
        top=cap(stock)
        upper=native(cad.GeomType.SPHERE)
        untouched=_brep(stock)
        expected_mixed=round_volume(cad.GeomType.SPHERE)-spline_volume(-3.,True)
        expected_round=round_volume(cad.GeomType.SPHERE)+round_volume(cad.GeomType.CYLINDER)-6.*(16.-math.pi/4.)
        for lower,mode,expected in ((spline(-3.),'spline',expected_mixed),
                                    (native(cad.GeomType.CYLINDER),'round',expected_round)):
            jobs=[(top,upper,False,'round'),(bottom_source,lower,False,mode)]
            for order in (jobs,jobs[::-1]):
                with self.subTest(mode=mode, reversed=order is not jobs):
                    result=replace_mixed_prismatic_caps(stock,order)
                    self.assertAlmostEqual(_volume(result),expected,places=5)
                    self.assertTrue(result.is_inside((2.,2.,0.)))
                    self.assertFalse(result.is_inside((3.,3.,0.)))
                    self.assertEqual(len(result.faces()),len(stock.faces()))
        self.assertEqual(_brep(stock),untouched)

    def test_overlapping_height_witness_and_wrong_finite_half_refused(self):
        stock=body(False)
        lower=native(cad.GeomType.CYLINDER,partial=True)
        jobs=[(cap(stock),native(cad.GeomType.SPHERE),False,'round'),(bottom(stock),lower,False,'round')]
        # The lower selected half is the actual outward branch.
        result=replace_mixed_prismatic_caps(stock,jobs)
        self.assertTrue(result.is_valid)
        upper=native(cad.GeomType.CYLINDER,partial=True)
        with self.assertRaisesRegex(ValueError,'does not cover'):
            replace_mixed_prismatic_caps(stock,[(cap(stock),upper,False,'round'),
                                               (bottom(stock),spline(-3.),False,'spline')])
        with self.assertRaisesRegex(ValueError,'positive thickness'):
            replace_mixed_prismatic_caps(stock,[(cap(stock),native(cad.GeomType.SPHERE),False,'round'),
                                               (bottom(stock),spline(6.),False,'spline')])

    def test_graph_archive_and_two_set_timeline_editor(self):
        app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph,base,step=fixture()
        built=graph.inserting(len(graph.features),[step])
        self.assertTrue(built.latest_solid.solids()[1].is_same(graph.latest_solid.solids()[1]))
        self.assertEqual(built.body_names[step.id],graph.body_names[base.id])
        with TemporaryDirectory() as loc:
            file=Path(loc,'mixed-caps.fcad')
            save_snapshot(file,built.latest_solid,[],[],feature_graph=built)
            self.assertEqual(archive_version(file),ROUND_PRISMATIC_CAP_ARCHIVE)
            loaded=load_snapshot(file,include_feature_graph=True)[-1]
            self.assertEqual(loaded.feature_step(step.id),step)
        plotter=pv.Plotter(off_screen=True,window_size=(460,360))
        self.addCleanup(plotter.close)
        plotter.suppress_rendering=True
        manager=ActionManager(plotter)
        manager.install_parametric_graph(graph,reset_history=True)
        manager.install_parametric_graph(built)
        editor=FaceEditDialog(manager,'replace_face',editing=step)
        self.addCleanup(dispose_viewport_test_widget,editor)
        self.assertEqual(editor.parameters(),step.parameters)
        self.assertIsNotNone(editor.result_shape,editor.message.text())
        editor.reject()
        self.assertTrue(manager.undo_solid())
