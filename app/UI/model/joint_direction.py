"""Persist a signed straight B-rep direction in its owning solid's frame."""

import math

import build123d as cad
from OCP.gp import gp_Dir


def _edge_direction(edge):
    if not isinstance(edge, cad.Edge) or edge.geom_type != cad.GeomType.LINE or len(edge.vertices()) != 2:
        raise ValueError('Select one finite straight edge to set the Joint Origin X direction.')
    start, end = (vertex.center() for vertex in edge.vertices())
    delta = end - start
    if not math.isfinite(delta.length) or delta.length <= 1.e-7:
        raise ValueError('The selected straight edge is degenerate.')
    return gp_Dir(*tuple(delta))


def direction_seed(edge, body):
    direction = _edge_direction(edge).Transformed(body.location.inverse().wrapped.Transformation())
    vector = (direction.X(), direction.Y(), direction.Z())
    # Native edge traversal can change on rebuild; use a reproducible hemisphere.
    axis = max(range(3), key=lambda index: abs(vector[index]))
    sign = -1. if vector[axis] < 0 else 1.
    return [value * sign for value in vector]


def valid_direction_spec(spec, source=None):
    if (not isinstance(spec, dict) or set(spec) != {'reference', 'occurrence', 'local_direction'}
            or not isinstance(spec['reference'], dict)
            or (source is not None and spec['reference'].get('feature_id') != source)
            or (spec['reference'].get('kind'), spec['reference'].get('version'),
                spec['reference'].get('body_frame')) != ('edge', 3, True)
            or not isinstance(spec['reference'].get('body_id'), str)
            or spec['occurrence'] is not None and (not isinstance(spec['occurrence'], str)
                                                    or len(spec['occurrence']) != 32)):
        raise ValueError('Invalid Joint Origin direction reference.')
    vector = spec['local_direction']
    if (not isinstance(vector, list) or len(vector) != 3
            or any(type(value) not in (int, float) or not -1. <= value <= 1. for value in vector)
            or not math.isclose(sum(value * value for value in vector), 1., abs_tol=1.e-8, rel_tol=0.)):
        raise ValueError('Invalid signed local direction witness.')
    return spec


def projected_direction(edge, body, witness, anchor_normal):
    expected = gp_Dir(*witness).Transformed(body.location.wrapped.Transformation())
    actual = _edge_direction(edge)
    if not actual.IsParallel(expected, 1.e-7):
        raise ValueError('The reference edge no longer matches its original body-local direction.')
    direction = cad.Vector(actual) * (-1. if actual.Dot(expected) < 0. else 1.)
    x_dir = direction - anchor_normal * direction.dot(anchor_normal)
    if x_dir.length <= 1.e-7:
        raise ValueError('The edge is parallel to the anchor Z; it has no stable projection onto local XY.')
    return x_dir.normalized()
