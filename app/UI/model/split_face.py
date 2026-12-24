"""Divide solid faces with faces, planes and projected planar sketches."""
from collections import Counter, defaultdict
import math

import build123d as cad
from OCP.BOPAlgo import BOPAlgo_Splitter
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeSolid
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps
from OCP.BRepLib import BRepLib
from OCP.Standard import Standard_Failure
from OCP.TopAbs import TopAbs_SHELL

from UI.model.operation_geometry import extrusion_target, resolve_operation_geometry
from UI.model.parametric_sketch import ParametricSketch
from UI.model.profiles import sketch_edges
from UI.model.split_face_native_edge import native_edge_tool
from UI.model.split_face_projected_edges import NATIVE_SPLIT_EDGE
from UI.model.transforms import body_index_for_face
from UI.model.boundary_fill_tool_options import BOUNDARY_TOOL_OPTIONS, tool_identity
from UI.model.split_face_tool_options import prepare_split_face_tool, prove_adjusted_seams, validate_split_face_tools


def split_face_selections(parameters):
    # Older projects stored one selection under 'face'.
    if 'faces' in parameters:
        return parameters['faces']
    return [parameters['face']] if 'face' in parameters else []


def split_face_tools(parameters):
    tools = parameters.get('tools', [parameters['tool']] if 'tool' in parameters else [])
    if (not isinstance(tools, list) or not tools
            or any(not isinstance(tool, dict)
                   or tool.get('kind') not in ('face', 'sketch', 'plane', 'surface', NATIVE_SPLIT_EDGE) for tool in tools)):
        raise ValueError('Select one or more splitting faces, sketches, planes, surfaces or solid edges.')
    return validate_split_face_tools(tools)


def splitting_sketch(sketch):
    if isinstance(sketch, cad.Face) and sketch.geom_type == cad.GeomType.PLANE:
        return cad.Plane(sketch), tuple(sketch.edges())
    if not isinstance(sketch, ParametricSketch):
        raise ValueError('Select a planar sketch as the splitting tool.')
    ignored = (sketch.off_plane_edge_names | sketch.mirror_construction_edges
               | sketch.pattern_construction_edges)
    derived = (*sketch.linked_edges, *sketch.detached_edges, *sketch.offset_edges,
               *sketch.corner_edges, *sketch.mirror_edges, *sketch.pattern_edges)
    native = sketch_edges([tool for tool in sketch.tools if not tool.is_construction],
                          tuple(sketch.plane.z_dir))
    return sketch.plane, (*native, *(edge for name, edge in derived if name not in ignored))


def _splitting_geometry(tool, source, source_id, names, results, target_bodies):
    if tool.get('kind') == NATIVE_SPLIT_EDGE:
        if set(tool) not in ({'kind', 'reference'}, {'kind', 'index'}):
            raise ValueError('Choose a reviewed solid edge as the splitting source.')
        _, edge = resolve_operation_geometry(dict(tool, kind='edge'), source, source_id, names)
        owners = {i for i, body in enumerate(source.solids()) if any(edge.is_same(item) for item in body.edges())}
        if len(owners) != 1 or owners & target_bodies:
            raise ValueError('Choose a splitting edge on a different body from the faces being split.')
        frame, curve = native_edge_tool(edge)
        return frame, (curve,)
    if tool.get('kind') == 'face':
        index, face = resolve_operation_geometry(tool, source, source_id, names)
        owner = body_index_for_face(source, index)
        if owner is None or owner in target_bodies:
            raise ValueError('Choose a splitting face on a different body from the faces being split.')
        return face, None
    if tool.get('kind') == 'plane':
        return extrusion_target(tool, source, source_id, names, results), None
    if tool.get('kind') == 'surface':
        from UI.model.split_body_surface import split_tool_geometry

        return split_tool_geometry(tool, source, source_id, names, results), None
    if tool.get('kind') == 'sketch':
        plane, edges = splitting_sketch(results.get(tool.get('feature_id')))
        if not edges:
            raise ValueError('A splitting sketch has no non-construction geometry.')
        return plane, edges
    raise ValueError('Select a face, sketch, plane or surface as the splitting tool.')


def _cutters(face, surface, edges, projection, vector):
    if isinstance(surface, (cad.Face, cad.Shell)):
        yield surface
    elif edges is None:
        plane = surface
        local = plane.to_local_coords(face.center())
        center = plane.from_local_coords((local.X, local.Y, 0.))
        plane = cad.Plane(center, x_dir=plane.x_dir, z_dir=plane.z_dir)
        size = 2 * face.bounding_box().size.length + 1e-5
        yield cad.Face.make_rect(size, size, plane)
    else:
        if projection == 'closest':
            if face.geom_type != cad.GeomType.PLANE:
                raise ValueError('Closest Point currently requires a planar target face.')
            axis = face.normal_at().normalized()
        elif projection == 'vector':
            axis = vector
        else:
            axis = surface.z_dir.normalized()
        frame = cad.Plane(origin=face.center(), z_dir=axis)
        bounds = frame.to_local_coords(face).bounding_box()
        margin = max(1e-5, .01 * bounds.size.length)
        for edge in edges:
            if edge.geom_type == cad.GeomType.LINE and edge.tangent_at(.5).cross(axis).length <= 1e-8:
                raise ValueError('A splitting sketch line is parallel to the projection vector.')
            source = frame.to_local_coords(edge).bounding_box()
            start = bounds.min.Z - source.max.Z - margin
            length = bounds.max.Z - source.min.Z + margin - start
            yield cad.Face.extrude(edge.moved(cad.Location(axis * start)), axis * length)


def split_face_direction(selection, source, source_id, names, results):
    if not isinstance(selection, dict):
        raise ValueError('Select a world axis, named axis or straight edge for Along Vector.')
    kind = selection.get('kind')
    if kind == 'world' and set(selection) == {'kind', 'axis'}:
        direction = {'X': (1, 0, 0), 'Y': (0, 1, 0), 'Z': (0, 0, 1)}.get(selection['axis'])
        if direction is not None:
            return cad.Vector(*direction)
    elif kind == 'datum' and set(selection) == {'kind', 'feature_id'}:
        datum = results.get(selection['feature_id'])
        if isinstance(datum, cad.Axis):
            return datum.direction.normalized()
    elif kind == 'edge':
        _, edge = resolve_operation_geometry(selection, source, source_id, names)
        if edge.geom_type == cad.GeomType.LINE:
            return edge.tangent_at(.5).normalized()
    raise ValueError('The selected Along Vector axis is unavailable or not straight.')


def preserves_split_volume(before, after, *, adaptive, rel_tol, abs_tol):
    if math.isclose(after.volume, before.volume, rel_tol=rel_tol, abs_tol=abs_tol):
        return True
    if not adaptive:
        return False

    def integrated(solid):
        properties = GProp_GProps()
        error = BRepGProp.VolumePropertiesGK_s(solid.wrapped, properties, 1.e-10, True, True)
        mass = properties.Mass()
        if not math.isfinite(error) or not 0. <= error <= 1.e-8 or not math.isfinite(mass) or mass <= 0.:
            raise ValueError('Could not verify the volume of a split spline solid.')
        return mass

    # Splitting a native rational face adds new integration boundaries.
    # Verify both solids with the same adaptive, knot-aware quadrature
    # rather than changing the volume threshold or trusting sampled area.
    return math.isclose(integrated(after), integrated(before), rel_tol=rel_tol, abs_tol=abs_tol)


def _replace_faces(body, replacements):
    shells = body.shells()
    builder = BRepBuilderAPI_MakeSolid()
    for shell in shells:
        faces = shell.faces()
        if any(face in replacements for face in faces):
            kept = [face for face in faces if face not in replacements]
            shell = cad.Shell([*kept, *(patch for face in faces for patch in replacements.get(face, ()))])
        if shell.wrapped.ShapeType() != TopAbs_SHELL:
            raise ValueError('The divided face could not be joined back into a closed solid.')
        builder.Add(shell.wrapped)
    result = builder.Solid()
    if not BRepLib.OrientClosedSolid_s(result):
        raise ValueError('The divided face could not be joined back into a closed solid.')
    solid = cad.Solid(result)
    extra_faces = sum(len(patches) - 1 for patches in replacements.values())
    if (not solid.is_valid or len(solid.shells()) != len(shells)
            or len(solid.faces()) != len(body.faces()) + extra_faces
            or not preserves_split_volume(body, solid,
                adaptive=any(face.geom_type in (cad.GeomType.BEZIER, cad.GeomType.BSPLINE) for face in replacements),
                rel_tol=1.e-6, abs_tol=1.e-8)):
        raise ValueError('The split did not preserve the solid.')
    return solid


def split_face(source, face_selections, tools, *, source_id=None, names=None, results=None,
               projection='sketch_normal', axis_selection=None, analytic_closest=False,
               exact_projected=False, reverse_vector=False, extended_projected=True, clip_planar=False,
               clip_axial=False, number=None, cone_lines=False, closest_round_curves=False,generated_vector=False,generated_closest=False,spline_iso_vector=False, meridian_splines=False, equatorial_splines=False, rational_spline_vector=False, weighted_spline_vector=False, conic_spline_chart=None, opened_spline_chart=None, central_conic_sphere=False, trimmed_conic_sphere=False, native_planar_conics=False, complete_surface_sections=False):
    replacements, seams = prepare_face_patches(source, face_selections, tools, source_id=source_id,
        names=names, results=results, projection=projection, axis_selection=axis_selection,
        analytic_closest=analytic_closest, exact_projected=exact_projected, reverse_vector=reverse_vector,
        extended_projected=extended_projected, clip_planar=clip_planar, clip_axial=clip_axial, number=number, cone_lines=cone_lines, closest_round_curves=closest_round_curves,generated_vector=generated_vector,generated_closest=generated_closest,spline_iso_vector=spline_iso_vector, meridian_splines=meridian_splines, equatorial_splines=equatorial_splines,
        rational_spline_vector=rational_spline_vector, weighted_spline_vector=weighted_spline_vector,
        conic_spline_chart=conic_spline_chart, opened_spline_chart=opened_spline_chart,
        central_conic_sphere=central_conic_sphere, trimmed_conic_sphere=trimmed_conic_sphere,
        native_planar_conics=native_planar_conics, complete_surface_sections=complete_surface_sections)
    return apply_face_patches(source, replacements), seams


def prepare_face_patches(source, face_selections, tools, *, source_id=None, names=None, results=None,
                         projection='sketch_normal', axis_selection=None, analytic_closest=False,
                         exact_projected=False, reverse_vector=False, extended_projected=True, clip_planar=False,
                         clip_axial=False, number=None, cone_lines=False, closest_round_curves=False,generated_vector=False,generated_closest=False,spline_iso_vector=False, meridian_splines=False, equatorial_splines=False, rational_spline_vector=False, weighted_spline_vector=False, conic_spline_chart=None, opened_spline_chart=None, central_conic_sphere=False, trimmed_conic_sphere=False, native_planar_conics=False, complete_surface_sections=False, section_reviews=None):
    if source is None or not hasattr(source, 'solids') or not source.solids():
        raise ValueError('Split Face requires a solid.')
    if isinstance(face_selections, dict):
        face_selections = (face_selections,)
    if not face_selections:
        raise ValueError('Select one or more faces to split.')
    if isinstance(tools, dict):
        tools = [tools]
    if not tools:
        raise ValueError('Select one or more splitting faces, sketches, planes or surfaces.')
    validate_split_face_tools(tools)
    if projection not in ('sketch_normal', 'closest', 'vector') or (axis_selection is not None) != (projection == 'vector'):
        raise ValueError('Choose a supported Split Face projection.')
    if (type(exact_projected) is not bool or type(reverse_vector) is not bool
            or exact_projected and (analytic_closest or projection not in ('closest', 'vector'))
            or reverse_vector and (not exact_projected or projection != 'vector')):
        raise ValueError('Choose a supported projected-edge split and vector direction.')
    if type(analytic_closest) is not bool or analytic_closest and projection != 'closest':
        raise ValueError('Analytic closest-point rings require the Closest Point projection mode.')
    if type(clip_planar) is not bool or clip_planar and not exact_projected:
        raise ValueError('Planar clipping requires exact projected edges.')
    if type(clip_axial) is not bool or clip_axial and (clip_planar or not exact_projected or not extended_projected):
        raise ValueError('Axial clipping requires exact round projection without planar clipping.')
    if type(cone_lines) is not bool or cone_lines and (projection!='vector' or not exact_projected or clip_axial or clip_planar):
        raise ValueError('Exact cone line projection needs Along Vector without axial-circle or planar clipping.')
    if type(spline_iso_vector) is not bool or spline_iso_vector and (projection!='vector' or not exact_projected or clip_axial or clip_planar or cone_lines or closest_round_curves or generated_vector or generated_closest):
        raise ValueError('Spline iso projection needs Along Vector without incompatible split modes.')
    if (any(type(flag) is not bool for flag in (rational_spline_vector, weighted_spline_vector))
            or rational_spline_vector and weighted_spline_vector
            or (rational_spline_vector or weighted_spline_vector) and
            (projection != 'vector' or not exact_projected or any((clip_planar, clip_axial, cone_lines,
               closest_round_curves, generated_vector, generated_closest, spline_iso_vector,
               meridian_splines, equatorial_splines)))):
        raise ValueError('Rational spline cuts need exact Along Vector without other projection options.')
    if conic_spline_chart is not None:
        from UI.model.spline_iso_vector import CONIC_SPLINE_CHARTS

        if (conic_spline_chart not in CONIC_SPLINE_CHARTS or projection != 'vector' or not exact_projected
                or any((clip_planar, clip_axial, cone_lines, closest_round_curves, generated_vector,
                        generated_closest, spline_iso_vector, rational_spline_vector, weighted_spline_vector,
                        meridian_splines, equatorial_splines))):
            raise ValueError('Conic spline cuts need exact Along Vector without other projection options.')
    if opened_spline_chart is not None:
        from UI.model.spline_iso_vector import CURVES_SPLINE_OPENINGS_CHARTS

        if (opened_spline_chart not in CURVES_SPLINE_OPENINGS_CHARTS or projection != 'vector' or not exact_projected
                or conic_spline_chart is not None
                or any((clip_planar, clip_axial, cone_lines, closest_round_curves, generated_vector,
                        generated_closest, spline_iso_vector, rational_spline_vector, weighted_spline_vector,
                        meridian_splines, equatorial_splines))):
            raise ValueError('Cuts around existing spline openings need exact Along Vector without other projection options.')
    if type(generated_closest) is not bool or generated_closest and (projection!='closest' or not exact_projected or clip_axial or clip_planar or cone_lines or closest_round_curves or generated_vector):
        raise ValueError('Generated axial closest projection needs Closest Point without incompatible split modes.')
    if type(generated_vector) is not bool or generated_vector and (projection!='vector' or not exact_projected or clip_axial or clip_planar or cone_lines or closest_round_curves):
        raise ValueError('Generated axial projection needs Along Vector without incompatible split modes.')
    if type(closest_round_curves) is not bool or closest_round_curves and (projection!='closest' or not exact_projected or clip_planar or clip_axial):
        raise ValueError('Extended closest curves need exact Closest Point on round target faces.')
    if (type(meridian_splines) is not bool or meridian_splines and
            (projection != 'closest' or not exact_projected or any((clip_planar, clip_axial, cone_lines,
               closest_round_curves, generated_vector, generated_closest, spline_iso_vector)))):
        raise ValueError('Meridian split curves need exact Closest Point without other projection options.')
    if (type(equatorial_splines) is not bool or equatorial_splines and
            (projection != 'closest' or not exact_projected or any((clip_planar, clip_axial, cone_lines,
               closest_round_curves, generated_vector, generated_closest, spline_iso_vector, meridian_splines)))):
        raise ValueError('Equatorial split curves need exact Closest Point without other projection options.')
    if (type(central_conic_sphere) is not bool or type(trimmed_conic_sphere) is not bool
            or central_conic_sphere and trimmed_conic_sphere or (central_conic_sphere or trimmed_conic_sphere)
            and (projection != 'closest' or not exact_projected or any((clip_planar, clip_axial, cone_lines,
                closest_round_curves, generated_vector, generated_closest, spline_iso_vector, meridian_splines,
                equatorial_splines, rational_spline_vector, weighted_spline_vector, conic_spline_chart,
                opened_spline_chart)))):
        raise ValueError('Central conic cuts need exact Closest Point without other projection options.')
    if type(native_planar_conics) is not bool or native_planar_conics and (
            projection != 'vector' or not exact_projected or any((clip_axial, cone_lines, closest_round_curves,
                generated_vector, generated_closest, spline_iso_vector, meridian_splines, equatorial_splines,
                rational_spline_vector, weighted_spline_vector, conic_spline_chart, opened_spline_chart,
                central_conic_sphere, trimmed_conic_sphere))):
        raise ValueError('Exact planar conic cuts need Along Vector without incompatible split modes.')
    from UI.model.split_face_complete_surface import (
        COMPLETE_SURFACE_TOOLS, SurfaceToolReview, verify_complete_surface_sections,
    )

    if type(complete_surface_sections) is not bool or complete_surface_sections and (
            projection != 'sketch_normal' or exact_projected or analytic_closest
            or any(tool['kind'] not in COMPLETE_SURFACE_TOOLS for tool in tools)):
        raise ValueError('Complete section review requires only native surface, face or plane tools.')
    if any(tool.get('kind') == NATIVE_SPLIT_EDGE for tool in tools) and not exact_projected:
        raise ValueError('Solid edge tools need exact Closest Point or Along Vector projection.')
    if projection != 'sketch_normal' and not any(tool.get('kind') in ('sketch', NATIVE_SPLIT_EDGE) for tool in tools):
        raise ValueError('Projection modes require a splitting sketch or solid edge.')

    targets = {}
    for selection in face_selections:
        if not isinstance(selection, dict) or selection.get('kind') != 'face':
            raise ValueError('Select the faces to split.')
        index, face = resolve_operation_geometry(selection, source, source_id, names)
        owner = body_index_for_face(source, index)
        if owner is None:
            raise ValueError(f'Could not identify the solid that owns face {index + 1}.')
        targets[index] = (face, owner)

    seams = []
    replacements = defaultdict(dict)
    target_bodies = {owner for _, owner in targets.values()}
    results = results or {}
    vector = split_face_direction(axis_selection, source, source_id, names, results) if projection == 'vector' else None
    if reverse_vector:
        vector = -vector
    from UI.model.round_surface_support import ROUND_SUPPORT_TYPES
    from UI.model.split_face_projected_edges import (
        projected_split_cutters, verify_preserved_spline_openings, verify_projected_split,
    )
    from UI.model.spline_iso_vector import CONIC_OPENING_SPLIT_CHARTS
    from UI.model.split_face_round import closest_round_cutters, verify_round_split
    from UI.model.split_face_planar_boundary import verify_native_planar_split_boundary

    pending_reviews = []
    if analytic_closest and not any(face.geom_type in ROUND_SUPPORT_TYPES for face, _ in targets.values()):
        raise ValueError('Analytic closest-point rings require a supported round target face.')
    try:
        bodies = tuple(source.solids()[i] for i in sorted(target_bodies))
        if any(BOUNDARY_TOOL_OPTIONS in tool for tool in tools) and (exact_projected or analytic_closest):
            raise ValueError('Use native sheet adjustment in a separate split group from exact edge projections.')
        geometry = [prepare_split_face_tool(tool,
                    _splitting_geometry(tool_identity(tool),source,source_id,names,results,target_bodies),bodies,number)
                    for tool in tools]
        for index, (face, owner) in targets.items():
            splitter = BOPAlgo_Splitter()
            splitter.SetNonDestructive(True)
            splitter.AddArgument(face.wrapped)
            # Intersect all tools with the original face in one pass so crossing
            # cuts share the same vertices and are preserved in the resulting patches.
            witnesses = projected = ()
            adjusted, native_surface_tools = [], []
            if exact_projected:
                projected = projected_split_cutters(face, geometry, projection, vector, extended=extended_projected,
                    clip_planar=clip_planar, clip_axial=clip_axial,
                    native_ellipse=any(tool['kind'] == NATIVE_SPLIT_EDGE for tool in tools), cone_lines=cone_lines,
                    closest_round_curves=closest_round_curves,generated_vector=generated_vector,generated_closest=generated_closest,spline_iso_vector=spline_iso_vector, meridian_splines=meridian_splines, equatorial_splines=equatorial_splines,
                    rational_spline_vector=rational_spline_vector, weighted_spline_vector=weighted_spline_vector,
                    conic_spline_chart=conic_spline_chart, opened_spline_chart=opened_spline_chart,
                    central_conic_sphere=central_conic_sphere, trimmed_conic_sphere=trimmed_conic_sphere,
                    native_planar_conics=native_planar_conics)
                for edge in projected:
                    splitter.AddTool(edge.wrapped)
            elif analytic_closest and face.geom_type in ROUND_SUPPORT_TYPES:
                if any(edges is None for _surface, edges in geometry):
                    raise ValueError('Use only sketch circles or generators for a round Closest Point split.')
                cutters, witnesses = closest_round_cutters(face, tuple(edge for _, edges in geometry for edge in edges))
                for cutter in cutters:
                    splitter.AddTool(cutter.wrapped)
            else:
                for tool,(surface,edges) in zip(tools,geometry,strict=True):
                    cutters = tuple(_cutters(face, surface, edges, projection, vector))
                    if complete_surface_sections:
                        native_surface_tools.append(cutters)
                    for cutter in cutters:
                        splitter.AddTool(cutter.wrapped)
                        if BOUNDARY_TOOL_OPTIONS in tool:
                            adjusted.append(cutter)
            splitter.Perform()
            if splitter.HasErrors():
                raise ValueError(f'Could not divide face {index + 1} with the selected tools.')
            patches = cad.Compound(splitter.Shape()).faces()
            if len(patches) < 2:
                raise ValueError(f'The selected tools must divide face {index + 1} into separate regions.')
            if opened_spline_chart is not None or conic_spline_chart in CONIC_OPENING_SPLIT_CHARTS:
                verify_preserved_spline_openings(face, patches)
            # Internal edges belong to two patches. Free edges are part of the old perimeter.
            counts = Counter(edge for patch in patches for edge in patch.edges())
            internals = tuple(edge for edge, count in counts.items() if count > 1)
            if witnesses:
                verify_round_split(face, patches, witnesses, internals)
            if projected:
                internals = verify_projected_split(face, patches, projected, internals, splitter)
            if native_planar_conics and face.inner_wires():
                verify_native_planar_split_boundary(face, counts)
            if complete_surface_sections:
                verify_projected_split(face, patches, (), internals, splitter)
                internals, per_tool = verify_complete_surface_sections(face, native_surface_tools, internals)
                if section_reviews is not None:
                    pending_reviews.extend(SurfaceToolReview(index, j, edges) for j, edges in enumerate(per_tool))
            else:
                prove_adjusted_seams(face, adjusted, internals)
            seams.extend(internals)
            replacements[owner][face] = patches
    except Standard_Failure as exc:
        raise ValueError('Could not rebuild a closed solid from the divided faces.') from exc
    if section_reviews is not None:
        section_reviews.extend(pending_reviews)
    return replacements, tuple(seams)


def apply_face_patches(source, replacements):
    bodies = list(source.solids())
    try:
        for owner, patches in replacements.items():
            bodies[owner] = _replace_faces(bodies[owner], patches)
    except Standard_Failure as exc:
        raise ValueError('Could not rebuild a closed solid from the divided faces.') from exc
    result = cad.Part(bodies)
    if not result.is_valid or len(result.solids()) != len(bodies):
        raise ValueError('The split did not preserve the separate solids.')
    return result
