"""Fixed point overlays use authored point identity, not display order."""
from dataclasses import dataclass
from types import SimpleNamespace
from unittest import TestCase

import build123d as cad
import numpy as np
import pyvista as pv

from UI.model.sketch_plane_preview import (
    STATIONARY_POINT_COLOR, SketchPlanePreview, stationary_redefine_preview_points,
)


def link(name,count=1):
    return {'id':name,'fallback':{'points':[[0.,0.,0.]]*count}}


def graph(items, world_points):
    sketch=SimpleNamespace(
        linked_points=tuple(cad.Vector(value) for value in world_points),
        detached_points=(),inline_spatial_points=(), mirror_points=(),pattern_points=(),
        constraint_status=None,plane=cad.Plane.XY,
    )
    feature=SimpleNamespace(parameters={'links':tuple(items)})
    return SimpleNamespace(results={'sketch':sketch}, feature_step=lambda _:feature)


@dataclass(eq=False)
class FakeActor:
    mesh: object
    options: dict
    bounds: bool = True

    def UseBoundsOff(self):
        self.bounds=False


class RecordingPlotter:
    def __init__(self):
        self.installed=[]
        self.removed=[]
        self.renders=0

    def add_mesh(self,mesh,**kwargs):
        actor=FakeActor(mesh,kwargs)
        self.installed.append(actor)
        return actor

    def remove_actor(self,actor,*,render):
        self.removed.append(actor)
        self.installed.remove(actor)
        if render:
            self.render()

    def render(self):
        self.renders+=1


class StationarySketchPointPreviewTest(TestCase):
    def plan(self,scene,ids):
        return SimpleNamespace(graph=scene,fixed_live_points=ids,fixed_curves=(),
                               support_face=None,support_surface=None,surface_extrusion_ids=(),face_extrusion_ids=(),
                               retained_moves=(),rigid_consumer_ids=(),local_booleans=(),
                               owned_consumer_bodies=())

    def test_matches_fixed_ids_when_links_have_other_point_counts_or_reordered_slots(self):
        fixed=(4.,2.,1.)
        before=graph([link('many',2),link('fixed'),link('only_edge',0)],[(1,0,0),(2,0,0),fixed])
        after=graph([link('fixed'),link('only_edge',0),link('many',2)],[fixed,(0,1,1),(0,2,1)])
        old_slots,new_slots,points=stationary_redefine_preview_points(before,'sketch',self.plan(after,('fixed',)))
        self.assertEqual((old_slots,new_slots,points),((2,),(0,),(fixed,)))

    def test_coincident_link_ids_collapse_only_in_preview_and_exclude_both_slots(self):
        world=(4.,2.,1.)
        scene=graph([link('ray'),link('vertex')],[world,world])
        result=stationary_redefine_preview_points(scene,'sketch',self.plan(scene,('ray','vertex')))
        self.assertEqual(result,((0,1),(0,1),(world,)))
        self.assertEqual(len(scene.results['sketch'].linked_points),2)

    def test_unmatched_names_moving_geometry_and_ambiguous_point_rows_are_refused(self):
        scene=graph([link('fixed')],[(1,2,3)])
        cases=((graph([link('changed')],[(1,2,3)]),('fixed',)),
               (graph([link('fixed')],[(1,2,4)]),('fixed',)),
               (graph([link('fixed',2)],[(1,2,3),(1,2,3)]),('fixed',)),
               (graph([link('fixed'),link('fixed')],[(1,2,3),(1,2,3)]),('fixed',)),
               (scene,('fixed','fixed')),
               (graph([link('fixed')],[(1,2,float('nan'))]),('fixed',)),
               (graph([link('fixed'),link('bad')],[(1,2,3)]),('fixed',)))
        for row,ids in cases:
            with self.subTest(ids=ids,rows=len(row.results['sketch'].linked_points)),self.assertRaises(ValueError):
                stationary_redefine_preview_points(scene,'sketch',self.plan(row,ids))

    def test_preview_plan_switch_and_failed_review_remove_every_stationary_actor(self):
        from unittest.mock import patch

        world=(4.,2.,1.)
        before=graph([link('fixed'),link('moves')],[world,(1.,0.,0.)])
        after=graph([link('fixed'),link('moves')],[world,(0.,1.,0.)])
        invalid=graph([link('fixed'),link('moves')],[(4.,2.,2.),(0.,1.,0.)])
        plotter=RecordingPlotter()
        untouched=plotter.add_mesh(pv.PolyData(np.asarray([(0.,0.,0.)])),pickable=True)
        preview=SketchPlanePreview(plotter,before,'sketch')
        plan=self.plan(after,('fixed',))
        with patch('UI.model.sketch_plane_preview.projectable_sketch_curves',return_value=()):
            preview.show(plan)
            fixed,=(actor for actor in preview.actors if actor.options['color']==STATIONARY_POINT_COLOR)
            self.assertFalse(fixed.options['pickable'])
            self.assertFalse(fixed.options['reset_camera'])
            self.assertFalse(fixed.bounds)
            self.assertListEqual(fixed.mesh.points.tolist(),[list(world)])
            self.assertListEqual(preview.original[1].tolist(),[[1.,0.,0.]])
            self.assertListEqual(preview.pending[1].tolist(),[[0.,1.,0.]])
            rendered=plotter.renders
            preview.show(plan)
            self.assertEqual(plotter.renders,rendered)

            preview.show(self.plan(after,()))
            self.assertIn(fixed,plotter.removed)
            self.assertIsNone(preview.stationary_geometry)
            self.assertListEqual(preview.original[1].tolist(),[list(world),[1.,0.,0.]])
            self.assertListEqual(preview.pending[1].tolist(),[list(world),[0.,1.,0.]])
            preview.show(self.plan(invalid,('fixed',)))
            self.assertEqual(plotter.installed,[untouched])
            self.assertIsNone(preview.stationary_geometry)
            self.assertIsNone(preview.pending)
            preview.show(plan)
            self.assertIsNotNone(preview.stationary_geometry)
            preview.close()
            self.assertIsNone(preview.original)
            self.assertEqual(plotter.installed,[untouched])
