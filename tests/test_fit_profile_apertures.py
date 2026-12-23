"""Fit-handle edits retain native complete circular and elliptical apertures."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps

from UI.model.ActionManager import ActionManager
from UI.model.constraints import fit_spline
from UI.model.feature_graph import Feature
from UI.model.fit_profile_apertures import named_fit_aperture_wires
from UI.model.sketch_fit_curvature import fit_curvature_graph
from UI.model.sketch_fit_handle_preview import FitHandleProfilePreview
from UI.model.sketch_fit_interior import interior_tangent_graph
from UI.model.sketch_fit_profile_tangent import certify_profile_tangent
from UI.model.sketch_fit_tangent import tangent_graph
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.split_face_review import native_face_area
from test_fit_profile_tangent import fixture


def aperture_fixture(*, edit_centers=None, pad=True):
    graph, sketch, _ = fixture(False)
    refined = sketch.parameters
    refined['points'].update(edit_centers or {'h1':[1.,-.8], 'h2':[4.,-.3]})
    refined['entities'] += [
        {'type':'circle','center':'h1','radius':.45},
        {'type':'ellipse','center':'h2','radius_x':.65,'radius_y':.42,'rotation':25.},
    ]
    graph.edit(sketch.id, parameters=refined)
    if not pad:
        return graph, graph.feature_step(sketch.id), None
    built = graph.results[sketch.id]
    face_index = next(i for i,face in enumerate(built.profiles) if len(face.inner_wires())==2)
    added = Feature.create('Named perforated pad','extrude',
        {**ActionManager.profile_selection_parameters(built,face_index), 'distance':3.7,'along_sketch_normal':True},sketch.id)
    return graph.inserting(len(graph.features),[added]),graph.feature_step(sketch.id),added


class FitProfileAperturesTest(unittest.TestCase):
    def test_cross_section_key_and_both_unedited_native_apertures_survive_fit_handles(self):
        graph, sketch, pad = aperture_fixture()
        source = graph.results[sketch.id]
        keys = set(source.profile_keys)
        prior = graph.to_data()
        expected = certify_profile_tangent(source, sketch.parameters['entities'], 0)
        self.assertEqual(expected,pad.parameters['profile_key'])
        first = tangent_graph(graph,sketch.id,0,0,[2.7,3.])
        final = interior_tangent_graph(first,sketch.id,0,1,[3.4,.28])
        result = final.results[sketch.id]
        self.assertEqual(set(result.profile_keys),keys)
        self.assertEqual(final.feature_step(pad.id),pad)
        original_holes = named_fit_aperture_wires(source,sketch.parameters['entities'])
        resulting_holes = named_fit_aperture_wires(result,result.entities)
        for old,new in zip(original_holes,resulting_holes,strict=True):
            a,b=old.edges()[0],new.edges()[0]
            np.testing.assert_allclose(tuple(a.position_at(.3)),tuple(b.position_at(.3)),atol=1.e-9)
            self.assertAlmostEqual(a.length,b.length,places=9)
        outer = result.profiles[result.profile_keys.index(expected)]
        props=GProp_GProps()
        err=BRepGProp.VolumePropertiesGK_s(final.latest_solid.wrapped,props,1.e-10,True,True)
        self.assertGreaterEqual(err,0.)
        self.assertAlmostEqual(props.Mass(),native_face_area(outer)*3.7,places=6)
        self.assertEqual(graph.to_data(),prior)
        with TemporaryDirectory() as directory:
            file=Path(directory,'fit-apertures.fcad')
            save_snapshot(file,final.latest_solid,[],[],feature_graph=final)
            loaded=load_snapshot(file,include_feature_graph=True)[-1]
        self.assertEqual(set(loaded.results[sketch.id].profile_keys),keys)
        self.assertEqual(loaded.body_names,final.body_names)
        self.assertAlmostEqual(loaded.latest_solid.volume,final.latest_solid.volume,places=7)

    def test_native_preview_keeps_holes_and_rejects_a_crossing_without_graph_mutation(self):
        graph, sketch, pad = aperture_fixture()
        prior = graph.to_data()
        source = graph.results[sketch.id]
        points = [source.constraint_status.points[key] for key in ('a','m','b')]
        base=fit_spline(points)
        checker=FitHandleProfilePreview.prepare(source,0,base.x,periodic=False)
        preview=checker.check(fit_spline(points,base.x,[[2.7,3.],None]))
        candidate=tangent_graph(graph,sketch.id,0,0,[2.7,3.])
        directly=candidate.results[sketch.id]
        expected=directly.profiles[directly.profile_keys.index(pad.parameters['profile_key'])]
        self.assertEqual(len(preview.inner_wires()),2)
        self.assertAlmostEqual(native_face_area(preview),native_face_area(expected),places=7)
        bad=fit_spline(points,base.x,[[2.,-70.],None])
        with self.assertRaises(ValueError):
            checker.check(bad)
        with self.assertRaises(ValueError):
            fit_curvature_graph(graph,sketch.id,0,1,-100.)
        self.assertEqual(graph.to_data(),prior)

    def test_disjoint_external_and_nested_apertures_are_not_mistaken_for_profile_holes(self):
        for centers in ({'h1':[-8.,0.], 'h2':[4.,-.3]},
                        {'h1':[3.,-.7], 'h2':[3.,-.7]}):
            with self.subTest(centers=centers):
                graph,sketch,_=aperture_fixture(edit_centers=centers,pad=False)
                with self.assertRaisesRegex(ValueError,'around each untouched aperture|touch, cross or nest'):
                    tangent_graph(graph,sketch.id,0,0,[2.7,3.])


def periodic_aperture_fixture(*, centers=None, pad=True):
    from test_sketch_periodic_tangent import periodic_fixture

    graph, sketch, _ = periodic_fixture(extrude=False)
    params = sketch.parameters
    params['points'].update(centers or {'h1':[0.,-.7], 'h2':[2.5,1.]})
    params['entities'] += [
        {'type':'circle','center':'h1','radius':.45},
        {'type':'ellipse','center':'h2','radius_x':.65,'radius_y':.42,'rotation':25.},
    ]
    graph.edit(sketch.id, parameters=params)
    if not pad:
        return graph, graph.feature_step(sketch.id), None
    result = graph.results[sketch.id]
    selected = next(i for i,face in enumerate(result.profiles) if len(face.inner_wires())==2)
    pad_step = Feature.create('Closed spline pad with apertures','extrude',
        {**ActionManager.profile_selection_parameters(result,selected), 'distance':3.25,'along_sketch_normal':True},sketch.id)
    return graph.inserting(len(graph.features),[pad_step]), graph.feature_step(sketch.id), pad_step


class PeriodicFitProfileAperturesTest(unittest.TestCase):
    def test_periodic_seam_tangent_and_curvature_rebuild_named_pad_with_two_unchanged_holes(self):
        from UI.model.sketch_fit_periodic_curvature import current_periodic_curvature,periodic_curvature_graph
        from UI.model.sketch_fit_periodic_tangent import periodic_tangent_graph

        graph, sketch, pad = periodic_aperture_fixture()
        before = graph.to_data()
        result = graph.results[sketch.id]
        entity = result.entities[0]
        base = fit_spline([result.constraint_status.points[k] for k in entity['points']],
                          entity['fit_parameters'],closed=True,period=entity['fit_period'])
        changed = periodic_tangent_graph(graph,sketch.id,0,0,base(0.,1)*1.1)
        target = current_periodic_curvature(changed,sketch.id,0,0)+.025
        curved = periodic_curvature_graph(changed,sketch.id,0,0,target)
        self.assertAlmostEqual(current_periodic_curvature(curved,sketch.id,0,0),target,places=8)
        self.assertEqual(curved.feature_step(pad.id),pad)
        self.assertEqual(curved.body_names,graph.body_names)
        after=curved.results[sketch.id]
        self.assertEqual(set(after.profile_keys),set(result.profile_keys))
        area=native_face_area(after.profiles[after.profile_keys.index(pad.parameters['profile_key'])])
        props=GProp_GProps()
        self.assertGreaterEqual(BRepGProp.VolumePropertiesGK_s(curved.latest_solid.wrapped,props,1.e-10,True,True),0.)
        self.assertAlmostEqual(props.Mass(),area*3.25,places=6)
        self.assertEqual(graph.to_data(),before)
        with TemporaryDirectory() as folder:
            case=Path(folder,'periodic-apertures.fcad')
            save_snapshot(case,curved.latest_solid,[],[],feature_graph=curved)
            loaded=load_snapshot(case,include_feature_graph=True)[-1]
        self.assertEqual(loaded.feature_step(pad.id),pad)
        self.assertEqual(set(loaded.results[sketch.id].profile_keys),set(result.profile_keys))
        self.assertAlmostEqual(loaded.latest_solid.volume,curved.latest_solid.volume,places=7)

    def test_preview_builds_exact_perforated_periodic_face_without_touching_live_graph(self):
        from UI.model.sketch_fit_periodic_basis import curve_with_periodic_derivatives
        from UI.model.sketch_fit_periodic_curvature import current_periodic_curvature,periodic_curvature_graph

        graph, sketch, pad = periodic_aperture_fixture()
        before = graph.to_data()
        result=graph.results[sketch.id]
        entity=result.entities[0]
        base=fit_spline([result.constraint_status.points[k] for k in entity['points']],
                        entity['fit_parameters'],closed=True,period=entity['fit_period'])
        target=current_periodic_curvature(graph,sketch.id,0,0)+.035
        previewer=FitHandleProfilePreview.prepare(result,0,base.x,periodic=True)
        face=previewer.check(curve_with_periodic_derivatives(base,curvatures=[(0,target)]))
        expected=periodic_curvature_graph(graph,sketch.id,0,0,target).results[sketch.id]
        self.assertEqual(len(face.inner_wires()),2)
        self.assertAlmostEqual(native_face_area(face),native_face_area(
            expected.profiles[expected.profile_keys.index(pad.parameters['profile_key'])]),places=7)
        self.assertEqual(before,graph.to_data())

    def test_periodic_profile_does_not_accept_external_curve_as_an_inner_aperture(self):
        from UI.model.sketch_fit_periodic_tangent import periodic_tangent_graph

        graph,sketch,_=periodic_aperture_fixture(centers={'h1':[-12.,-.7], 'h2':[2.5,1.]},pad=False)
        before=graph.to_data()
        with self.assertRaisesRegex(ValueError,'around each untouched aperture'):
            periodic_tangent_graph(graph,sketch.id,0,0,[.2,2.])
        self.assertEqual(graph.to_data(),before)
