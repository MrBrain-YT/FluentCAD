"""Reviewed native tangent guide chains for Loft rails."""
import math

import build123d as cad
from OCP.Geom import Geom_TrimmedCurve
from OCP.GeomConvert import GeomConvert_CompCurveToBSplineCurve

from UI.model.curve_spans import make_curve_edge, native_curve
from UI.model.plane_along_path import native_path_length
from UI.model.sketch_sweep import sweep_curves
from UI.model.thin_tangent_chain import resolve_tangent_plan

_TOL = 1.e-7


def loft_guide_chain_specs(groups):
    if not isinstance(groups, list) or len(groups) > 24:
        raise ValueError('Choose up to 24 Loft guide chains.')
    used = set()
    for chain in groups:
        if not isinstance(chain, list) or not 2 <= len(chain) <= 64:
            raise ValueError('Choose between two and 64 segments for a Loft guide chain.')
        for part in chain:
            if (not isinstance(part, list) or len(part) != 3 or type(part[2]) is not bool
                    or any(not isinstance(key, str) or not key for key in part[:2])):
                raise ValueError('A saved Loft guide segment has an invalid source or direction.')
            key = tuple(part[:2])
            if key in used:
                raise ValueError('The same segment cannot belong to two Loft guide chains.')
            used.add(key)
    return used


def reviewed_loft_guide_chain(seed, results):
    plan, _ = resolve_tangent_plan([list(seed)], seed[0], results)
    chain = [[plan.sketch_id, token, flip] for token, flip in plan.paths[0]]
    loft_guide_chain_specs([chain])
    return chain


def composite_guide_edge(edges):
    if len(edges) < 2:
        raise ValueError('Select a tangent guide chain of two or more segments.')
    if any(edge.is_closed for edge in edges):
        raise ValueError('A Loft guide chain must be open.')
    start, end = edges[0].position_at(0), edges[-1].position_at(1)
    if (start - end).length <= _TOL:
        raise ValueError('A Loft guide chain cannot return to its start.')
    for a, b in zip(edges, edges[1:]):
        if (a.position_at(1) - b.position_at(0)).length > _TOL:
            raise ValueError('Saved guide segments are no longer connected in order.')
        if a.tangent_at(1).normalized().dot(b.tangent_at(0).normalized()) < 1. - 1.e-8:
            raise ValueError('Guide segments must meet tangentially. Review the saved Loft chain.')

    def bounded(edge):
        curve, first, last = native_curve(edge)
        return Geom_TrimmedCurve(curve, first, last, edge.is_forward, False)

    builder = GeomConvert_CompCurveToBSplineCurve(bounded(edges[0]))
    for edge in edges[1:]:
        if not builder.Add(bounded(edge), _TOL, True, True, 0):
            raise ValueError('The tangent Loft guide could not be joined into one native curve.')
    result = make_curve_edge(builder.BSplineCurve())
    expected = math.fsum(native_path_length(edge) for edge in edges)
    if ((result.position_at(0) - start).length > _TOL or (result.position_at(1) - end).length > _TOL
            or not result.is_valid or abs(native_path_length(result) - expected) > _TOL * max(1., expected)):
        raise ValueError('The native guide does not preserve the reviewed extent and direction.')
    for edge in edges:
        if any(result.distance_to(cad.Vertex(*edge.position_at(t))) > 5 * _TOL for t in (0., .2, .5, .8, 1.)):
            raise ValueError('The merged Loft guide does not follow the reviewed segments.')
    return result


def build_loft_guide_chains(groups, results):
    refs = loft_guide_chain_specs(groups)
    sources = {identity: results[identity] for identity, _ in refs if identity in results}
    curves = dict(sweep_curves(sources))
    if refs - curves.keys():
        raise ValueError('A selected Loft guide segment is missing or ambiguous.')
    return [composite_guide_edge([curves[identity, name].reversed() if reverse else curves[identity, name]
                                  for identity, name, reverse in chain]) for chain in groups]
