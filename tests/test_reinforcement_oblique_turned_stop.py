"""Exact directional To Next on oblique prisms and stepped native meridians."""
from pathlib import Path
from tempfile import TemporaryDirectory
import math
import unittest

import build123d as cad
from scipy.integrate import quad

from UI.model.body_visibility import solid_body_reference
from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.reinforcement import scoped_reinforcement
from UI.model.reinforcement_directional_limit import (
    certified_directional_prism,certified_directional_turned,DIRECTIONAL_PRISM_STOP,DIRECTIONAL_PRISM_STOP_ARCHIVE,
)
from UI.model.sketch_projection_curves import sketch_curve_name
from UI.model.snapshot import save_snapshot,load_snapshot
from test_reinforcement_directional_prism import prism
from test_round_face_modifications import _frozen,_brep
from test_sheet_base_flange import archive_version


def turn(waist=False):
    sections=[(5.,5.),(3.,8.),(5.,11.)] if waist else [(3.,5.),(5.,8.)]
    pieces=[cad.Solid.make_cylinder(radius,3.,cad.Plane((0.,0.,z))) for radius,z in sections]
    return pieces[0].fuse(*pieces[1:])


def section_volume():
    area=quad(lambda y:math.sqrt(9.-y*y)-2.,-.1,.1,epsabs=1.e-11)[0]
    return 8.*.4-3.*area


class ObliqueTurnedToNextTest(unittest.TestCase):
    def test_inclined_ray_intersects_prism_footprint_and_axial_slab_once(self):
        target=prism()
        vector=cad.Vector(1.,0.,.4).normalized()
        normal=vector.cross(cad.Vector(0.,1.,0.)).normalized()
        self.assertTrue(certified_directional_prism(target,vector))
        start=cad.Edge.make_line((0.,-3.,-1.5),(0.,3.,-1.5))
        frame=cad.Plane(start.position_at(0.),x_dir=vector,z_dir=normal)
        result=scoped_reinforcement(cad.Part([target]),[start],frame,1.,0.,method='rib',
                                    to_next=True,operation='new_body',target_index=0,exact_directional=True)
        tool=result.shape.solids()[-1]
        self.assertAlmostEqual(tool.volume,36.*math.sqrt(1.+.4**2),places=6)
        self.assertEqual(sorted(round(f.center().X,6) for f in tool.faces()
                               if f.geom_type==cad.GeomType.PLANE and f.normal_at().X>.99),[5.,7.])

    def test_native_stepped_shoulder_web_has_two_exact_original_start_stations(self):
        target=turn()
        source=cad.Part([target])
        native=_brep(target)
        path=cad.Edge.make_line((2.,0.,0.),(4.,0.,0.))
        self.assertTrue(certified_directional_turned(target,(0.,0.,1.)))
        self.assertTrue(certified_directional_turned(target,(0.,0.,-1.)))
        self.assertFalse(certified_directional_turned(target,(.01,0.,1.)))
        result=scoped_reinforcement(source,[path],cad.Plane.XY,.2,0.,method='web',
                                    to_next=True,operation='new_body',target_index=0,exact_directional=True)
        tool=result.shape.solids()[-1]
        self.assertAlmostEqual(tool.volume,section_volume(),places=6)
        self.assertEqual(sorted(round(f.center().Z,6) for f in tool.faces()
                               if f.geom_type==cad.GeomType.PLANE and f.normal_at().Z>.99),[5.,8.])
        self.assertEqual(_brep(target),native)

    def test_turning_waist_with_two_intervals_is_never_certified(self):
        target=turn(waist=True)
        self.assertFalse(certified_directional_turned(target,(0.,0.,1.)))
        with self.assertRaisesRegex(ValueError,'one material interval'):
            scoped_reinforcement(cad.Part([target]),[cad.Edge.make_line((2.,0.,0.),(4.,0.,0.))],
                cad.Plane.XY,.2,0.,method='web',to_next=True,operation='new_body',target_index=0,exact_directional=True)

    def test_associative_turned_stock_archive_and_unchanged_timeline_identity(self):
        root=_frozen(turn())
        plane=Feature.create('Material plane','datum_plane',{})
        entity={'type':'line','points':['a','b']}
        profile=Feature.create('Web line','planar_sketch',{'points':{'a':[2.,0.],'b':[4.,0.]},'entities':[entity]},plane.id)
        graph=FeatureGraph([root,plane,profile])
        parameters={'curves':[[profile.id,sketch_curve_name(entity,0)]],
                    'thickness':.2,'operation':'new_body','to_next':True,
                    'reinforcement':{'wall':'center','target':solid_body_reference(graph.latest_solid.solids(),graph.body_names[root.id],0),
                                     DIRECTIONAL_PRISM_STOP:True}}
        step=Feature.create('To first complete turned support','web',parameters,root.id)
        result=graph.inserting(len(graph.features),[step])
        self.assertTrue(result.latest_solid.solids()[0].is_same(graph.latest_solid.solids()[0]))
        with TemporaryDirectory() as loc:
            file=Path(loc,'turned-stop.fcad')
            save_snapshot(file,result.latest_solid,[],[],feature_graph=result)
            self.assertEqual(archive_version(file),DIRECTIONAL_PRISM_STOP_ARCHIVE)
            loaded=load_snapshot(file,include_feature_graph=True)[-1]
            self.assertEqual(loaded.feature_step(step.id),step)
            self.assertAlmostEqual(loaded.latest_solid.solids()[-1].volume,section_volume(),places=6)
