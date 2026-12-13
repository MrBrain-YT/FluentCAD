"""Exact OCCT parallel curve of one regular planar elliptical segment."""
import math

import build123d as cad
from OCP.Geom import Geom_Ellipse, Geom_OffsetCurve
from OCP.gp import gp_Dir

from UI.model.curve_spans import make_curve_edge, native_curve


def exact_ellipse_candidate(edges, references, match_topology):
    return (match_topology is True and len(references) == 1 and references[0][0] in edges
            and edges[references[0][0]].geom_type == cad.GeomType.ELLIPSE)


def offset_ellipse(edge, distance, closed, tolerance):
    if edge.geom_type != cad.GeomType.ELLIPSE or edge.is_closed != closed:
        raise ValueError('Match topology needs one unchanged elliptical curve.')
    ellipse = edge.geom_adaptor().Ellipse()
    major, minor = ellipse.MajorRadius(), ellipse.MinorRadius()
    normal_z = ellipse.Axis().Direction().Z()
    if not (math.isfinite(major) and minor > tolerance and abs(abs(normal_z) - 1.) <= 1e-8):
        raise ValueError('Exact elliptical offset needs a regular planar ellipse.')
    orientation = 1. if normal_z > 0 else -1.
    # OCCT's native positive convention is dT cross +Z. FluentCAD instead
    # uses left-of-traversal on open curves and geometric outward on loops.
    kernel_distance = orientation * distance if closed else (-distance if edge.is_forward else distance)
    # A full ellipse is strictly convex, with minimum local radius b²/a.
    # Bounding the inward offset by this value keeps the complete parallel
    # regular and simple. The same conservative guarantee holds for any arc.
    minimum_radius = minor * (minor / major)
    if -orientation * kernel_distance >= minimum_radius - tolerance:
        raise ValueError(f'The inward elliptical offset must be below {minimum_radius:.8g} mm to avoid a cusp.')
    source, first, last = native_curve(edge)
    curve = Geom_OffsetCurve(source, kernel_distance, gp_Dir(0., 0., 1.))
    result = make_curve_edge(curve, first, last)
    if result.geom_type != cad.GeomType.OFFSET or result.is_closed != closed or not result.is_valid:
        raise ValueError('Could not retain one exact elliptical parallel curve.')
    return result if edge.is_forward else result.reversed()


def is_exact_ellipse_offset(edge):
    if edge.geom_type != cad.GeomType.OFFSET:
        return False
    curve, _, _ = native_curve(edge)
    return isinstance(curve, Geom_OffsetCurve) and isinstance(curve.BasisCurve(), Geom_Ellipse)


def has_v40_sketch_offset_manifest(manifest):
    from UI.model.snapshot import _snapshot_graph_records
    from UI.model.sketch_offset import offset_reference_is_blend

    for graph in _snapshot_graph_records(manifest):
        if not isinstance(graph, dict) or not isinstance(graph.get('features'), list):
            continue
        for feature in graph['features']:
            if not isinstance(feature, dict) or feature.get('kind') != 'planar_sketch':
                continue
            params = feature.get('parameters')
            if not isinstance(params, dict):
                continue
            offsets = params.get('offsets')
            if isinstance(offsets, list):
                for entry in offsets:
                    if not isinstance(entry, dict):
                        continue
                    if any(field in entry for field in ('exact_ellipse', 'holes', 'spans', 'regular_spline_pair')):
                        return True
                    sources = entry.get('sources')
                    if isinstance(sources, list) and any(isinstance(ref, list) and ref
                            and offset_reference_is_blend(ref[0]) for ref in sources):
                        return True
            for key, field in (('detached_links', 'geometry'), ('links', 'fallback')):
                entries = params.get(key)
                if isinstance(entries, list) and any(isinstance(entry, dict)
                        and isinstance(entry.get(field), dict) and 'exact_ellipse' in entry[field] for entry in entries):
                    return True
    return False
