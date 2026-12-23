"""One reviewed solid partition from several planar and analytic round tools."""
from dataclasses import dataclass
import math

import build123d as cad
from OCP.BOPAlgo import BOPAlgo_Splitter
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
from OCP.Standard import Standard_Failure

from UI.model.body_visibility import resolve_solid_body_reference, solid_body_reference
from UI.model.boundary_fill import _corners, _plane_tool, _signed_side
from UI.model.geometry_references import make_reference
from UI.model.hinged_split_tool import HINGED_SHEET_ROW
from UI.model.operation_geometry import resolve_operation_geometry
from UI.model.round_surface_support import ROUND_SUPPORT_TYPES, axial_bounds, band_face, round_band, support_of
from UI.model.split_body import splitting_plane
from UI.model.split_body_surface import split_tool_geometry
from UI.model.transforms import body_index_for_face
from UI.model.toroidal_surface_tools import extend_toroidal_split_tool, toroidal_trim


MIXED_BODY_SPLIT = 'split_supports'
NATIVE_SPLINE_RANGE_ROW = 'native_spline_range_openings'
NATIVE_GENERATED_EXTENT_ROW = 'native_generated_extent'
NATIVE_EXTENSION_ROWS = (NATIVE_SPLINE_RANGE_ROW, NATIVE_GENERATED_EXTENT_ROW, HINGED_SHEET_ROW)
MAX_MIXED_TOOLS = 6
MAX_MIXED_CELLS = 24
MIN_CELL_VOLUME = 1.e-8
_MAX_SCALE = 1.e6
_PARALLEL = 1.e-8


@dataclass(frozen=True)
class _TorusSupport:
    center: cad.Vector
    axis: cad.Vector
    major: float
    minor: float
    kind = cad.GeomType.TORUS


def _toroidal_support(face):
    if face.geom_type != cad.GeomType.TORUS or not face.is_valid:
        raise ValueError('Choose one valid toroidal splitting face.')
    torus = BRepAdaptor_Surface(face.wrapped, True).Torus()
    major, minor = torus.MajorRadius(), torus.MinorRadius()
    if not 1.e-7 < minor < major - 1.e-7:
        raise ValueError('Choose a regular ring torus for the splitting tool.')
    return _TorusSupport(cad.Vector(torus.Location().Coord()),
                         cad.Vector(torus.Axis().Direction().Coord()), major, minor)


def _toroidal_classifier(face, extend):
    trim = toroidal_trim(face)
    support = _toroidal_support(face)
    x = cad.Vector(trim.model.Position().XDirection().Coord())
    volume = cad.Solid.make_torus(support.major, support.minor,
                                  cad.Plane(support.center, x_dir=x, z_dir=support.axis))
    expected = 2. * (math.pi * support.minor) ** 2 * support.major
    if (not volume.is_valid or not math.isclose(volume.volume, expected, rel_tol=1.e-8, abs_tol=1.e-8)
            or len(volume.solids()) != 1):
        raise ValueError('Could not build a closed toroidal side classifier for the tool.')
    return SplitTool(extend_toroidal_split_tool(face) if extend else face, support, volume)


@dataclass(frozen=True)
class SplitTool:
    cutter: cad.Face
    support: object
    interior: cad.Solid | None = None

    @property
    def kind(self):
        return 'plane' if isinstance(self.support, cad.Plane) else self.support.kind.name.lower()

    def mark(self):
        if self.kind == 'plane':
            direction = self.support.z_dir
        elif self.kind == 'cone':
            direction = self.support.axis * (1 if self.support.slope > 0. else -1)
        else:
            direction = None
        return {'kind': self.kind, 'direction': list(direction) if direction is not None else None}


@dataclass(frozen=True)
class MixedPartition:
    source: cad.Part
    target: int
    tools: tuple[SplitTool, ...]
    cells: tuple[tuple[str, cad.Solid], ...]

    @property
    def signatures(self):
        return tuple(key for key, _ in self.cells)

    def commit(self, selected):
        selected = tuple(selected)
        if (not selected or len(set(selected)) != len(selected)
                or set(selected) - set(self.signatures)):
            raise ValueError('Select one or more distinct reviewed split pieces to keep.')
        result = tuple((key, body) for key, body in self.cells if key in selected)
        stock = list(self.source.solids())
        i = self.target
        final = cad.Part([*stock[:i], *(body for _, body in result), *stock[i+1:]])
        if not final.is_valid or len(final.solids()) != len(stock) - 1 + len(result):
            raise ValueError('The selected split pieces did not preserve the original solid list.')
        return final, tuple(key for key, _ in result)

    def body_names(self, original, feature_id, selected):
        i = self.target
        keep = set(selected)
        return (*original[:i], *(f'body:{feature_id}:cell:{key}' for key in self.signatures if key in keep),
                *original[i+1:])


def mixed_split_dependencies(args):
    record = args.get(MIXED_BODY_SPLIT)
    tools = record.get('tools') if isinstance(record, dict) else None
    if not isinstance(tools, list):
        return ()
    return tuple(dict.fromkeys(source for row in tools if isinstance(row, dict)
                              and isinstance(ref := row.get('tool'), dict)
                              and ref.get('kind') in ('plane', 'surface')
                              and isinstance(source := ref.get('feature_id'), str)))


def pinned_split_face(source, source_id, names, index):
    reference = make_reference(source_id, source, 'face', index, names, body_frame=True)
    reference['track_survivors'] = False
    return {'kind': 'face', 'reference': reference}


def _review_rows(rows, *, allow_single=False, allow_native_extensions=False):
    minimum = 1 if allow_single else 2
    if not isinstance(rows, (tuple, list)) or not minimum <= len(rows) <= MAX_MIXED_TOOLS:
        raise ValueError(f'Use {minimum}–{MAX_MIXED_TOOLS} plane or surface tools for one mixed split.')
    for row in rows:
        required = {'tool', 'extend', 'offset'}
        flags = set()
        if allow_native_extensions and isinstance(row, dict):
            flags = set(NATIVE_EXTENSION_ROWS).intersection(row)
            required.update(flags)
        if (not isinstance(row, dict) or set(row) != required
                or type(row['extend']) is not bool or type(row['offset']) not in (int, float, str)
                or not isinstance(selection := row['tool'], dict)):
            raise ValueError('Each splitting tool needs its own extension and offset settings.')
        kind = selection.get('kind')
        if flags and (len(flags) != 1 or not row['extend'] or type(row['offset']) not in (int, float)
                      or row['offset'] != 0. or kind not in ('face', 'surface')):
            raise ValueError('A reviewed native extension requires one zero-offset face and one extension mode.')
        if NATIVE_SPLINE_RANGE_ROW in flags and (type(row[NATIVE_SPLINE_RANGE_ROW]) is not int
                                                  or not 0 <= row[NATIVE_SPLINE_RANGE_ROW] <= 32):
            raise ValueError('A reviewed spline extension requires its saved opening count.')
        if NATIVE_GENERATED_EXTENT_ROW in flags and row[NATIVE_GENERATED_EXTENT_ROW] not in ('extrusion', 'revolution'):
            raise ValueError('Select the reviewed native spline extrusion or spline revolution.')
        if HINGED_SHEET_ROW in flags and (kind != 'surface' or row[HINGED_SHEET_ROW] is not True):
            raise ValueError('Select the reviewed sewn planar sheet for hinge extension.')
        if kind == 'face':
            ref = selection.get('reference')
            if (set(selection) != {'kind', 'reference'} or not isinstance(ref, dict) or ref.get('kind') != 'face'
                    or ref.get('version') != 3 or ref.get('body_frame') is not True
                    or ref.get('track_survivors') is not False):
                raise ValueError('A solid-face tool needs a pinned body-local reference.')
        elif kind == 'surface' or kind == 'plane' and 'feature_id' in selection:
            if (set(selection) != {'kind', 'feature_id'} or not isinstance(identity := selection.get('feature_id'), str)
                    or not 1 <= len(identity) <= 128):
                raise ValueError('Choose an earlier datum or analytic surface tool.')
        elif kind != 'plane' or set(selection) != {'kind', 'origin', 'normal'}:
            raise ValueError('Choose a datum plane, planar face, or analytic round surface.')
    return rows


def _cone_apex(support):
    return support.point(-support.base_radius / support.slope)


def _same_support(first, second, tol):
    a, b = first.support, second.support
    if first.kind != second.kind:
        return False
    if first.kind == 'plane':
        return a.z_dir.cross(b.z_dir).length <= _PARALLEL and abs((a.origin - b.origin).dot(a.z_dir)) <= tol
    if first.kind == 'sphere':
        return (a.center - b.center).length <= tol and abs(a.base_radius - b.base_radius) <= tol
    if first.kind == 'torus':
        return ((a.center - b.center).length <= tol and a.axis.cross(b.axis).length <= _PARALLEL
                and abs(a.major - b.major) <= tol and abs(a.minor - b.minor) <= tol)
    if first.kind == 'cylinder':
        return (a.axis.cross(b.axis).length <= _PARALLEL and (a.center - b.center).cross(a.axis).length <= tol
                and abs(a.base_radius - b.base_radius) <= tol)
    assert first.kind == 'cone'
    return ((_cone_apex(a) - _cone_apex(b)).length <= tol
            and a.axis.dot(b.axis) * a.slope * b.slope > 0
            and a.axis.cross(b.axis).length <= _PARALLEL and abs(abs(a.slope) - abs(b.slope)) <= _PARALLEL)


def _round_classifier(face, original, extend):
    support = support_of(face)
    if support.kind == cad.GeomType.SPHERE:
        volume = round_band(support, -support.base_radius, support.base_radius)
    else:
        low, high = axial_bounds(support, original)
        pad = max(1., .08 * (high - low))
        low, high = low - pad, high + pad
        if support.kind == cad.GeomType.CONE:
            apex = support.station(_cone_apex(support))
            if support.slope > 0:
                low = max(low, apex)
            else:
                high = min(high, apex)
        volume = round_band(support, low, high)
    if not volume.is_valid:
        raise ValueError('Could not build a closed analytic side classifier for the tool.')
    return SplitTool(band_face(volume, support.kind) if extend else face, support, volume)


def _prepare_tools(stock, source_id, names, original, target, rows, results, number):
    prepared = []
    corners = _corners(original.bounding_box())
    for row in rows:
        selection, extend = row['tool'], row['extend']
        kind = selection['kind']
        offset = number(row['offset'], 'length')
        if not math.isfinite(offset) or abs(offset) > _MAX_SCALE:
            raise ValueError('Enter a finite splitting-plane offset within the model range.')
        if kind == 'plane':
            if not extend:
                raise ValueError('A work plane always covers the target; enable Extend Tool.')
            plane = splitting_plane(selection, offset, stock, source_id, names, results)
            prepared.append(SplitTool(_plane_tool(plane, corners), plane))
            continue
        if kind == 'face':
            index, _ = resolve_operation_geometry(selection, stock, source_id, names)
            if body_index_for_face(stock, index) in (None, target):
                raise ValueError('Pick a splitting face on a different body from the target.')
        geometry = split_tool_geometry(selection, stock, source_id, names, results)
        if not isinstance(geometry, cad.Face) or not geometry.is_valid:
            raise ValueError('Use a single planar, cylindrical, conical, spherical or toroidal face as a splitting tool.')
        if geometry.geom_type == cad.GeomType.PLANE:
            plane = cad.Plane(geometry)
            plane = cad.Plane(plane.origin + plane.z_dir * offset, x_dir=plane.x_dir, z_dir=plane.z_dir)
            cutter = _plane_tool(plane, corners) if extend else geometry.moved(cad.Pos(*tuple(plane.z_dir * offset)))
            prepared.append(SplitTool(cutter, plane))
        elif geometry.geom_type in ROUND_SUPPORT_TYPES:
            if offset != 0.:
                raise ValueError('Only planar splitting tools can use a distance offset.')
            prepared.append(_round_classifier(geometry, original, extend))
        elif geometry.geom_type == cad.GeomType.TORUS:
            if offset != 0.:
                raise ValueError('Only planar splitting tools can use a distance offset.')
            prepared.append(_toroidal_classifier(geometry, extend))
        else:
            raise ValueError('The selected support is not planar, cylindrical, conical, spherical or toroidal.')
    return tuple(prepared)


def _overlap(cell, volume):
    builder = BRepAlgoAPI_Common()
    from OCP.TopTools import TopTools_ListOfShape

    args, tools = TopTools_ListOfShape(), TopTools_ListOfShape()
    args.Append(cell.wrapped)
    tools.Append(volume.wrapped)
    builder.SetArguments(args)
    builder.SetTools(tools)
    builder.SetNonDestructive(True)
    builder.Build()
    if not builder.IsDone() or builder.Shape().IsNull():
        raise ValueError('Could not verify which side of a round tool contains the split piece.')
    result = sum(s.volume for s in cad.Compound(builder.Shape()).solids())
    if not math.isfinite(result):
        raise ValueError('The split piece does not have a finite classified volume.')
    return result


def _side(piece, tool, tol):
    if tool.kind == 'plane':
        return 'p' if _signed_side(piece, tool.support) > 0 else 'n'
    amount = _overlap(piece, tool.interior)
    volume = piece.volume
    threshold = max(tol ** 3, min(5.e-8 * volume, .001))
    if amount <= threshold:
        return 'p'
    if math.isclose(amount, volume, rel_tol=5.e-8, abs_tol=threshold):
        return 'n'
    raise ValueError('A split piece crosses the analytic tool. Extend it or choose a larger trimmed face.')


def _is_on_support(face, tool, tol):
    if face.area <= tol ** 2:
        return False
    if tool.kind == 'plane':
        if face.geom_type != cad.GeomType.PLANE:
            return False
        return (face.normal_at().cross(tool.support.z_dir).length <= _PARALLEL
                and abs((face.center() - tool.support.origin).dot(tool.support.z_dir)) <= tol)
    if face.geom_type.name.lower() != tool.kind:
        return False
    try:
        # Very small cone/sphere trims may be degenerate at their theoretical
        # poles. They are not acceptable witnesses, but do not change the side.
        actual = SplitTool(face, _toroidal_support(face) if tool.kind == 'torus' else support_of(face))
        return _same_support(actual, tool, tol)
    except ValueError:
        return False


def prepare_mixed_partition(stock, source_id, names, target, rows, results, number, *, allow_single=False):
    rows = _review_rows(rows, allow_single=allow_single)
    bodies = tuple(stock.solids()) if stock is not None else ()
    if (type(target) is not int or not 0 <= target < len(bodies) or not bodies[target].is_valid
            or not math.isfinite(bodies[target].volume) or bodies[target].volume <= MIN_CELL_VOLUME):
        raise ValueError('Select one valid closed target solid.')
    original = bodies[target]
    size = original.bounding_box().size.length
    if not math.isfinite(size) or size > _MAX_SCALE:
        raise ValueError('The target exceeds the supported mixed-split range.')
    tol = max(1.e-7, 1.e-9 * size)
    try:
        tools = _prepare_tools(stock, source_id, names, original, target, rows, results, number)
        if any(_same_support(tool, earlier, tol) for i, tool in enumerate(tools) for earlier in tools[:i]):
            raise ValueError('The same analytic support is selected more than once, after offsets.')
        splitter = BOPAlgo_Splitter()
        splitter.SetNonDestructive(True)

        def copy(shape):
            value = BRepBuilderAPI_Copy(shape.wrapped, True, False)
            if not value.IsDone():
                raise ValueError('Could not isolate the target and tools without changing original topology.')
            return value.Shape()

        splitter.AddArgument(copy(original))
        for tool in tools:
            splitter.AddTool(copy(tool.cutter))
        splitter.Perform()
        if splitter.HasErrors() or splitter.Shape().IsNull():
            raise ValueError('The selected tools did not make a valid solid split.')
        cells = tuple(cad.Compound(splitter.Shape()).solids())
        if (not 2 <= len(cells) <= MAX_MIXED_CELLS or any(not c.is_valid or not math.isfinite(c.volume)
                                                        or c.volume <= MIN_CELL_VOLUME for c in cells)):
            raise ValueError(f'The tools must produce 2–{MAX_MIXED_CELLS} valid closed pieces.')
        if not math.isclose(sum(c.volume for c in cells), original.volume, rel_tol=5.e-8, abs_tol=1.e-7):
            raise ValueError('The split did not preserve the original target volume.')
        marked = [(''.join(_side(body, tool, tol) for tool in tools), body) for body in cells]
        if len({key for key, _ in marked}) != len(cells):
            raise ValueError('Disconnected pieces share one tool-side key. Use a smaller split or another tool.')
        for i, tool in enumerate(tools):
            witnesses = {key[i] for key, body in marked
                         if any(_is_on_support(face, tool, tol) for face in body.faces())}
            if witnesses != {'p', 'n'}:
                raise ValueError(f'Splitting tool {i+1} did not create an interior boundary on both sides.')
        return MixedPartition(stock, target, tools, tuple(sorted(marked, key=lambda row: row[0])))
    except Standard_Failure as exc:
        raise ValueError('OpenCascade could not resolve the reviewed mixed split.') from exc


def _validate_keys(data, *, width):
    if (not isinstance(data, list) or not data or len(data) > MAX_MIXED_CELLS
            or any(not isinstance(key, str) or len(key) != width or set(key) - {'p', 'n'} for key in data)
            or data != sorted(set(data))):
        raise ValueError('Invalid stable mixed-split piece side keys.')
    return tuple(data)


def pack_mixed_split(partition, rows, names, kept):
    rows = _review_rows(rows)
    _, selected = partition.commit(kept)
    return {MIXED_BODY_SPLIT: {'tools': list(rows), 'pieces': list(partition.signatures), 'keep': list(selected),
                              'marks': [tool.mark() for tool in partition.tools]},
            'target': solid_body_reference(partition.source.solids(), names, partition.target)}


def rebuild_mixed_split(stock, source_id, names, args, results, number):
    entry = args.get(MIXED_BODY_SPLIT)
    if (set(args) != {MIXED_BODY_SPLIT, 'target'} or not isinstance(entry, dict)
            or set(entry) != {'tools', 'pieces', 'keep', 'marks'}):
        raise ValueError('Invalid reviewed mixed Split Body settings.')
    rows = _review_rows(entry['tools'])
    target = resolve_solid_body_reference(args['target'], stock.solids(), names)
    partition, kept = review_saved_mixed_partition(stock, source_id, names, target, rows, entry, results, number)
    result, selected = partition.commit(kept)
    return partition, result, selected


def review_saved_mixed_partition(stock, source_id, names, target, rows, entry, results, number, *, allow_single=False):
    """Verify one persistent review against the immutable input body list."""
    expected = _validate_keys(entry['pieces'], width=len(rows))
    kept = _validate_keys(entry['keep'], width=len(rows))
    if len(expected) < 2 or set(kept) - set(expected):
        raise ValueError('The retained pieces must belong to the reviewed complete split.')
    marks = entry['marks']
    if not isinstance(marks, list) or len(marks) != len(rows):
        raise ValueError('Invalid saved splitting-tool side directions.')
    for mark in marks:
        if not isinstance(mark, dict) or set(mark) != {'kind', 'direction'}:
            raise ValueError('Invalid saved splitting-tool side directions.')
        if mark['kind'] in ('plane', 'cone'):
            n = mark['direction']
            if (not isinstance(n, list) or len(n) != 3
                    or any(type(x) not in (int, float) or not math.isfinite(x) or abs(x) > 1.00000001 for x in n)
                    or abs(math.hypot(*n) - 1.) > 1.e-8):
                raise ValueError('Invalid saved splitting-tool side directions.')
        elif mark['kind'] not in ('cylinder', 'sphere', 'torus') or mark['direction'] is not None:
            raise ValueError('Invalid saved splitting-tool side directions.')
    saved = prepare_mixed_partition(stock, source_id, names, target, rows, results, number,
                                    allow_single=allow_single)
    for tool, previous in zip(saved.tools, marks, strict=True):
        direction = tool.mark()['direction']
        if tool.kind != previous['kind'] or direction is not None and cad.Vector(direction).dot(cad.Vector(previous['direction'])) <= 1.e-7:
            raise ValueError('A splitting tool changed type or reversed its reviewed side. Review the split again.')
    if saved.signatures != expected:
        raise ValueError('The tools now produce different pieces. Review the split again.')
    return saved, kept
