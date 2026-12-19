"""One closed six-patch Form Box with immutable shared straight boundary curves.

The face interiors may bulge outward or dent inward; corners stay sharp.
No extraordinary vertices or stitched approximating triangle geometry.
"""

from dataclasses import dataclass
from math import isclose, isfinite, prod

import build123d as cad
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeSolid, BRepBuilderAPI_Sewing
from OCP.BRepGProp import BRepGProp
from OCP.BRepLib import BRepLib
from OCP.GProp import GProp_GProps
from OCP.Standard import Standard_Failure
from OCP.TopAbs import TopAbs_SHELL
from OCP.TopoDS import TopoDS

from UI.model.form_plane import (
    DEGREE, MAX_SPANS, _greville, _knots, _numbers, _offset_pairs, _transform_cage_poles,
    build_form_plane, cage_selection, form_chart, form_pick_sites,
)


FORM_BOX_KIND = 'form_box'
FACE_LABELS = ('-X', '+X', '-Y', '+Y', '-Z', '+Z')
FACE_AXES = ((2, 1), (2, 1), (0, 2), (0, 2), (0, 1), (0, 1))
_TOL = 1.e-7


def interior_count(spans, side):
    u, v = FACE_AXES[side]
    return (spans[u] + DEGREE - 2) * (spans[v] + DEGREE - 2)


class _PoleLimit(ValueError):
    def __init__(self, message, poles):
        super().__init__(message)
        self.poles = poles


class FormBoxPatchError(ValueError):
    """Part of the exact-build diagnostic; the failing draft is never published."""

    def __init__(self, side, cause, *, boundary=(), pole=None, markers=()):
        super().__init__(str(cause))
        self.side = side
        self.boundary = boundary
        self.pole = pole
        self.markers = markers


def _patch_boundary(frame, width, height):
    return tuple(tuple(frame.from_local_coords(point)) for point in
                 ((0., 0., 0.), (width, 0., 0.), (width, height, 0.), (0., height, 0.)))


def _certify_inward_heights(heights, nu, nv, ku, kv, width, height, depth):
    """Prove inward swept volumes cannot overlap across box faces.

    Each inward height is dominated by the spline of negative pole parts.
    Its derivative hull bounds height by 0.75 times the distance to either
    adjacent edge. Two adjacent dents cannot both penetrate each other;
    that would require x <= 0.75*y and y <= 0.75*x with positive x and y.
    """
    inward = [max(0., -value) for value in heights]
    if not any(inward):
        return
    deepest = max(range(len(inward)), key=inward.__getitem__)
    if inward[deepest] > depth * .25:
        raise _PoleLimit('The inward height cannot exceed one quarter of the box depth.',
                         (divmod(deepest, nu),))
    worst = max(
        ((abs(inward[(j + dj) * nu + i + di] - inward[j * nu + i]) * DEGREE
          / (span * (knots[station + DEGREE + 1] - knots[station + 1])),
          (j, i), (j + dj, i + di))
         for dj, di, span, knots in ((0, 1, width, ku), (1, 0, height, kv))
         for j in range(nv - dj) for i in range(nu - di)
         for station in (i if di else j,)),
        key=lambda edge: edge[0],
    )
    if worst[0] > .75:
        # Put the deeper editable pole first, so that Repair Body focuses it.
        order = sorted(worst[1:], key=lambda key: inward[key[0] * nu + key[1]], reverse=True)
        raise _PoleLimit('The inward height changes too sharply near the fixed edges.', tuple(order))


def _warped_face_volume(chart):
    """Integrate the height field against its injective XY projection."""
    import numpy as np
    from numpy.polynomial.legendre import leggauss
    from scipy.interpolate import BSpline

    def basis(knots):
        nodes, weights = leggauss(5)
        breaks = np.unique(knots)
        half = np.diff(breaks) / 2.
        center = (breaks[:-1] + breaks[1:]) / 2.
        stations = (center[:, None] + half[:, None] * nodes).ravel()
        exact_weights = (half[:, None] * weights).ravel()
        n = len(knots) - DEGREE - 1
        spline = BSpline(knots, np.eye(n), DEGREE, extrapolate=False)
        return spline(stations), spline(stations, nu=1), exact_weights

    u, du, wu = basis(chart.u_knots)
    v, dv, wv = basis(chart.v_knots)
    x, y, h = np.moveaxis(np.asarray(chart.native_rows), -1, 0)
    # On each knot rectangle h * det(J) has degree <= 8 in U and V,
    # so order-five tensor Gauss–Legendre quadrature is exact in polynomial arithmetic.
    determinant = (v @ x @ du.T) * (dv @ y @ u.T) - (dv @ x @ u.T) * (v @ y @ du.T)
    if np.any(determinant <= 0.) or not np.isfinite(determinant).all():
        raise ValueError('The deformed face no longer has a positive support projection.')
    return float(wv @ ((v @ h @ u.T) * determinant) @ wu)


@dataclass(frozen=True)
class BoxPatch:
    frame: cad.Plane
    arguments: dict


def box_patches(args):
    keys = {'origin', 'size', 'spans', 'faces'}
    if not isinstance(args, dict) or not keys <= set(args) <= keys | {'face_uv'}:
        raise ValueError('Enter an origin, three sizes, and the six Form Box control grids.')
    x, y, z = _numbers(args['origin'], 3, 100000., 'origin')
    dims = _numbers(args['size'], 3, 10000., 'size')
    dx, dy, dz = dims
    if min(dims) < .01:
        raise ValueError('All three Form Box sizes must be between 0.01 and 10000 mm.')
    spans = args['spans']
    if (not isinstance(spans, (tuple, list)) or len(spans) != 3 or
            any(type(n) is not int or not 1 <= n <= MAX_SPANS for n in spans)):
        raise ValueError('Enter 1 to 8 spans in each axis.')
    groups = args['faces']
    if not isinstance(groups, (tuple, list)) or len(groups) != 6:
        raise ValueError('A Form Box needs six control grids.')
    raw_uv = args.get('face_uv')
    if 'face_uv' in args and (not isinstance(raw_uv, (tuple, list)) or len(raw_uv) != 6):
        raise ValueError('A Form Box needs six interior U/V grids.')
    uv_grids = []
    for i in range(6):
        count = interior_count(spans, i)
        uv_grids.append(((0., 0.),) * count if raw_uv is None else _offset_pairs(raw_uv[i], count, 10_000.))
    if raw_uv is not None and not any(value for row in uv_grids for pair in row for value in pair):
        raise ValueError('Omit zero U/V offsets from the Form Box.')

    origin_offsets = ((0., 0., 0.), (dx, 0., dz), (0., 0., 0.), (dx, dy, 0.), (dx, 0., 0.), (0., 0., dz))
    directions = ((0., 0., 1.), (0., 0., -1.), (1., 0., 0.), (-1., 0., 0.), (-1., 0., 0.), (1., 0., 0.))
    normals = ((-1., 0., 0.), (1., 0., 0.), (0., -1., 0.), (0., 1., 0.), (0., 0., -1.), (0., 0., 1.))
    result = []
    volume = prod(dims)
    for i, (direction, offset, normal, axes, interior) in enumerate(
            zip(directions, origin_offsets, normals, FACE_AXES, groups, strict=True)):
        u, v = axes
        nu, nv = spans[u] + DEGREE, spans[v] + DEGREE
        width, height = dims[u], dims[v]
        base = tuple(a + b for a, b in zip((x, y, z), offset, strict=True))
        frame = cad.Plane(origin=base, x_dir=direction, z_dir=normal)
        try:
            values = _numbers(interior, interior_count(spans, i), min(width, height), 'interior signed heights')
            it = iter(values)
            heights = tuple(next(it) if 0 < col < nu - 1 and 0 < row < nv - 1 else 0.
                            for row in range(nv) for col in range(nu))
            ku, kv = _knots(spans[u]), _knots(spans[v])
            _certify_inward_heights(heights, nu, nv, ku, kv, width, height, dims[i // 2])
            settings = {'origin': [0., 0., 0.], 'span': [width, height],
                        'spans': [spans[u], spans[v]], 'heights': heights}
            if any(value for pair in uv_grids[i] for value in pair):
                if min(values) < 0.:
                    raise ValueError('Inward heights and in-plane control shifts cannot be combined on one Form Box face.')
                uv_iter = iter(uv_grids[i])
                settings['offsets_uv'] = tuple(next(uv_iter) if 0 < col < nu - 1 and 0 < row < nv - 1 else (0., 0.)
                                                for row in range(nv) for col in range(nu))
                # Fixed straight boundaries and the projection contraction proof
                # give exactly the original planar image, despite shifted poles.
                volume += _warped_face_volume(form_chart(settings))
            else:
                volume += width * height * sum(h * (ku[col + 4] - ku[col]) * (kv[row + 4] - kv[row]) / 16.
                                              for row in range(nv) for col in range(nu)
                                              for h in (heights[row * nu + col],))
            result.append(BoxPatch(frame, settings))
        except _PoleLimit as error:
            us, vs = _greville(ku), _greville(kv)
            markers = tuple(tuple(frame.from_local_coords((width * us[i], height * vs[j], heights[j * nu + i])))
                            for j, i in error.poles)
            raise FormBoxPatchError(i, error, boundary=_patch_boundary(frame, width, height),
                                    pole=error.poles[0], markers=markers) from error
        except ValueError as error:
            raise FormBoxPatchError(i, error, boundary=_patch_boundary(frame, width, height)) from error
    return tuple(result), volume


_BOX_STRIP_MODES = frozenset(('u_row', 'v_col', 'faces_u', 'faces_v'))


def box_cage_selection(chart, row, point, mode):
    """Like the regular cage selection, but a strip never moves a sewn rim."""
    nv, nu = len(chart.control_rows), len(chart.control_rows[0])
    selected = cage_selection(chart, row, point, mode)
    movable = tuple((j, i) for j, i in selected if 0 < j < nv - 1 and 0 < i < nu - 1)
    if ((row, point) not in movable or not movable
            or (mode not in _BOX_STRIP_MODES and movable != selected)
            or (mode == 'faces_u' and row + 1 == nv - 1)
            or (mode == 'faces_v' and point + 1 == nu - 1)):
        raise ValueError('Form Box boundary control points are fixed between faces.')
    return movable


def box_pick_sites(chart, mode):
    """Pick only movable segments/cells of the active patch, in patch coordinates."""
    anchor_mode = {'u_row': 'u_edge', 'v_col': 'v_edge',
                   'faces_u': 'face', 'faces_v': 'face'}.get(mode, mode)
    result = []
    for (row, point), position in form_pick_sites(chart, anchor_mode):
        try:
            box_cage_selection(chart, row, point, anchor_mode)
        except ValueError:
            continue
        result.append(((row, point), position))
    return tuple(result)


def transform_box_cage(args, side, row, point, mode, **options):
    """Transform only interiors: no cross-face seam can move under this edit."""
    from copy import deepcopy

    if type(side) is not int or not 0 <= side < len(FACE_AXES):
        raise ValueError('Choose an editable Form Box face.')
    patches, _ = box_patches(args)
    original = patches[side].arguments
    chart = form_chart(original)
    nv, nu = len(chart.control_rows), len(chart.control_rows[0])
    selected = box_cage_selection(chart, row, point, mode)
    amended = _transform_cage_poles(original, chart, selected, **options)
    ids = tuple(j * nu + i for j in range(1, nv - 1) for i in range(1, nu - 1))
    result = deepcopy(args)
    result['faces'] = [list(values) for values in result['faces']]
    result['faces'][side] = [amended['heights'][i] for i in ids]
    uv = amended.get('offsets_uv', ((0., 0.),) * (nu * nv))
    grids = [[list(pair) for pair in values] for values in result.get('face_uv', [
        [(0., 0.)] * interior_count(result['spans'], j) for j in range(len(FACE_AXES))
    ])]
    grids[side] = [list(uv[i]) for i in ids]
    if any(value for grid in grids for pair in grid for value in pair):
        result['face_uv'] = grids
    else:
        result.pop('face_uv', None)
    box_patches(result)
    return result


def build_form_box(args):
    patches, expected_volume = box_patches(args)
    return sew_box_patches(patches, expected_volume)


def sew_box_patches(patches, expected_volume):
    """Run the same native conversion for preview, diagnosis and final features."""
    faces = []
    for side, patch in enumerate(patches):
        try:
            faces.append(build_form_plane(patch.arguments, patch.frame).face)
        except (ValueError, RuntimeError) as error:
            raise FormBoxPatchError(side, error, boundary=_patch_boundary(
                patch.frame, *patch.arguments['span'])) from error

    # Every boundary pole stays on a straight original box edge. In every
    # patch XY is the original rectangular frame. Outward bulges and
    # certified inward dents can only meet along the fixed straight seams.
    try:
        sewing = BRepBuilderAPI_Sewing(_TOL, True, True, False, False)
        sewing.SetLocalTolerancesMode(False)
        for face in faces:
            sewing.Add(face.wrapped)
        sewing.Perform()
        output = sewing.SewedShape()
        if (output.IsNull() or output.ShapeType() != TopAbs_SHELL or not output.Closed()
                or sewing.NbFreeEdges() or sewing.NbMultipleEdges() or sewing.NbDeletedFaces()
                or sewing.NbContigousEdges() != 12):
            raise ValueError('The Form Box faces did not meet along all twelve closed seams.')
        shell = cad.Shell(TopoDS.Shell_s(output))
        if (not shell.is_valid or len(shell.faces()) != 6 or len(shell.edges()) != 12 or len(shell.vertices()) != 8):
            raise ValueError('The Form Box did not produce its expected closed shell.')
        edge_rows = tuple(tuple(face.edges()) for face in shell.faces())
        if any(sum(any(edge.is_same(item) for item in row) for row in edge_rows) != 2 for edge in shell.edges()):
            raise ValueError('The Form Box still has a free or multiply shared seam.')
        builder = BRepBuilderAPI_MakeSolid(shell.wrapped)
        if not builder.IsDone() or not BRepLib.OrientClosedSolid_s(native := builder.Solid()):
            raise ValueError('The closed Form Box could not be oriented as a solid.')
        result = cad.Solid(native)
        volume = native_form_box_volume(result)
        if (not result.is_valid or len(result.shells()) != 1 or len(result.solids()) != 1
                or not isfinite(volume) or volume <= 0.
                or not isclose(volume, expected_volume, rel_tol=1.e-6, abs_tol=1.e-10)):
            raise ValueError('The Form Box did not enclose the expected positive volume.')
    except Standard_Failure as error:
        raise ValueError('OpenCascade could not finish this Form Box.') from error
    return result


def native_form_box_volume(solid):
    """Integrate the curved OCC faces adaptively, without triangulating."""
    properties = GProp_GProps()
    estimated_error = BRepGProp.VolumeProperties_s(solid.wrapped, properties, 1.e-10, True, False)
    if not isfinite(estimated_error) or abs(estimated_error) > 1.e-6:
        raise ValueError('The curved Form Box volume could not be verified.')
    return properties.Mass()
