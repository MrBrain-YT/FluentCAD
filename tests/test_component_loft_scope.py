"""Reviewed native Loft booleans in an active hybrid component."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile
import json
import unittest

from PySide6 import QtWidgets
import pyvista as pv

from UI.main.loft_dialog import LoftDialog
from UI.model.ActionManager import ActionManager
from UI.model.component_extrude_scope import active_extrude_targets
from UI.model.component_loft_scope import COMPONENT_LOFT_TARGET,COMPONENT_LOFT_ARCHIVE
from UI.model.component_sketch_scope import sketch_scope_for
from UI.model.component_graph import component_occurrence_projection
from UI.model.feature_graph import Feature,feature_dependencies
from UI.model.snapshot import save_snapshot,load_snapshot
from test_component_contact import assembly
from test_sheet_base_flange import archive_version
from test_sketch_scene_constraints import dispose_viewport_test_widget


def section(graph,occurrence,z,points=None):
    if points is None:
        points=[[-2.,-2.],[2.,-2.],[2.,2.],[-2.,2.]]
    plane=Feature.create('Section plane','datum_plane',{'origin':[0.,0.,z]})
    params={'points':dict(zip('abcd',points,strict=True)),
            'entities':[{'type':'line','points':list('abcda')}]}
    if occurrence is not None:
        params.update(sketch_scope_for(graph,occurrence))
    return plane,Feature.create('Closed section','planar_sketch',params,plane.id)


def fixture(*,foreign_section=False,span_foreign=False):
    graph,parts=assembly()
    component=parts[0]
    occurrence=graph.results[component.id].occurrence.identity
    index,scope=active_extrude_targets(graph,occurrence)[0]
    points=[[-3.,-2.],[22.,-2.],[22.,2.],[-3.,2.]] if span_foreign else None
    a,p=section(graph,occurrence,1.,points)
    b,q=section(graph,None if foreign_section else occurrence,8.,points)
    graph=graph.inserting(len(graph.features),[a,p,b,q])
    return graph,component,occurrence,p,q,index,scope


def loft(graph,p,q,record,operation='cut'):
    sections=[{'sketch_id':s.id,'profile_key':graph.results[s.id].profile_keys[0]} for s in (p,q)]
    return Feature.create('Owned Loft','loft',{'sections':sections,'operation':operation,
        'base_id':graph.latest_solid_id,COMPONENT_LOFT_TARGET:record})


class ComponentLoftScopeTest(unittest.TestCase):
    def test_exact_join_cut_intersect_keep_owned_body_id_and_unrelated_placements(self):
        graph,component,occurrence,p,q,index,record=fixture()
        previous=graph.latest_solid.solids()
        for op,expected in (('join',1048.),('cut',936.),('intersect',64.)):
            with self.subTest(op=op):
                step=loft(graph,p,q,record,op)
                self.assertIn(component.id,feature_dependencies(step))
                built=graph.inserting(len(graph.features),[step])
                self.assertEqual(built.body_names[step.id],graph.body_names[graph.latest_solid_id])
                self.assertEqual(built.reviewed_touched[step.id],(record['body'],))
                self.assertAlmostEqual(built.latest_solid.solids()[index].volume,expected,places=6)
                self.assertTrue(all(b.is_same(built.latest_solid.solids()[i]) for i,b in enumerate(previous) if i!=index))
                self.assertEqual(component_occurrence_projection(built)[2][record['body']],occurrence)

    def test_unowned_section_and_later_changed_target_are_refused(self):
        graph,component,occurrence,p,q,index,record=fixture(foreign_section=True)
        with self.assertRaisesRegex(ValueError,'owned by the active component'):
            graph.inserting(len(graph.features),[loft(graph,p,q,record)])
        graph,component,occurrence,p,q,index,record=fixture()
        step=loft(graph,p,q,record)
        names=graph.body_names[graph.latest_solid_id]
        other=next(name for name in names if name!=record['body'])
        for extra in ({COMPONENT_LOFT_TARGET:{**record,'body':other}},
                      {'operation':'new_body'},{'loft_body_scope':{'mode':'keep','bodies':[record['body']]}},
                      {'base_id':graph.features[0].id}):
            with self.assertRaises(ValueError):
                graph.inserting(len(graph.features),[replace(step,parameters={**step.parameters,**extra})])

    def test_broad_cut_preserves_foreign_stock_and_join_overlap_is_refused(self):
        graph,component,occurrence,p,q,index,record=fixture(span_foreign=True)
        parent=graph.latest_solid
        with self.assertRaisesRegex(ValueError,'overlap another unreviewed body'):
            graph.inserting(len(graph.features),[loft(graph,p,q,record,'join')])
        built=graph.inserting(len(graph.features),[loft(graph,p,q,record,'cut')])
        self.assertAlmostEqual(built.latest_solid.solids()[index].volume,872.,places=6)
        self.assertTrue(all(a.is_same(b) for i,(a,b) in enumerate(zip(parent.solids(),built.latest_solid.solids(),strict=True)) if i!=index))

    def test_archive_roundtrip_and_changed_section_recompute_same_owned_target(self):
        graph,component,occurrence,p,q,index,record=fixture()
        step=loft(graph,p,q,record)
        built=graph.inserting(len(graph.features),[step])
        with TemporaryDirectory() as loc:
            file=Path(loc,'owned-loft.fcad')
            save_snapshot(file,built.latest_solid,[],[],feature_graph=built)
            self.assertEqual(archive_version(file),COMPONENT_LOFT_ARCHIVE)
            loaded=load_snapshot(file,include_feature_graph=True)[-1]
            self.assertEqual(loaded.feature_step(step.id),step)
            self.assertEqual(loaded.reviewed_touched[step.id],(record['body'],))
            loaded.edit(q.input_id,parameters={'origin':[0.,0.,10.]})
            self.assertAlmostEqual(loaded.latest_solid.solids()[index].volume,936.,places=6)
            with ZipFile(file) as old:
                values={key:old.read(key) for key in old.namelist()}
            m=json.loads(values['manifest.json'])
            m['version']=COMPONENT_LOFT_ARCHIVE-1
            values['manifest.json']=json.dumps(m)
            with ZipFile(file,'w') as new:
                for key,value in values.items():
                    new.writestr(key,value)
            with self.assertRaisesRegex(ValueError,'component Loft archive'):
                load_snapshot(file,include_feature_graph=True)


class ComponentLoftScopeViewportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_real_panel_pins_owned_target_and_history_can_reopen_from_root(self):
        graph,component,occurrence,p,q,index,record=fixture()
        plotter=pv.Plotter(off_screen=True,window_size=(560,440))
        self.addCleanup(plotter.close)
        plotter.suppress_rendering=True
        manager=ActionManager(plotter)
        manager.install_parametric_graph(graph,reset_history=True)
        manager.active_component_occurrence=occurrence
        dialog=LoftDialog(manager)
        self.addCleanup(dispose_viewport_test_widget,dialog)
        dialog.sections=[(p.id,0),(q.id,0)]
        dialog.operation.setCurrentIndex(dialog.operation.findData('cut'))
        dialog._refresh_preview()
        self.assertIsNotNone(dialog.result_shape,dialog.message.text())
        self.assertEqual(dialog.component_target.currentData(),record)
        candidate=dialog.candidate
        created=candidate.features[-1]
        self.assertEqual(created.parameters[COMPONENT_LOFT_TARGET],record)
        self.assertEqual(len(candidate.features),len(graph.features)+1)
        self.assertIs(manager.parametric_graph,graph)
        dialog.reject()
        manager.install_parametric_graph(candidate,component_new_body=True)
        manager.active_component_occurrence=None
        editor=LoftDialog(manager,feature_id=created.id)
        self.addCleanup(dispose_viewport_test_widget,editor)
        self.assertEqual(editor.component_target.currentData(),record)
        self.assertIsNotNone(editor.result_shape,editor.message.text())
        editor.reject()
        self.assertTrue(manager.undo_solid())
