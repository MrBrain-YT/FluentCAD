"""Geometry and history regressions for analytic division and face restoration."""

from dataclasses import replace
import io
import json
import math
from pathlib import Path
import tempfile
import unittest
from zipfile import ZipFile

import build123d as cad

from UI.model.body_visibility import solid_body_reference
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.geometry_references import make_reference
from UI.model.heal_face_partitions import HEAL_PARTITIONS, heal_face_partitions
from UI.model.legacy_conversion import encode_body
from UI.model.replace_round_support import replace_round_band
from UI.model.round_surface_support import ANALYTIC_CLOSEST, ANALYTIC_REPLACEMENT, ANALYTIC_SPLIT_TOOL, support_of
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.split_body_surface import split_body_with_surface
from UI.model.split_face import split_face

CONE = cad.GeomType.CONE
CYLINDER = cad.GeomType.CYLINDER
SPHERE = cad.GeomType.SPHERE
PLANE = cad.GeomType.PLANE


def _brep(shape):
    result = io.BytesIO()
    cad.export_brep(shape, result)
    return result.getvalue()


def _box(x, y, z, position):
    return cad.Solid.make_box(x, y, z, cad.Plane(origin=position))


def _face(body, kind):
    return next(face for face in body.faces() if face.geom_type == kind)


def _index(body, wanted):
    return next(i for i, face in enumerate(body.faces()) if face.is_same(wanted))


def _frozen(*bodies):
    return Feature.create('Original solids', 'frozen_body', {'brep':encode_body(cad.Part(list(bodies)))})


def _rings(*stations, radius=6., offset=0., open_curve=False, axis=None):
    features = []
    for i, z in enumerate(stations):
        carrier = Feature.create(f'Ring plane {i}', 'datum_plane',
                                 {'origin':[offset, 0., z], **({'normal':axis} if axis is not None else {})})
        if open_curve:
            params = {'points':{'a':[radius,0.],'b':[0.,radius],'m':[radius/2**.5,radius/2**.5]},
                      'entities':[{'type':'arc','points':['a','b','m']}]}
        else:
            params = {'points':{'center':[0.,0.]},'entities':[{'type':'circle','center':'center','radius':radius}]}
        features.extend((carrier,Feature.create(f'Ring {i}','planar_sketch',params,carrier.id)))
    return features


def _ref(graph, feature, face):
    shape = graph.results[feature.id]
    i = _index(shape, face)
    return make_reference(feature.id, shape, 'face', i, graph.body_names[feature.id], body_frame=True)


def _tool_list(features):
    return [{'kind':'sketch','feature_id':step.id} for step in features[1::2]]


def _native_band(kind):
    if kind == SPHERE:
        return cad.Solid.make_sphere(4.)
    frame = cad.Plane(origin=(0.,0.,-4.))
    return cad.Solid.make_cylinder(3.,8.,frame) if kind == CYLINDER else cad.Solid.make_cone(2.,4.,8.,frame)


def _round_partitions(solid, kind, stations):
    features = _rings(*stations)
    graph = FeatureGraph(features)
    return split_face(solid, {'kind':'face','index':_index(solid, _face(solid, kind))}, _tool_list(features),
                      results=graph.results, projection='closest', analytic_closest=True)


def _archive(graph, version, *, forged=False):
    with tempfile.TemporaryDirectory() as loc:
        file = Path(loc)/'analytic.fcad'
        save_snapshot(file, graph.latest_solid, [], [], feature_graph=graph)
        with ZipFile(file) as archive:
            members = {entry:archive.read(entry) for entry in archive.namelist()}
        manifest = json.loads(members['manifest.json'])
        if manifest['version'] != version:
            raise AssertionError(f'expected archive {version}, got {manifest["version"]}')
        restored = load_snapshot(file, include_feature_graph=True)[-1]
        if forged:
            manifest['version'] = 226
            members['manifest.json'] = json.dumps(manifest)
            with ZipFile(file,'w') as archive:
                for name, blob in members.items():
                    archive.writestr(name, blob)
            try:
                load_snapshot(file)
            except ValueError as exc:
                if 'round face edit format version' not in str(exc):
                    raise
            else:
                raise AssertionError('older bitstream illegally accepted round face mode')
        return restored


class RoundReplacementTest(unittest.TestCase):
    def test_coaxial_cylinder_to_frustum_and_back_respects_end_planes(self):
        origin = cad.Vector(5.,-4.,3.)
        frame = cad.Plane(origin, z_dir=(1.,2.,3.))
        cylinder = cad.Solid.make_cylinder(3.,8.,frame)
        before = _brep(cylinder)
        other = cad.Solid.make_cone(2.,6.,8.,frame)
        result = replace_round_band(cylinder,_face(cylinder,CYLINDER),_face(other,CONE))
        proof = support_of(_face(result,CONE))
        self.assertAlmostEqual(result.volume, 8.*math.pi*(4.+12.+36.)/3.)
        self.assertLess(proof.axis.cross(frame.z_dir).length,1.e-7)
        self.assertLess((proof.point(proof.start)-origin).length,1.e-7)
        restored = replace_round_band(result,_face(result,CONE),_face(cylinder,CYLINDER))
        self.assertAlmostEqual(restored.volume,cylinder.volume)
        self.assertEqual(_brep(cylinder),before)

    def test_narrow_tool_requires_extension_and_rejects_noncoaxial_tool(self):
        body = _native_band(CONE)
        source = _face(body,CONE)
        partial = cad.Solid.make_cone(3.,3.5,2.,cad.Plane(origin=(0,0,-1)),83.)
        patch = _face(partial,CONE)
        with self.assertRaisesRegex(ValueError,'does not cover'):
            replace_round_band(body,source,patch)
        expanded = replace_round_band(body,source,patch,extend=True)
        a,b = 2.25,4.25
        self.assertAlmostEqual(expanded.volume,math.pi*8.*(a*a+a*b+b*b)/3.)
        mismatch = patch.translate((.01,0,0))
        with self.assertRaisesRegex(ValueError,'same axis'):
            replace_round_band(body,source,mismatch,extend=True)
        fragile = _face(cad.Solid.make_cone(1.,4.,2.),CONE)
        with self.assertRaisesRegex(ValueError,'apex'):
            replace_round_band(body,source,fragile,extend=True)

    def test_sphere_replacement_keeps_both_planar_rim_stations(self):
        center = (5.,2.,-3.)
        layout = cad.Plane(origin=center,z_dir=(1.,0.,0.))
        first = cad.Solid.make_sphere(4.,layout,-30.,30.)
        tool = cad.Solid.make_sphere(5.,cad.Plane(origin=center,z_dir=(0.,1.,0.)))
        out = replace_round_band(first,_face(first,SPHERE),_face(tool,SPHERE))
        self.assertAlmostEqual(out.volume,math.pi*4.*(25.-4./3.))
        self.assertEqual(sorted(round(face.center().X,7) for face in out.faces() if face.geom_type==PLANE),[3.,7.])
        with self.assertRaisesRegex(ValueError,'concentric'):
            replace_round_band(first,_face(first,SPHERE),_face(tool.translate((0,0,.1)),SPHERE))
        smaller = cad.Solid.make_sphere(1.,layout)
        with self.assertRaisesRegex(ValueError,'beyond|preserve|cover'):
            replace_round_band(first,_face(first,SPHERE),_face(smaller,SPHERE),extend=True)

    def test_replacement_does_not_remove_other_features_or_partial_faces(self):
        base = _native_band(CONE)
        hole = cad.Solid.make_cylinder(.5,20.,cad.Plane(origin=(0,0,-10)))
        perforated = base.cut(hole).solids()[0]
        replacement = _face(cad.Solid.make_cone(3.,6.,12.,cad.Plane(origin=(0,0,-6))),CONE)
        before = _brep(perforated)
        with self.assertRaisesRegex(ValueError,'no unrelated'):
            replace_round_band(perforated,_face(perforated,CONE),replacement)
        self.assertEqual(_brep(perforated),before)
        wedge = cad.Solid.make_cone(2.,4.,8.,angle=160.)
        with self.assertRaisesRegex(ValueError,'full, unbroken'):
            replace_round_band(wedge,_face(wedge,CONE),replacement)

    def test_replacement_uses_named_bodies_and_exact_archive(self):
        base = _frozen(_native_band(CONE), cad.Solid.make_cylinder(4.,3.,cad.Plane(origin=(0,0,20))),
                       _box(4.,5.,6.,(30,0,0)))
        graph = FeatureGraph([base])
        stock = graph.latest_solid
        body, donor, collateral = stock.solids()
        args = {'target_faces':[_ref(graph,base,_face(body,CONE))],
                'replacement':{'kind':'face','reference':_ref(graph,base,_face(donor,CYLINDER))},
                'extend_replacement':True, ANALYTIC_REPLACEMENT: True}
        step = Feature.create('Round support replacement','replace_face',args,base.id)
        built = graph.inserting(1,[step])
        self.assertEqual(built.body_names[step.id],graph.body_names[base.id])
        self.assertEqual(built.reviewed_touched[step.id],graph.body_names[base.id][:1])
        self.assertAlmostEqual(built.latest_solid.solids()[0].volume,128.*math.pi)
        self.assertTrue(built.latest_solid.solids()[1].is_same(donor))
        self.assertTrue(built.latest_solid.solids()[2].is_same(collateral))
        loaded = _archive(built,227,forged=True)
        self.assertEqual(loaded.feature_step(step.id),step)
        for forged in (False,None,'true'):
            with self.subTest(forged=forged), self.assertRaises(ValueError):
                built.replacing(replace(step,parameters=args|{ANALYTIC_REPLACEMENT:forged}))


class CurvedBodySplitTest(unittest.TestCase):
    def test_spherical_patch_extends_to_a_closed_tool_without_touching_neighbor(self):
        body = _box(10.,10.,8.,(-5,-5,-4))
        untouched = _box(2.,3.,4.,(30,0,0))
        stock = cad.Part([untouched,body])
        patch = _face(cad.Solid.make_sphere(2.,cad.Plane.XY,-15.,15.,40.),SPHERE)
        before = [_brep(s) for s in stock.solids()]
        with self.assertRaisesRegex(ValueError,'does not divide'):
            split_body_with_surface(stock,1,patch)
        result = split_body_with_surface(stock,1,patch,extend=True,analytic_tool=True)
        self.assertTrue(result.solids()[0].is_same(untouched))
        volumes = sorted(s.volume for s in result.solids()[1:])
        sphere = (4./3.) * math.pi * 2.**3
        self.assertAlmostEqual(volumes[0],sphere)
        self.assertAlmostEqual(volumes[1],body.volume-sphere)
        self.assertEqual(before,[_brep(s) for s in stock.solids()])

    def test_extended_partial_cone_partitions_stock_across_fixed_nappe(self):
        body = _box(10.,10.,8.,(-5,-5,-4))
        patch = _face(cad.Solid.make_cone(2.,2.5,2.,cad.Plane.XY,85.),CONE)
        result = split_body_with_surface(body,0,patch,extend=True,analytic_tool=True)
        # radii at stock Z=-4 and +4 are 1 and 3 mm; no inverted nappe is installed.
        inside = math.pi*8.*(1+3+9)/3.
        self.assertAlmostEqual(min(s.volume for s in result.solids()),inside)
        self.assertAlmostEqual(result.volume,body.volume)
        below_apex = _box(10.,10.,3.,(-5,-5,-20))
        with self.assertRaisesRegex(ValueError,'interval|divide'):
            split_body_with_surface(below_apex,0,patch,extend=True,analytic_tool=True)

    def test_tool_reference_round_trips_and_off_mode_does_not_extend(self):
        target = _box(10.,10.,8.,(-5,-5,-4))
        # Tool patch is short and angularly limited; not all of it lies within stock.
        tool = cad.Solid.make_sphere(2.,cad.Plane((0,0,2.)),-10.,30.,70.)
        root = _frozen(target,tool)
        graph = FeatureGraph([root])
        bodies,names = graph.latest_solid.solids(),graph.body_names[root.id]
        link = _ref(graph,root,_face(bodies[1],SPHERE))
        args = {'target':solid_body_reference(bodies,names,0),
                'surface_tool':{'kind':'face','reference':link},'extend_tool':True,ANALYTIC_SPLIT_TOOL:True}
        feature = Feature.create('Sphere divides stock','split_body',args,root.id)
        result = graph.inserting(1,[feature])
        self.assertEqual(len(result.latest_solid.solids()),3)
        self.assertTrue(result.latest_solid.solids()[-1].is_same(bodies[1]))
        self.assertEqual(_archive(result,227).feature_step(feature.id),feature)
        with self.assertRaisesRegex(ValueError,'requires'):
            result.replacing(replace(feature,parameters=args | {'extend_tool':False}))


def _generators(*, count=2, terminal=8.):
    plane=Feature.create('Generator plane','datum_plane',{'normal':[0.,-1.,0.],'x_dir':[1.,0.,0.]})
    features=[{'type':'line','points':['right0','right1']}]
    if count==2:
        features.append({'type':'line','points':['left0','left1']})
    sketch=Feature.create('Two generators','planar_sketch',
                          {'points':{'right0':[3.,-8.],'right1':[3.,terminal],
                                     'left0':[-3.,-8.],'left1':[-3.,terminal]},
                           'entities':features},plane.id)
    return plane,sketch


class CircularSplitAndHealTest(unittest.TestCase):
    def test_cylindrical_conical_and_spherical_rings_are_exact_not_directional_extrusions(self):
        for kind in (CYLINDER,CONE,SPHERE):
            with self.subTest(kind=kind):
                stock = _native_band(kind)
                before = _brep(stock)
                updated, seams = _round_partitions(stock,kind,(1.5,))
                self.assertAlmostEqual(updated.volume,stock.volume,places=7)
                self.assertEqual(len(updated.faces()),len(stock.faces())+1)
                seam,=seams
                self.assertEqual(seam.geom_type,cad.GeomType.CIRCLE)
                if kind==CYLINDER:
                    self.assertAlmostEqual(seam.radius,3.)
                    self.assertAlmostEqual(seam.arc_center.Z,1.5)
                elif kind==SPHERE:
                    self.assertAlmostEqual(seam.radius,4.*6./math.hypot(6.,1.5))
                    self.assertAlmostEqual(seam.arc_center.Z,4.*1.5/math.hypot(6.,1.5))
                else:
                    # Test the perpendicular foot against the actual cone slope:
                    # (z_s - z_c) + slope * (r_s - r_c) = 0.
                    self.assertAlmostEqual(1.5-seam.arc_center.Z + .25*(6.-seam.radius),0.)
                    self.assertAlmostEqual(seam.radius,3.+.25*seam.arc_center.Z)
                self.assertEqual(before,_brep(stock))

    def test_only_selected_partition_heals_and_second_ring_remains(self):
        for kind in (CYLINDER,CONE,SPHERE):
            with self.subTest(kind=kind):
                stock = _native_band(kind)
                subdivided,seams = _round_partitions(stock,kind,(-2.,1.5))
                other = _box(4.,6.,8.,(25.,0.,0.))
                body = cad.Part([subdivided.solids()[0],other])
                selected = sorted((i for i,f in enumerate(body.faces()) if f.geom_type==kind),
                                  key=lambda i: body.faces()[i].center().Z)
                old = _brep(body)
                pass_through = sorted(seams,key=lambda e:e.arc_center.Z)[1]
                updated = heal_face_partitions(body,selected[:2])
                self.assertTrue(updated.solids()[1].is_same(other))
                after = tuple(updated.solids()[0].faces())
                self.assertEqual(len(after),len(stock.faces())+1)
                self.assertAlmostEqual(updated.solids()[0].volume,stock.volume)
                self.assertTrue(any(e.geom_type==cad.GeomType.CIRCLE and
                                    (e.arc_center-pass_through.arc_center).length<1.e-7 and
                                    abs(e.radius-pass_through.radius)<1.e-7 for patch in after for e in patch.edges()))
                with self.assertRaisesRegex(ValueError,'removable seam'):
                    heal_face_partitions(body,selected[::2])
                self.assertEqual(old,_brep(body))

    def test_two_generators_and_one_ring_make_four_exact_round_regions(self):
        for kind in (CYLINDER,CONE):
            with self.subTest(kind=kind):
                stock=_native_band(kind)
                generators=list(_generators())
                ring=_rings(.8)
                graph=FeatureGraph([*generators,*ring])
                selection={'kind':'face','index':_index(stock,_face(stock,kind))}
                result,seams=split_face(stock,selection,_tool_list([*generators,*ring]),results=graph.results,
                                        projection='closest',analytic_closest=True)
                self.assertEqual(len([face for face in result.faces() if face.geom_type==kind]),4)
                self.assertAlmostEqual(result.volume,stock.volume,places=7)
                traced=sum(edge.length for edge in seams if edge.geom_type==cad.GeomType.LINE)
                self.assertAlmostEqual(traced,16.*(math.hypot(1.,.25) if kind==CONE else 1.))
                original=_brep(stock)
                smaller=list(_generators(count=1))
                single=FeatureGraph(smaller)
                with self.assertRaisesRegex(ValueError,'two distinct'):
                    split_face(stock,selection,_tool_list(smaller),results=single.results,
                               projection='closest',analytic_closest=True)
                shorter=list(_generators(terminal=1.))
                wrong=FeatureGraph(shorter)
                with self.assertRaisesRegex(ValueError,'both end rims'):
                    split_face(stock,selection,_tool_list(shorter),results=wrong.results,
                               projection='closest',analytic_closest=True)
                self.assertEqual(_brep(stock),original)

    def test_round_split_fails_closed_for_open_offset_duplicated_or_rim_inputs(self):
        stock = _native_band(CYLINDER)
        faceref = {'kind':'face','index':_index(stock,_face(stock,CYLINDER))}
        for features, reason in ((_rings(0.,open_curve=True),'complete sketch circles'),
                                 (_rings(0.,offset=.5),'coaxial'),
                                 (_rings(0.,0.),'same closest-point'),
                                 (_rings(4.),'falls on a rim')):
            with self.subTest(reason=reason):
                graph=FeatureGraph(features)
                with self.assertRaisesRegex(ValueError,reason):
                    split_face(stock,faceref,_tool_list(features),results=graph.results,
                               projection='closest',analytic_closest=True)
        features=_rings(0.)
        with self.assertRaisesRegex(ValueError,'requires a planar'):
            split_face(stock,faceref,_tool_list(features),results=FeatureGraph(features).results,projection='closest')

    def test_linked_split_and_heal_replay_archive_and_never_resurrect_stale_tool(self):
        original = _frozen(_native_band(CYLINDER),_box(4.,5.,6.,(20,0,0)))
        rings = _rings(0.)
        graph=FeatureGraph([original,*rings])
        solid = graph.latest_solid.solids()[0]
        args={'faces':[{'kind':'face','reference':_ref(graph,original,_face(solid,CYLINDER))}],
              'tools':_tool_list(rings),'split_projection':'closest',ANALYTIC_CLOSEST: True}
        separate=Feature.create('Closest ring','split_face',args,original.id)
        revised=graph.inserting(len(graph.features),[separate])
        refs=[_ref(revised,separate,f) for f in revised.latest_solid.solids()[0].faces() if f.geom_type==CYLINDER]
        joined=Feature.create('Remove seam','delete_face_heal',{'target_faces':refs,HEAL_PARTITIONS:True},separate.id)
        final=revised.inserting(len(revised.features),[joined])
        self.assertEqual(feature_dependencies(separate),{original.id,rings[-1].id})
        self.assertEqual(final.body_names[joined.id],graph.body_names[original.id])
        self.assertEqual(len(final.latest_solid.solids()[0].faces()),3)
        restored=_archive(final,227)
        self.assertEqual(restored.feature_step(joined.id),joined)
        blocked=restored.with_suppression([rings[-1].id],True)
        self.assertIn(separate.id,blocked.blocked)
        self.assertIn(joined.id,blocked.blocked)
        self.assertTrue(final.latest_solid.solids()[1].is_same(graph.latest_solid.solids()[1]))
