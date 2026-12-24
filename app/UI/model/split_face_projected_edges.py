"""Finite exact projected curves used as native Split Face edges."""
import math

import build123d as cad
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps
from OCP.TopAbs import TopAbs_EDGE
from OCP.TopoDS import TopoDS

from UI.model.project_to_surface import (
    closest_projection_of_circle, closest_projection_on_cone, closest_projection_on_sphere,
)
from UI.model.sketch_cylinder_closest import closest_projection_of_oblique_segment
from UI.model.sketch_round_vector import (
    complete_sphere, project_line_along_vector_to_cylinder, project_line_along_vector_to_sphere,
)
from UI.model.sketch_surface_intersections import project_curve_to_plane
from UI.model.sketch_trimmed_round_closest import closest_on_torus, vector_on_sphere_patch
from UI.model.split_face_analytic_rays import AXIAL_SPLIT_TARGETS, axial_split_circle, axial_split_circle_parts
from UI.model.cone_line_projection import project_line_along_vector_to_cone
from UI.model.split_face_round_curves import ROUND_CURVE_TARGETS, central_conic_sphere_cutter, closest_round_split_curve
from UI.model.split_face_spherical_conic_trim import trimmed_spherical_conic_cutters
from UI.model.sketch_spline_meridian_closest import (
    PARALLEL_SPLINE_MODES_BY_KIND, closest_spline_on_round_meridian, closest_spline_on_round_parallel,
)


EXACT_SPLIT_PROJECTION = 'split_projected_edges'
EXTENDED_ROUND_SPLIT = 'split_round_projection_v2'
EXTENDED_ROUND_SPLIT_VERSION = 280
NATIVE_EDGE_SPLIT_VERSION = 281
NATIVE_SPLIT_EDGE = 'native_edge'
CLIP_PLANAR_SPLIT = 'split_clip_planar_projection'
CLIP_PLANAR_SPLIT_VERSION = 282
PLANAR_NATIVE_CONIC_SPLIT = 'split_planar_native_conics'
PLANAR_NATIVE_CONIC_SPLIT_VERSION = 598
CLIP_AXIAL_SPLIT = 'split_clip_axial_projection'
CLIP_AXIAL_SPLIT_VERSION = 285
MAX_PROJECTED_SPLIT_EDGES = 32


def uses_extended_round_projection(face, projection):
    return (projection == 'closest' and face.geom_type == cad.GeomType.TORUS
            or projection == 'vector' and face.geom_type in AXIAL_SPLIT_TARGETS)


def projected_split_cutters(face, geometry, projection, vector, *, extended=True, clip_planar=False, clip_axial=False,
                            native_ellipse=False, cone_lines=False, closest_round_curves=False,generated_vector=False,generated_closest=False,spline_iso_vector=False, meridian_splines=False, equatorial_splines=False, rational_spline_vector=False, weighted_spline_vector=False, conic_spline_chart=None, opened_spline_chart=None, central_conic_sphere=False, trimmed_conic_sphere=False, native_planar_conics=False):
    """Project the entire source, not a bidirectional curtain or a fitted mesh."""
    if projection not in ('closest', 'vector') or any(edges is None for _plane, edges in geometry):
        raise ValueError('Projected Edge Split Face needs only sketch tools in Closest Point or Along Vector mode.')
    count = sum(len(edges) for _, edges in geometry)
    if not 1 <= count <= MAX_PROJECTED_SPLIT_EDGES:
        raise ValueError(f'Use between one and {MAX_PROJECTED_SPLIT_EDGES} sketch edges for a projected split.')
    if native_planar_conics and (projection != 'vector' or face.geom_type != cad.GeomType.PLANE):
        raise ValueError('Exact planar conic cuts need Along Vector on a planar target face.')
    if clip_planar and face.geom_type != cad.GeomType.PLANE:
        raise ValueError('Clipping projected edges to face boundaries requires planar target faces.')
    if clip_axial and (projection != 'vector' or face.geom_type not in AXIAL_SPLIT_TARGETS):
        raise ValueError('Axial clipping requires Along Vector on cones, spheres or ring tori.')
    if meridian_splines and (projection != 'closest' or face.geom_type not in ROUND_CURVE_TARGETS):
        raise ValueError('Meridian split curves require Closest Point on an eligible round face.')
    if equatorial_splines and (projection != 'closest' or face.geom_type not in PARALLEL_SPLINE_MODES_BY_KIND):
        raise ValueError('Equatorial split curves require Closest Point on an eligible sphere or torus.')
    if (central_conic_sphere or trimmed_conic_sphere) and (projection != 'closest' or face.geom_type != cad.GeomType.SPHERE):
        raise ValueError('Central conic cuts require Closest Point on a spherical face.')
    if closest_round_curves and (projection!='closest' or face.geom_type not in ROUND_CURVE_TARGETS):
        raise ValueError('Extended closest curves require a supported round target face.')
    if generated_vector and (projection!='vector' or face.geom_type!=cad.GeomType.EXTRUSION):
        raise ValueError('Generated axial line projection requires Along Vector on a spline extrusion.')
    if generated_closest and (projection!='closest' or face.geom_type!=cad.GeomType.EXTRUSION):
        raise ValueError('Generated axial closest projection requires Closest Point on a spline extrusion.')
    native_spline = (spline_iso_vector or rational_spline_vector or weighted_spline_vector
                     or conic_spline_chart is not None or opened_spline_chart is not None)
    if native_spline and (
            projection != 'vector' or face.geom_type not in (cad.GeomType.BEZIER, cad.GeomType.BSPLINE)):
        raise ValueError('Spline iso projection requires Along Vector on a native spline face.')
    result = []
    for plane, edges in geometry:
        for edge in edges:
            if clip_axial:
                result.extend(axial_split_circle_parts(edge, face, vector, clip=True))
                if len(result) > MAX_PROJECTED_SPLIT_EDGES:
                    raise ValueError(f'Clipping produced more than {MAX_PROJECTED_SPLIT_EDGES} cut pieces.')
                continue
            if trimmed_conic_sphere:
                result.extend(trimmed_spherical_conic_cutters(edge, face))
                if len(result) > MAX_PROJECTED_SPLIT_EDGES:
                    raise ValueError(f'Clipping produced more than {MAX_PROJECTED_SPLIT_EDGES} cut pieces.')
                continue
            if face.geom_type == cad.GeomType.PLANE:
                direction = face.normal_at() if projection == 'closest' else vector
                if clip_planar:
                    result.extend(project_curve_to_plane(edge, tuple(plane.z_dir), face, direction,
                                                         forward=projection == 'vector', clip=True, all_pieces=True,
                                                         preserve_ellipse=native_ellipse, analytic_conic=native_planar_conics))
                    if len(result) > MAX_PROJECTED_SPLIT_EDGES:
                        raise ValueError(f'Clipping produced more than {MAX_PROJECTED_SPLIT_EDGES} cut pieces.')
                    continue
                projected = project_curve_to_plane(edge, tuple(plane.z_dir), face, direction,
                                                   forward=projection == 'vector', preserve_ellipse=native_ellipse,
                                                   analytic_conic=native_planar_conics)
            elif generated_closest:
                from UI.model.generated_split_projection import closest_axial_line_on_extrusion
                projected=closest_axial_line_on_extrusion(edge,face)
            elif central_conic_sphere:
                projected = central_conic_sphere_cutter(edge, face)
            elif equatorial_splines:
                projected = closest_spline_on_round_parallel(
                    edge, face, expected_mode=PARALLEL_SPLINE_MODES_BY_KIND[face.geom_type])
            elif meridian_splines:
                projected = closest_spline_on_round_meridian(edge, face)
            elif closest_round_curves:
                projected=closest_round_split_curve(edge,face)
            elif projection == 'vector':
                if native_spline:
                    from UI.model.spline_iso_vector import CONIC_OPENING_SPLIT_CHARTS, project_line_to_spline_iso

                    projected = project_line_to_spline_iso(
                        edge, face, vector, allow_rational=rational_spline_vector,
                        weighted_chart=(weighted_spline_vector or opened_spline_chart == 'weighted'
                                        or conic_spline_chart in ('weighted', 'weighted_openings')),
                        conic_source=conic_spline_chart is not None,
                        preserve_holes=opened_spline_chart is not None or conic_spline_chart in CONIC_OPENING_SPLIT_CHARTS)
                elif generated_vector:
                    from UI.model.generated_split_projection import project_axial_line_to_extrusion
                    projected=project_axial_line_to_extrusion(edge,face,vector)
                elif extended and edge.geom_type == cad.GeomType.CIRCLE and face.geom_type in AXIAL_SPLIT_TARGETS:
                    projected = axial_split_circle(edge, face, vector)
                elif cone_lines and edge.geom_type==cad.GeomType.LINE and face.geom_type==cad.GeomType.CONE:
                    projected = project_line_along_vector_to_cone(edge,face,vector)
                elif face.geom_type == cad.GeomType.CYLINDER:
                    projected, _ = project_line_along_vector_to_cylinder(edge, face, vector)
                elif face.geom_type == cad.GeomType.SPHERE:
                    if extended:
                        try:
                            complete_sphere(face)
                        except ValueError:
                            projected, _ = vector_on_sphere_patch(edge, face, vector)
                        else:
                            projected, _ = project_line_along_vector_to_sphere(edge, face, vector)
                    else:
                        projected, _ = project_line_along_vector_to_sphere(edge, face, vector)
                else:
                    raise ValueError('Choose a straight source for a cylinder or sphere, or an axial circular source for a cone, sphere or torus.')
            elif extended and face.geom_type == cad.GeomType.TORUS:
                projected = closest_on_torus(edge, face, circle=edge.geom_type == cad.GeomType.CIRCLE)
            elif edge.geom_type == cad.GeomType.CIRCLE:
                projected = closest_projection_of_circle(edge, face)
            elif face.geom_type == cad.GeomType.CYLINDER:
                projected = closest_projection_of_oblique_segment(edge, face)
            elif face.geom_type == cad.GeomType.CONE:
                projected = closest_projection_on_cone(edge, face)
            elif face.geom_type == cad.GeomType.SPHERE:
                projected = closest_projection_on_sphere(edge, face)
            else:
                raise ValueError('Projected splits support planar, cylindrical, conical, spherical and toroidal faces.')
            if not projected.is_valid or projected.length <= 1.e-6:
                raise ValueError('A projected splitting edge is invalid or collapsed.')
            result.append(projected)
    return tuple(result)


def verify_projected_split(original, patches, witnesses, internal, splitter):
    """Each authored cut must survive in kernel history, not just near a seam."""
    size = original.bounding_box().size.length
    tolerance = max(2.e-6, 1.e-9 * size)
    def area(face):
        props = GProp_GProps()
        error = BRepGProp.SurfaceProperties_s(face.wrapped, props, 1.e-10)
        if not math.isfinite(error) or not 0 <= error <= 1.e-8:
            raise ValueError('Could not verify the area of a split face.')
        return props.Mass()

    if any(face.geom_type != original.geom_type or not face.is_valid for face in patches):
        raise ValueError('The projected cuts did not preserve the original face exactly.')
    if not math.isclose(sum(face.area for face in patches), original.area, rel_tol=5.e-8, abs_tol=tolerance**2):
        # Default kernel quadrature can disagree across the two orientations
        # of a trimmed rational spline. Verify with a tighter adaptive pass
        # rather than loosening the area conservation threshold.
        if not math.isclose(sum(map(area, patches)), area(original), rel_tol=5.e-8, abs_tol=tolerance**2):
            raise ValueError('The projected cuts did not preserve the original face exactly.')
    claimed = set()
    for witness in witnesses:
        history = tuple(cad.Edge(TopoDS.Edge_s(item)) for item in splitter.Modified(witness.wrapped)
                        if item.ShapeType() == TopAbs_EDGE) or (witness,)
        kept = {i for i, edge in enumerate(internal) if any(edge.is_same(item) for item in history)}
        if not kept or kept.intersection(claimed):
            raise ValueError('A projected cut is duplicated, lies on the perimeter, or does not divide the face.')
        if not math.isclose(sum(internal[i].length for i in kept), witness.length,
                            rel_tol=5.e-8, abs_tol=tolerance):
            raise ValueError('The complete projected cut did not become an internal seam.')
        claimed.update(kept)
    # Periodic faces can contribute their original parameter seam to the
    # splitter's internal edges. Report only newly authored tool edges.
    return tuple(edge for i, edge in enumerate(internal) if i in claimed)

def verify_preserved_spline_openings(original, patches):
    """The cut may surround a hole but must keep every original inner wire."""
    old = tuple(original.inner_wires())
    if not old:
        raise ValueError('The reviewed spline face no longer has its original openings.')
    available = [tuple(wire.edges()) for patch in patches for wire in patch.inner_wires()]
    for opening in old:
        edges = tuple(opening.edges())
        matches = [i for i, current in enumerate(available) if len(edges) == len(current)
                   and all(sum(edge.is_same(candidate) for candidate in current) == 1 for edge in edges)]
        if len(matches) != 1:
            raise ValueError('A conic cut would change an original native spline opening.')
        available.pop(matches[0])
