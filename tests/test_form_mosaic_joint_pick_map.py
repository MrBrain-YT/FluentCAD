"""Independent physical ownership and depth gates for the mosaic picker."""
from unittest import TestCase
import numpy as np

from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.form_mosaic_joint_edit import mosaic_joints,native_mosaic_joint
from UI.model.form_mosaic_joint_pick import MosaicJointPickMap
from UI.model.native_surface_selection import SurfaceDisplaySource
from test_form_mosaic_joint_edit import state


class FormMosaicJointPickMapTest(TestCase):
    def test_owner_depth_and_vertex_priority_match_actual_native_mesh_provenance(self):
        graph,features,step,_=state(tilted=False);body=graph.results[step.id]
        mesh=b123d_to_pro_mesh(body.shell);source=SurfaceDisplaySource(step.id,body,object(),mesh,mesh.GetMTime())
        joints=dict(enumerate(mosaic_joints(graph,step.id)));mapping=MosaicJointPickMap(source,joints)
        seam_id=next(i for i,j in joints.items() if j.kind=='seam' and (features[0].id,('u+',)) in j.owners)
        corner_id=next(i for i,j in joints.items() if j.kind=='junction' and len(j.owners)==4)
        first_cell=int(np.flatnonzero(mapping.ids==mapping.face_sources.index(features[0].id))[0])
        other_cell=int(np.flatnonzero(mapping.ids==mapping.face_sources.index(features[2].id))[0])
        def project(p):return (float(p[0])*10.,float(p[1])*10.,.5+float(p[2])*.001)
        point=np.array(tuple(native_mosaic_joint(body,joints[seam_id]).position_at(.5)))
        cursor=project(point)[:2]
        self.assertEqual(mapping.pick(first_cell,cursor,point,project,.1,tolerance=5.),seam_id)
        self.assertIsNone(mapping.pick(other_cell,cursor,point,project,.1,tolerance=5.))
        self.assertIsNone(mapping.pick(first_cell,cursor,point+np.array((0.,0.,5.)),project,.1,tolerance=5.))
        vertex=tuple(native_mosaic_joint(body,joints[corner_id]).center())
        self.assertEqual(mapping.pick(first_cell,project(vertex)[:2],vertex,project,.1,tolerance=5.),corner_id)
        self.assertIsNone(mapping.pick(-1,cursor,point,project,.1,tolerance=5.))
        self.assertTrue(mapping.current(source))
        mesh.GetCellData().GetArray('face_id').SetValue(0,999);mesh.Modified()
        self.assertFalse(mapping.current(source))
        with self.assertRaisesRegex(ValueError,'certified face map'):
            MosaicJointPickMap(SurfaceDisplaySource(step.id,body,source.actor,mesh,mesh.GetMTime()),joints)
