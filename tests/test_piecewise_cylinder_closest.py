"""Finite cylindrical projection preserves exact BRep pieces and their roles."""
from copy import deepcopy
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock
from zipfile import ZipFile

import build123d as cad

from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.project_to_surface import (
    SurfaceProjectionReferenceLost, make_surface_projection, named_surface_projection_lines,
    rebuild_surface_projection, validate_surface_projection,
)
from UI.model.sketch_links import make_sketch_link
from UI.model.sketch_projection_curves import projectable_sketch_curves
from UI.model.sketch_piecewise_cylinder_closest import (
    PIECEWISE_CYLINDER_ARCHIVE, PIECEWISE_CYLINDER_CLOSEST, closest_piecewise_cylinder,
)
from UI.model.sketch_surface_projection_session import SketchSurfaceProjectionSession
from UI.model.snapshot import load_snapshot, save_snapshot
from test_planar_patch_surface import _brep
from test_round_guide_path_sweep import cylinder
from test_sheet_base_flange import archive_version
import test_sketch_scene_constraints as scene_fixture
import test_independent_sketch_projection as owner_fixture
import test_zz_sweep_native_guides as viewport


def projection_source():
    return cad.Edge.make_line((6,1,-3),(1,8,10))


class PiecewiseCylinderGeometryTest(unittest.TestCase):
    def assert_true_closest(self, path, source, support):
        before=(_brep(source),_brep(support))
        for piece in path.pieces:
            low,high=piece.domain
            for fraction in (0.,.07,.23,.49,.79,1.):
                input_point=cad.Vertex(*source.position_at(low + (high-low)*fraction))
                self.assertAlmostEqual(piece.edge.distance_to(input_point),support.distance_to(input_point),
                                       delta=1.e-6)
            for fraction in (0.,.29,.81,1.):
                self.assertLess(support.distance_to(cad.Vertex(*piece.edge.position_at(fraction))),2.e-7)
        self.assertEqual((_brep(source),_brep(support)),before)

    def test_sector_has_exact_generator_curve_and_rim_while_plateaus_stay_points(self):
        sector=cylinder((.55,1.3),(0.,5.))
        source=projection_source()
        result=closest_piecewise_cylinder(source,sector)
        self.assertEqual(result.roles,('start-middle','inside-middle','inside-top'))
        self.assertEqual([edge.geom_type for edge in result.edges],
                         [cad.GeomType.LINE,cad.GeomType.BEZIER,cad.GeomType.CIRCLE])
        self.assertTrue(result.edges[1].geom_adaptor().Bezier().IsRational())
        self.assertGreater(result.pieces[0].domain[0],0.)
        self.assertLess(result.pieces[-1].domain[1],1.)
        self.assertLess((result.edges[0].position_at(0.)-cad.Vector(5.*math.cos(.55),5.*math.sin(.55),0.)).length,
                        1.e-7)
        self.assertTrue(cad.Wire(result.edges).is_valid)
        self.assert_true_closest(result,source,sector)

    def test_full_band_rims_and_rigid_world_and_reverse_order_exactly(self):
        surface=cylinder(v=(0.,5.))
        source=projection_source()
        result=closest_piecewise_cylinder(source,surface)
        self.assertEqual(result.roles,('inside-bottom','inside-middle','inside-top'))
        self.assertEqual([edge.geom_type for edge in result.edges],
                         [cad.GeomType.CIRCLE,cad.GeomType.BEZIER,cad.GeomType.CIRCLE])
        pose=cad.Pos(4.,-20.,11.)*cad.Rot(20.,-35.,60.)
        moved=closest_piecewise_cylinder(source.reversed().moved(pose),surface.moved(pose))
        self.assertEqual(moved.roles,result.roles[::-1])
        self.assert_true_closest(moved,source.reversed().moved(pose),surface.moved(pose))
        for left,right in zip(moved.edges,reversed(result.edges),strict=True):
            for t in (0.,.3,.82,1.):
                self.assertLess((left.position_at(t)-right.reversed().moved(pose).position_at(t)).length,2.e-7)

    def test_ambiguity_gap_axis_and_irregular_face_fail_closed(self):
        face=cylinder((0.,math.pi/2),(0.,5.))
        miss=cad.Edge.make_line((-4.,-2.,1.),(-2.,-4.,4.))
        with self.assertRaisesRegex(ValueError,'ambiguous between'):
            closest_piecewise_cylinder(miss,face)
        through_axis=cad.Edge.make_line((-4.,0.,1.),(4.,0.,4.))
        with self.assertRaisesRegex(ValueError,'cylinder axis'):
            closest_piecewise_cylinder(through_axis,cylinder())
        with self.assertRaisesRegex(ValueError,'without holes'):
            closest_piecewise_cylinder(projection_source(),cylinder(holes=((.8,5.,.3),)))


def fixture():
    stock=viewport.frozen('Finite cylinder',cad.Solid.make_cylinder(5.,5.,cad.Plane.XY,angle=math.degrees(.75))
                          .rotate(cad.Axis.Z,math.degrees(.55)))
    source=projection_source()
    a,b=source.position_at(0.),source.position_at(1.)
    along=(b-a).normalized()
    normal=along.cross(cad.Vector(0,0,1)).normalized()
    frame=Feature.create('Source plane','datum_plane',
        {'origin':list(a),'normal':list(normal),'x_dir':list(along)})
    sketch=Feature.create('Oblique chord','planar_sketch',{'points':{'a':[0.,0.],'b':['reach',0.]},
        'entities':[{'type':'line','points':['a','b']}]},frame.id)
    target=Feature.create('Projection plane','datum_plane',{})
    output=Feature.create('Linked projection','planar_sketch',{'entities':[]},target.id)
    graph=FeatureGraph([stock,frame,sketch,target,output],{'reach':source.length})
    (key,_),=named_surface_projection_lines(graph.results[sketch.id])
    index=next(i for i,face in enumerate(graph.results[stock.id].faces()) if face.geom_type==cad.GeomType.CYLINDER)
    return graph,stock,sketch,output,target,key,index,source.length


class PiecewiseCylinderWorkflowTest(unittest.TestCase):
    def test_automatic_factory_uses_group_only_when_needed_and_recovers_live_dependents(self):
        graph,stock,sketch,output,target,key,index,reach=fixture()
        shape=graph.results[stock.id]
        link,geometry=make_surface_projection(sketch.id,graph.results[sketch.id],key,stock.id,shape,index,
                                               graph.body_names[stock.id],closest=True)
        self.assertEqual(link['direction_mode'],PIECEWISE_CYLINDER_CLOSEST)
        self.assertEqual(link['section_roles'],['start-middle','inside-middle','inside-top'])
        self.assertEqual(link['section_topology'],[{'closed':False,'types':['LINE','BEZIER','CIRCLE']}])
        graph.edit(output.id,parameters={'entities':[],'links':[link]})
        live=graph.results[output.id]
        downstream,_=make_sketch_link('include','sketch_curve',output.id,live,1,None,live.plane)
        include=Feature.create('Downstream 3D Include','planar_sketch',{'entities':[],'links':[downstream]},target.id)
        built=graph.inserting(len(graph.features),[include])
        names=tuple(name for name,edge in geometry.edges)
        built.set_parameters({'reach':reach*.93})
        self.assertEqual(tuple(name for name,edge in built.results[output.id].linked_edges),names)
        self.assertNotIn(include.id,built.blocked)
        built.set_parameters({'reach':reach*.48})
        self.assertIn(link['id'],built.link_issues[output.id])
        self.assertEqual(tuple(name for name,edge in built.results[output.id].linked_edges),names)
        self.assertNotIn(downstream['curve'],dict(projectable_sketch_curves(built.results[output.id])))
        self.assertIn(include.id,built.blocked)
        built.set_parameters({'reach':reach})
        self.assertNotIn(include.id,built.blocked)
        self.assertFalse(built.link_issues.get(output.id))
        self.assertEqual(tuple(name for name,edge in built.results[output.id].linked_edges),names)
        bad=deepcopy(link)
        bad['section_roles'][0]='bogus'
        with self.assertRaisesRegex(ValueError,'boundary roles'):
            validate_surface_projection(bad)
        bad['section_roles'][0]='end-middle'
        with self.assertRaises(SurfaceProjectionReferenceLost):
            rebuild_surface_projection(bad,built.results[sketch.id],shape,graph.body_names[stock.id])
        with TemporaryDirectory() as loc:
            file=Path(loc,'closest-sector.fcad')
            save_snapshot(file,built.latest_solid,[],[],feature_graph=built)
            self.assertEqual(archive_version(file),PIECEWISE_CYLINDER_ARCHIVE)
            loaded=load_snapshot(file,include_feature_graph=True)[-1]
            self.assertEqual(tuple(name for name,edge in loaded.results[output.id].linked_edges),names)
            self.assertNotIn(include.id,loaded.blocked)
            with ZipFile(file) as old:
                entries={name:old.read(name) for name in old.namelist()}
            meta=json.loads(entries['manifest.json'])
            meta['version']=PIECEWISE_CYLINDER_ARCHIVE-1
            entries['manifest.json']=json.dumps(meta)
            with ZipFile(file,'w') as lower:
                for name,data in entries.items():
                    lower.writestr(name,data)
            with self.assertRaisesRegex(ValueError,'finite cylindrical Closest Point archive'):
                load_snapshot(file)

    def test_real_projection_preview_reviews_ordered_chain_and_preserves_mode_on_relink(self):
        graph,stock,sketch,output,target,key,index,reach=fixture()
        manager=ActionManager(None)
        manager.sketch_editing=True
        manager.history_edit_graph,manager.history_edit_id=graph,output.id
        manager.plotter=Mock()
        manager.draw_sketch_edge=Mock(side_effect=lambda *a,**k: Mock())
        manager.refresh_camera_clipping=Mock()
        manager.status_callback=Mock()
        manager.document_units='mm'
        session=SketchSurfaceProjectionSession(manager,sketch.id,stock.id,lambda:('closest',None))
        self.addCleanup(session.close)
        session.source=key
        session.face=index
        session._preview_faces((index,))
        self.assertEqual(len(session.preview),3)
        self.assertEqual(session.preview_link['direction_mode'],PIECEWISE_CYLINDER_CLOSEST)
        self.assertIn('Closest path preview: 1 curves, 3 native edges.',manager.status_callback.call_args.args[0])
        self.assertEqual(len(session.section_actors['1:1']),3)
        self.assertEqual(graph.feature_step(output.id).parameters.get('links'),None)
        session.original_mode=PIECEWISE_CYLINDER_CLOSEST
        session.original_round_recipe = (
            session.preview_link['section_topology'], session.preview_link['section_roles'],
            session.preview_link.get('section_ring'))
        kept,replacement=session._build_link(index,graph,'closest',None)
        self.assertEqual(kept['section_roles'],session.preview_link['section_roles'])
        self.assertEqual(len(replacement.edges),3)
        session.original_round_recipe = (
            kept['section_topology'], ['end-middle', 'inside-middle', 'inside-top'], kept.get('section_ring'))
        with self.assertRaisesRegex(ValueError,'must keep the original round boundary roles'):
            session._build_link(index,graph,'closest',None)


class PiecewiseCylinderViewportTest(unittest.TestCase):
    setUpClass=classmethod(viewport.NativeGuideViewportTest.setUpClass.__func__)

    def test_native_panel_three_pieces_apply_and_one_undo(self):
        graph,stock,sketch,output,target,key,index,reach=fixture()
        manager,_=scene_fixture.SketchSceneConstraintsTest.viewport(self,output,graph)
        owner=owner_fixture.IndependentSketchProjectionTest.owner(self,manager)
        self.addCleanup(scene_fixture.dispose_viewport_test_widget,owner.window)
        original=graph.to_data()

        def show(panel):
            panel.session=manager.sketch_modifier
            owner.sketch_modifier_panel=panel
            self.addCleanup(scene_fixture.dispose_viewport_test_widget,panel)

        def choose(kind,title,*,allowed):
            wanted=sketch.id if kind=='sketch_curve' else stock.id
            self.assertIn(wanted,allowed)
            return wanted

        owner.show_sketch_modifier_panel=show
        owner.choose_sketch_link_source=choose
        errors=[]
        owner.report_status=errors.append
        self.assertTrue(owner.start_sketch_surface_projection(),errors)
        panel,session=owner.sketch_modifier_panel,manager.sketch_modifier
        self.addCleanup(manager.stop_sketch_modifier)
        from PySide6 import QtWidgets

        mode=panel.findChild(QtWidgets.QComboBox)
        mode.setCurrentIndex(mode.findData('closest'))
        session._picked_source=lambda:key
        session._picked_target=lambda:index
        manager._on_click()
        manager._on_click()
        row,=session.review_rows
        self.assertEqual(row.pieces,3)
        self.assertEqual(len(session.section_actors[row.key]),3)
        tree=panel.findChild(QtWidgets.QTreeWidget,'sketchIntersectionCurves')
        self.assertEqual(tree.accessibleName(),'Projected curves')
        self.assertEqual(tree.topLevelItemCount(),1)
        tree.setCurrentItem(tree.topLevelItem(0))
        self.assertEqual(session.highlighted_section,row.key)
        self.assertEqual(manager.history_edit_graph.to_data(),original)
        panel.apply_button.click()
        panel.done_button.click()
        result=manager.history_edit_graph
        link,=result.feature_step(output.id).parameters['links']
        self.assertEqual(link['direction_mode'],PIECEWISE_CYLINDER_CLOSEST)
        self.assertEqual(link['section_roles'],['start-middle','inside-middle','inside-top'])
        self.assertEqual(len(result.results[output.id].linked_edges),3)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(),original)
