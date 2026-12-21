"""Cross-feature regression: persistence, broken dependencies, and stable solid lineage.

These cases exercise adjacent B46 features in a single Timeline or document
archive. Individual tool tests do not cover a reader finding a newer recipe
only in undo/redo, a tool turning into its own target, or all changes being
rolled back together after the second branch fails.
"""
from dataclasses import replace
import hashlib
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import zipfile

import build123d as cad

from test_round_face_modifications import _brep, _frozen
from test_zz_boundary_fill_groups import default_groups, stock as boundary_stock
from test_zz_curved_blind_mouths import picked_pocket, radial_cut
from test_zz_prismatic_side_walls import stock as pierced_prism, wall
from test_zz_split_body_native_partition import plane, sheet, roof_graph, solve
from test_zz_sketch_cone_vector_link import layout, link_for
from UI.model.advanced_seam_domains import HEAL_ADVANCED_PARTITIONS, HEAL_ADVANCED_PARTITIONS_VERSION
from UI.model.boundary_fill import boundary_cells
from UI.model.boundary_fill_groups import BOUNDARY_FILL_GROUPS, pack_boundary_groups
from UI.model.boundary_fill_tool_options import BOUNDARY_TOOL_OPTIONS
from UI.model.combine_body_groups import COMBINE_BODY_GROUPS
from UI.model.cone_line_projection import VECTOR_CONE_NEAR
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.geometry_references import make_reference
from UI.model.heal_blind_pockets import HEAL_BLIND_POCKETS, HEAL_CURVED_MOUTHS
from UI.model.heal_face_partitions import HEAL_PARTITIONS
from UI.model.offset_face_sets import pack_offset_sets
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.split_body_mixed import MIXED_BODY_SPLIT
from UI.model.split_body_native_partition import pack_native_partition, prepare_native_partition


def digest(shape):
    return hashlib.sha256(_brep(shape)).hexdigest()


def row_reference(shape, source_id, names, face):
    index, = (i for i,item in enumerate(shape.faces()) if face.is_same(item))
    reference = make_reference(source_id,shape,'face',index,names,body_frame=True)
    reference['track_survivors'] = False
    return reference


def face_pick(shape,source_id,names,face):
    return {'kind':'face','reference':row_reference(shape,source_id,names,face)}


def snapshot_records(path):
    with zipfile.ZipFile(path) as archive:
        return {name:archive.read(name) for name in archive.namelist()}


def save_forged(entries,path,**changes):
    entries=dict(entries)
    manifest=json.loads(entries['manifest.json'])
    manifest.update(changes)
    entries['manifest.json']=json.dumps(manifest)
    with zipfile.ZipFile(path,'w') as archive:
        for name,value in entries.items():
            archive.writestr(name,value)


def file_digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def build_healed_cylinder_and_torus():
    cylinder=cad.Solid.make_cylinder(8.,14.).cut(radial_cut())
    torus=cad.Solid.make_torus(8.,2.,plane=cad.Plane(origin=(50.,0.,0.)))
    base=_frozen(cylinder,torus)
    graph=FeatureGraph([base])
    names=graph.body_names[base.id]
    shape=graph.latest_solid
    picks=picked_pocket(shape.solids()[0])
    heal=Feature.create('Close the radial blind pocket','delete_face_heal',
                       {'target_faces':[row_reference(shape,base.id,names,face) for face in picks],
                        HEAL_BLIND_POCKETS:True,HEAL_CURVED_MOUTHS:True},base.id)
    healed=graph.inserting(1,[heal])
    native=healed.latest_solid
    ring=next(face for face in native.faces() if face.geom_type==cad.GeomType.TORUS)
    split=Feature.create('Separate the upper and lower round regions','split_face',
                         {'faces':[face_pick(native,heal.id,names,ring)],
                          'tools':[{'kind':'plane','origin':[0.,0.,0.],'normal':[0.,0.,1.]}]},heal.id)
    partitioned=healed.inserting(2,[split])
    regions=[f for f in partitioned.latest_solid.faces() if f.geom_type==cad.GeomType.TORUS]
    resolve=Feature.create('Remove only the torus dividing seams','delete_face_heal',
                            {'target_faces':[row_reference(partitioned.latest_solid,split.id,names,face) for face in regions],
                             HEAL_PARTITIONS:True,HEAL_ADVANCED_PARTITIONS:True},split.id)
    final=partitioned.inserting(3,[resolve])
    return graph,healed,partitioned,final,(base,heal,split,resolve)


class ReleaseArchiveCompositionTest(unittest.TestCase):
    def test_curved_heal_split_and_merge_keep_different_named_bodies(self):
        before,healed,partitioned,final,(base,heal,split,resolve)=build_healed_cylinder_and_torus()
        names=before.body_names[base.id]
        self.assertEqual(len(names),2)
        self.assertEqual(healed.body_names[heal.id],names)
        self.assertEqual(partitioned.body_names[split.id],names)
        self.assertEqual(final.body_names[resolve.id],names)
        self.assertEqual(len(healed.latest_solid.solids()[0].faces()),3)
        self.assertEqual(len(partitioned.latest_solid.solids()[1].faces()),2)
        self.assertEqual(len(final.latest_solid.solids()[1].faces()),1)
        self.assertTrue(final.latest_solid.solids()[0].is_same(healed.results[heal.id].solids()[0]))
        self.assertAlmostEqual(final.latest_solid.solids()[1].volume,2.*math.pi**2*8.*4.,places=6)
        self.assertAlmostEqual(final.latest_solid.solids()[0].volume,math.pi*64.*14.,places=5)

    def test_highest_version_found_only_in_redo_and_rebuilt_exactly(self):
        _,healed,partitioned,final,(_,_,split,resolve)=build_healed_cylinder_and_torus()
        with TemporaryDirectory() as work:
            path=Path(work)/'History with new native recipes.fcad'
            save_snapshot(path,healed.latest_solid,[],[],feature_graph=healed,
                          graph_history={'undo':[],'redo':[final.to_data(),partitioned.to_data()]})
            bundle=snapshot_records(path)
            saved_bytes=file_digest(path)
            manifest=json.loads(bundle['manifest.json'])
            self.assertEqual(manifest['version'],HEAL_ADVANCED_PARTITIONS_VERSION)
            self.assertNotIn(resolve.id,[record['id'] for record in manifest['feature_graph']['features']])
            *_, restored,history=load_snapshot(path,include_feature_graph=True,include_graph_history=True)
            self.assertEqual(restored.to_data(),healed.to_data())
            self.assertEqual(len(history['redo']),2)
            rebuilt=FeatureGraph.from_data(history['redo'][0])
            self.assertEqual(rebuilt.body_names[resolve.id],final.body_names[resolve.id])
            self.assertEqual(len(rebuilt.results[split.id].solids()[1].faces()),2)
            self.assertAlmostEqual(rebuilt.latest_solid.volume,final.latest_solid.volume,places=6)
            bad=Path(work)/'Incompatible history.fcad'
            save_forged(bundle,bad,version=HEAL_ADVANCED_PARTITIONS_VERSION-1)
            with self.assertRaisesRegex(ValueError,'advanced seam healing archive'):
                load_snapshot(bad,include_feature_graph=True,include_graph_history=True)
            self.assertEqual(file_digest(path),saved_bytes)

    def test_read_only_rebuild_blocks_merge_if_partition_is_suppressed(self):
        _,_,_,final,(_,heal,split,resolve)=build_healed_cylinder_and_torus()
        original_data=final.to_data()
        unaffected=digest(final.results[heal.id].solids()[0])
        copy=final.with_suppression([split.id],True)
        self.assertIn(split.id,copy.blocked)
        self.assertIn(resolve.id,copy.blocked)
        self.assertNotIn(resolve.id,copy.results)
        self.assertEqual(digest(copy.results[heal.id].solids()[0]),unaffected)
        self.assertEqual(final.to_data(),original_data)


class ReviewedGraphCompositionTest(unittest.TestCase):
    def test_grouped_boundary_output_drives_independent_native_offset(self):
        root=_frozen(*boundary_stock())
        base=FeatureGraph([root],{'planeheight':'0 mm','boxdelta':'1 mm'})
        names=base.body_names[root.id]
        source=base.latest_solid
        cells=boundary_cells(source.solids()[:2],planes=(cad.Plane.XY,))
        action=Feature.create('Cut the left stock; create a lower-right body','boundary_fill',
             {'base_id':root.id,'boundary_tools':[{'kind':'body','reference':name} for name in names[:2]]+
              [{'kind':'plane','origin':'XY',BOUNDARY_TOOL_OPTIONS:{'extend':False,'offset':'planeheight'}}],
              BOUNDARY_FILL_GROUPS:pack_boundary_groups(source,names,cells,default_groups(cells)),
              'keep_tools':True},root.id)
        first=base.inserting(1,[action])
        named=first.body_names[action.id]
        created=first.latest_solid.solids()[-1]
        cap,=(face for face in created.faces() if face.normal_at().Z>.999)
        index,=(i for i,item in enumerate(first.latest_solid.faces()) if item.is_same(cap))
        settings=pack_offset_sets(first.latest_solid,action.id,named,[([index],'boxdelta',False)])
        follow=Feature.create('Raise the newly filled region','press_pull',settings,action.id)
        final=first.inserting(2,[follow])
        self.assertEqual(final.body_names[follow.id],named)
        self.assertAlmostEqual(final.latest_solid.solids()[0].volume,500.)
        self.assertAlmostEqual(final.latest_solid.solids()[-1].volume,480.)
        final.set_parameters({'planeheight':'1 mm','boxdelta':'2 mm'})
        self.assertEqual(final.body_names[follow.id],named)
        self.assertAlmostEqual(final.latest_solid.solids()[0].volume,600.)
        self.assertAlmostEqual(final.latest_solid.solids()[-1].volume,672.)
        saved=final.to_data()
        with self.assertRaises(ValueError):
            final.set_parameters({'planeheight':'20 mm'})
        self.assertEqual(final.to_data(),saved)
        self.assertAlmostEqual(final.latest_solid.solids()[-1].volume,672.)

    def test_native_finite_partition_retained_side_id_survives_reorder_and_offset(self):
        base,root,roof=roof_graph()
        names=base.body_names[root.id]
        stock=base.latest_solid
        rows=[sheet(roof.id),plane((0.,1.,0.))]
        prepared=prepare_native_partition(stock,root.id,names,0,rows,base.results,solve)
        partition=Feature.create('Keep only stock above the roof','split_body',
                                  pack_native_partition(prepared,rows,names,['pn','pp']),root.id)
        split=base.inserting(len(base.features),[partition])
        groups=split.body_names[partition.id]
        self.assertNotEqual(groups[0],groups[1])
        self.assertTrue(groups[0].endswith(':pn'))
        self.assertTrue(groups[1].endswith(':pp'))
        self.assertAlmostEqual(sum(s.volume for s in split.latest_solid.solids()),4300.,places=6)
        revised=split.with_suppression([roof.id],True)
        self.assertIn(partition.id,revised.blocked)
        self.assertNotIn(partition.id,revised.results)
        self.assertTrue(partition.parameters[MIXED_BODY_SPLIT]['finite_native_partition'])
        with TemporaryDirectory() as work:
            path=Path(work)/'Stable finite roof partition.fcad'
            save_snapshot(path,split.latest_solid,[],[],feature_graph=split)
            restored=load_snapshot(path,include_feature_graph=True)[-1]
            restored.set_parameters({'roofheight':'1 mm'})
            self.assertEqual(restored.body_names[partition.id],groups)
            self.assertAlmostEqual(sum(body.volume for body in restored.latest_solid.solids()),3900.,places=6)

    def test_no_boolean_role_may_silently_switch_after_prismatic_offset(self):
        outer=pierced_prism()
        tool=cad.Solid.make_cylinder(1.25,15.,cad.Plane(origin=(5.,-4.,-2.)))
        unrelated=cad.Solid.make_box(4.,4.,4.).translate((40.,0.,0.))
        trunk=_frozen(outer,tool,unrelated)
        graph=FeatureGraph([trunk],{'shift':'2 mm'})
        names=graph.body_names[trunk.id]
        source=graph.latest_solid
        candidate=wall(source.solids()[0])
        index,=(i for i,f in enumerate(source.faces()) if f.is_same(candidate))
        args=pack_offset_sets(source,trunk.id,names,[([index],'shift',False)],prismatic=True)
        edit=Feature.create('Edit exposed planar wall','press_pull',args,trunk.id)
        changed=graph.inserting(1,[edit])
        self.assertEqual(changed.body_names[edit.id],names)
        neighbour=cad.Solid.make_box(3.,2.,2.).translate((44.,0.,0.))
        # An independently inserted stock body remains a distinct target,
        # not a copy of the already edited input geometry.
        add=Feature.create('Extension block','primitive',{'type':'box','dimensions':[3.,2.,2.],
                           'position':list(neighbour.center())},edit.id)
        with_add=changed.inserting(2,[add])
        new_names=with_add.body_names[add.id]
        join_tool=next(name for name in new_names if name not in names)
        ops=[
            {'target':names[0],'tools':[names[1]],'operation':'cut','keep_tools':True},
            {'target':names[2],'tools':[join_tool],'operation':'join','keep_tools':False},
        ]
        combo=Feature.create('Cut ring and independently join neighbor','combine',
                             {COMBINE_BODY_GROUPS:ops},add.id)
        final=with_add.inserting(3,[combo])
        self.assertEqual(final.body_names[combo.id],names)
        self.assertAlmostEqual(final.latest_solid.solids()[2].volume,76.,places=6)
        self.assertAlmostEqual(final.latest_solid.solids()[0].volume,
                               (208.-math.pi-math.pi*1.25**2)*10.,places=6)
        original=final.to_data()
        final.set_parameters({'shift':'3 mm'})
        self.assertEqual(final.body_names[combo.id],names)
        self.assertAlmostEqual(final.latest_solid.solids()[2].volume,76.,places=6)
        with self.assertRaises(ValueError):
            final.edit(combo.id,parameters={COMBINE_BODY_GROUPS:[ops[0],dict(ops[1],tools=[names[0]])]})
        self.assertEqual(final.feature_step(combo.id).parameters,original['features'][-1]['parameters'])


class LinkedConicArchiveInteropTest(unittest.TestCase):
    def test_link_mode_and_post_surface_recipe_both_round_trip_in_archive_history(self):
        base,stock,source,receiver=layout()
        link,proof=link_for(base,stock,source,(1.,0.,.15))
        self.assertEqual(link['direction_mode'],VECTOR_CONE_NEAR)
        named=proof.edges[0][0]
        base.edit(receiver.id,parameters={'entities':[],'links':[link]})
        before=base.to_data()
        alt=FeatureGraph.from_data(before)
        alt.set_parameters({'endpoint':3.})
        with TemporaryDirectory() as work:
            path=Path(work)/'Model and linked conic history.fcad'
            save_snapshot(path,base.latest_solid,[],[],feature_graph=base,
                          graph_history={'undo':[],'redo':[alt.to_data()]})
            *_, opened,history=load_snapshot(path,include_feature_graph=True,include_graph_history=True)
            self.assertEqual(opened.to_data(),before)
            future=FeatureGraph.from_data(history['redo'][0])
            self.assertAlmostEqual(dict(opened.results[receiver.id].linked_edges)[named].position_at(1.).Y,2.)
            self.assertAlmostEqual(dict(future.results[receiver.id].linked_edges)[named].position_at(1.).Y,3.)
            self.assertTrue(opened.results[receiver.id].linked_edges)
            self.assertEqual(opened.body_names[stock.id],future.body_names[stock.id])

    def test_invalid_source_parameter_edit_rolls_back_the_previous_spatial_link(self):
        graph,stock,source,target=layout()
        link,geometry=link_for(graph,stock,source,(1.,0.,0.))
        graph.edit(target.id,parameters={'entities':[],'links':[link]})
        key=geometry.edges[0][0]
        before=graph.to_data()
        prior=dict(graph.results[target.id].linked_edges)[key]
        with self.assertRaisesRegex(ValueError,'grazes or misses'):
            graph.set_parameters({'endpoint':7.})
        self.assertEqual(graph.to_data(),before)
        self.assertEqual(graph.parameters['endpoint'],2.)
        current=dict(graph.results[target.id].linked_edges)[key]
        self.assertAlmostEqual(current.position_at(1.).Y,prior.position_at(1.).Y)
        graph.set_parameters({'endpoint':3.})
        self.assertAlmostEqual(dict(graph.results[target.id].linked_edges)[key].position_at(1.).Y,3.)

    def test_higher_native_seam_history_version_does_not_unpin_live_conic(self):
        main,taper,source,receiver=layout()
        linked,geometry=link_for(main,taper,source,(1.,0.,.15))
        main.edit(receiver.id,parameters={'entities':[],'links':[linked]})
        _,_,_,seam_history,(_,_,_,healed)=build_healed_cylinder_and_torus()
        with TemporaryDirectory() as work:
            path=Path(work)/'Conic with advanced seam recovery.fcad'
            save_snapshot(path,main.latest_solid,[],[],feature_graph=main,
                          graph_history={'undo':[seam_history.to_data()],'redo':[]})
            records=snapshot_records(path)
            header=json.loads(records['manifest.json'])
            self.assertEqual(header['version'],HEAL_ADVANCED_PARTITIONS_VERSION)
            *_, restored,history=load_snapshot(path,include_feature_graph=True,include_graph_history=True)
            now=dict(restored.results[receiver.id].linked_edges)
            key=geometry.edges[0][0]
            self.assertEqual(now[key].geom_type,geometry.edges[0][1].geom_type)
            self.assertAlmostEqual(now[key].position_at(1.).Y,2.)
            prior=FeatureGraph.from_data(history['undo'][0])
            self.assertEqual(len(prior.results[healed.id].solids()[1].faces()),1)
            self.assertEqual(prior.body_names[healed.id],seam_history.body_names[healed.id])
