"""Closed elliptic face loops retain their role after the original projection is lost."""
from math import pi
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad

from UI.model.feature_graph import Feature, FeatureGraph, sketch_profile_witness
from UI.model.sketch_face_relink import (
    ROUND_FACE_SUPPORT, _round_roles, make_reviewed_face_replacement, rebuild_round_face_projection,
)
from UI.model.sketch_links import make_sketch_link
from UI.model.sketch_lost_projections import lost_projections, relink_lost_projection
from UI.model.snapshot import load_snapshot, save_snapshot
from test_lost_round_face_relink import top


def conic(name, x, y, angle):
    return {'type':'ellipse','center':name,'radius_x':x,'radius_y':y,'rotation':angle}


def ellipse_pad(prefix, plane, x, major, *, opening):
    pts = {'center':[x,2.]}
    entities = [conic('center',major,5.,19.)]
    if opening:
        pts['hole'] = [x+.5,2.15]
        entities.append(conic('hole',2.,1.4,-38.))
    sketch = Feature.create(prefix+' sketch','planar_sketch',{'points':pts,'entities':entities},plane.id)
    solid = Feature.create(prefix+' pad','extrude',{'distance':4.,'profile_index':0},sketch.id)
    return sketch,solid


class EllipseFaceRelinkTest(TestCase):
    def test_exact_rotated_eccentric_ellipse_hole_reopens_and_keeps_profile_identity(self):
        plane = Feature.create('Base datum','datum_plane',{})
        original,out = ellipse_pad('Legacy',plane,-6.,7.,opening=True)
        replacement,new = ellipse_pad('New',plane,13.,'major',opening=True)
        consumer = Feature.create('Linked perimeter','planar_sketch',{'entities':[]},plane.id)
        graph = FeatureGraph([plane,original,out,replacement,new,consumer],{'major':8.})
        for key in (out.id,new.id):
            self.assertTrue(graph.results[key].is_valid)
            self.assertAlmostEqual(graph.results[key].volume,4*pi*((7 if key==out.id else 8)*5-2*1.4))
        edge = graph.results[out.id]
        link,_ = make_sketch_link('project','face',out.id,edge,top(edge),graph.body_names[out.id],cad.Plane.XY,link_id='elliptic-cap')
        link['anchors'].reverse()
        graph.edit(consumer.id,parameters={'entities':[],'links':[link]})
        sketch = graph.results[consumer.id]
        ring = next(i for i,face in enumerate(sketch.profiles) if face.inner_wires())
        solid = Feature.create('Witnessed hollow boss','extrude',{
            'distance':2.,'profile_index':ring,'profile_count':len(sketch.profiles),
            'profile_key':sketch.profile_keys[ring],'profile_witness':sketch_profile_witness(sketch,ring),
        },consumer.id)
        graph = graph.inserting(len(graph.features),[solid])
        graph.edit(original.id,parameters={'points':{'o':[-6.,2.]},'entities':[{'type':'circle','center':'o','radius':7.}]})
        lost, = lost_projections(graph,consumer.id)
        self.assertTrue(lost.can_relink)
        target = graph.results[new.id]
        selected = graph.feature_step(consumer.id).parameters['links'][0]
        ref,preview = make_reviewed_face_replacement(selected,new.id,target,top(target),graph.body_names[new.id],cad.Plane.XY)
        old = graph.results[consumer.id]
        update = relink_lost_projection(graph,consumer.id,lost.identifier,ref,preview)
        current = update.results[consumer.id]
        self.assertCountEqual(old.profile_keys,current.profile_keys)
        self.assertEqual(_round_roles(current.linked_edges,current.plane),_round_roles(old.linked_edges,old.plane))
        self.assertTrue(all(edge.geom_type == cad.GeomType.ELLIPSE for _,edge in current.linked_edges))
        self.assertAlmostEqual(update.results[solid.id].volume,2*pi*(8*5-2*1.4))
        with TemporaryDirectory() as root:
            path = Path(root,'Recovered elliptical ring.fcad')
            save_snapshot(path,update.latest_solid,[],[],feature_graph=update)
            reopened = load_snapshot(path,include_feature_graph=True)[-1]
        reopened.set_parameters({'major':9.})
        self.assertFalse(reopened.link_issues)
        self.assertAlmostEqual(reopened.results[solid.id].volume,2*pi*(9*5-2*1.4))
        persisted = reopened.feature_step(consumer.id).parameters['links'][0]
        witness = persisted[ROUND_FACE_SUPPORT]
        wrong = {**persisted,ROUND_FACE_SUPPORT:[*witness[:3],witness[3]+20.]}
        with self.assertRaisesRegex(ValueError,'no longer identifies one round face'):
            rebuild_round_face_projection(wrong,reopened.results[new.id],reopened.body_names[new.id],cad.Plane.XY)
        wrong[ROUND_FACE_SUPPORT] = [0.,0.,20.,0.]
        with self.assertRaisesRegex(ValueError,'Invalid round face plane witness'):
            rebuild_round_face_projection(wrong,reopened.results[new.id],reopened.body_names[new.id],cad.Plane.XY)

    def test_native_certification_rejects_conics_that_touch_or_cross_despite_clear_area_order(self):
        outer = cad.Edge.make_ellipse(8.,3.)
        for shift in (2.,2.7):
            inner = cad.Edge.make_ellipse(2.,1.,cad.Plane((0.,shift,0.)))
            with self.subTest(shift=shift), self.assertRaisesRegex(ValueError,'without touching or crossing'):
                _round_roles([('inner',inner),('outer',outer)],cad.Plane.XY)
        clear = cad.Edge.make_ellipse(2.,1.,cad.Plane((1.5,.5,0.)))
        self.assertEqual(set(_round_roles([('inner',clear),('outer',outer)],cad.Plane.XY)),{'inner','outer'})
