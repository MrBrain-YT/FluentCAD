"""Full round Shell uses exact normal thicknesses on side walls and cap planes."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import zipfile

import build123d as cad
from PySide6 import QtWidgets
from shiboken6 import isValid

import test_fusion_fillet_flow as flow_fixture
from test_round_face_modifications import _brep, _frozen
from test_sketch_scene_constraints import dispose_viewport_test_widget
from UI.main.model_browser import ModelBrowser
from UI.model.convex_shell_walls import SHELL_FACE_WALLS
from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.geometry_references import make_reference
from UI.model.round_shell_walls import ROUND_SHELL_WALLS,ROUND_SHELL_WALLS_VERSION,independent_round_shell,round_stock
from UI.model.shell_operation import SHELL_TARGETS
from UI.model.snapshot import load_snapshot,save_snapshot


def volume(a,b,h):
    return math.pi*h*(a*a+a*b+b*b)/3.


class RoundShellGeometryTest(unittest.TestCase):
    def test_exact_conical_normal_thickness_from_independent_axial_offsets(self):
        body=cad.Solid.make_cone(8.,6.,12.)
        source=_brep(body)
        stock=round_stock(body)
        shell=independent_round_shell(body,[],-1.,0.,[(stock.side,1.5,.4),(stock.bottom,1.,2.)])
        scale=math.hypot(1.,1./6.)
        expected=volume(8.+2./6.+.4*scale,6.+.4*scale,14.)-volume(
            8.-1./6.-1.5*scale,6.+1./6.-1.5*scale,10.)
        self.assertAlmostEqual(shell.volume,expected,places=6)
        self.assertEqual(len(shell.shells()),2)
        self.assertAlmostEqual(shell.bounding_box().min.Z,-2.)
        self.assertAlmostEqual(shell.bounding_box().max.Z,12.)
        self.assertFalse(shell.is_inside((0.,0.,6.)))
        self.assertEqual(_brep(body),source)

    def test_open_either_cap_or_make_tube_without_preserving_cylinder_disk(self):
        outer=cad.Solid.make_cylinder(8.,12.)
        stock=round_stock(outer)
        for openings,cavity_height in (([stock.top],11.),([stock.bottom,stock.top],12.)):
            with self.subTest(count=len(openings)):
                result=independent_round_shell(outer,openings,-1.,0.,[(stock.side,1.5,.4)])
                self.assertAlmostEqual(result.volume,math.pi*(8.4**2*12.-6.5**2*cavity_height),places=6)
                self.assertEqual(len(result.shells()),1)
                self.assertEqual(sum(bool(f.inner_wires()) for f in result.faces()),len(openings))
        for openings,walls in (([stock.side],[(stock.bottom,1.,1.)]),
                               ([stock.top],[(stock.top,1.,1.)]),
                               ([],[(stock.side,9.,0.)])):
            with self.assertRaises(ValueError):
                independent_round_shell(outer,openings,-1.,0.,walls)
        with self.assertRaises(ValueError):
            round_stock(cad.Solid.make_cone(8.,0.,12.))

    def test_archive_round_approval_and_parameter_replay(self):
        root=_frozen(cad.Solid.make_cylinder(8.,12.))
        prefix=FeatureGraph([root],{'roundwall':'1.5 mm'})
        names=prefix.body_names[root.id]
        source=prefix.latest_solid
        side=next(i for i,f in enumerate(source.faces()) if f.geom_type==cad.GeomType.CYLINDER)
        row={'target':names[0],'faces':[],
             SHELL_FACE_WALLS:[{'face':make_reference(root.id,source,'face',side,names,body_frame=True),
                                'inside':'roundwall','outside':0.}]}
        step=Feature.create('Reviewed round shell','shell',{'thickness':-1.,'outside':0.,'join':'sharp',
                            ROUND_SHELL_WALLS:True,SHELL_TARGETS:[row]},root.id)
        built=prefix.inserting(1,[step])
        built.set_parameters({'roundwall':'2 mm'})
        self.assertEqual(built.body_names[step.id],names)
        self.assertAlmostEqual(built.latest_solid.volume,math.pi*(64.*12.-36.*10.),places=6)
        with TemporaryDirectory() as work:
            path=Path(work)/'Round Shell wall.fcad'
            save_snapshot(path,built.latest_solid,[],[],feature_graph=built)
            with zipfile.ZipFile(path) as archive:
                files={name:archive.read(name) for name in archive.namelist()}
            manifest=json.loads(files['manifest.json'])
            self.assertEqual(manifest['version'],ROUND_SHELL_WALLS_VERSION)
            restored=load_snapshot(path,include_feature_graph=True)[-1]
            self.assertAlmostEqual(restored.latest_solid.volume,built.latest_solid.volume,places=6)
            manifest['version']-=1
            files['manifest.json']=json.dumps(manifest)
            with zipfile.ZipFile(path,'w') as archive:
                for name,value in files.items():
                    archive.writestr(name,value)
            with self.assertRaisesRegex(ValueError,'independent Round Shell archive'):
                load_snapshot(path,include_feature_graph=True)


class RoundShellViewportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        flow_fixture.FusionModifyFlowTest.setUp(self)

    def close_dialog(self):
        flow_fixture.FusionModifyFlowTest.close_dialog(self)

    def close_owned(self,dialog):
        if dialog is not None and isValid(dialog) and self.owner.active_operation_dialog is dialog:
            dialog.reject()
        if dialog is not None:
            dispose_viewport_test_widget(dialog)

    def test_round_stock_shows_wall_controls_and_commits_thickness(self):
        root=_frozen(cad.Solid.make_cylinder(8.,12.))
        graph=FeatureGraph([root])
        owner,manager=self.owner,self.owner.action_manager
        manager.install_parametric_graph(graph,reset_history=True)
        owner.model_browser=ModelBrowser(owner.window)
        owner.model_browser.refresh(manager)
        source=manager.current_part
        top=next(i for i,f in enumerate(source.faces()) if f.geom_type==cad.GeomType.PLANE and f.normal_at().Z>.999)
        side=next(i for i,f in enumerate(source.faces()) if f.geom_type==cad.GeomType.CYLINDER)
        owner.command_actions['shell'].trigger()
        panel=owner.active_operation_dialog
        self.addCleanup(self.close_owned,panel)
        with patch.object(manager,'_get_face_under_mouse',return_value=(top,None)):
            panel.scene_click()
        panel.picking_geometry=False
        panel.update_preview()
        self.assertNotEqual(panel.wall_face.findData(side),-1)
        panel.wall_face.setCurrentIndex(panel.wall_face.findData(side))
        panel.wall_inside.setValue(2.)
        panel.set_wall.click()
        self.assertTrue(panel.parameters()[ROUND_SHELL_WALLS])
        self.assertIs(manager.current_part,source)
        self.assertAlmostEqual(panel.result_shape.volume,math.pi*(64.*12.-36.*11.),places=6)
        panel.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
        step=manager.parametric_graph.features[-1]
        self.assertTrue(step.parameters[ROUND_SHELL_WALLS])
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(),graph.to_data())
