"""A reviewed stack of parallel mesh sections, with exact contours and DXF."""
from dataclasses import dataclass
from math import isfinite
from pathlib import Path
from tempfile import TemporaryDirectory

import ezdxf
from ezdxf.math import OCS
import numpy as np

from UI.model.document_mesh_cut import DatumCutFrame
from UI.model.document_mesh_section import _section_workplane, mesh_section_paths, mesh_section_world_preview
from UI.model.mesh_diagnostics import diagnose_mesh
from UI.model.mesh_section_stack_circles import StationCircle, reviewed_station_circles, station_review_paths


MAX_SECTION_STATIONS = 24
MAX_SECTION_WORK = 1_200_000
_MISSING = 'Move the section plane so it intersects the mesh.'


@dataclass(frozen=True)
class SectionStackPlan:
    plane: object
    first: float
    spacing: float
    count: int
    circle_tolerance: float = 0.

    def __post_init__(self):
        if not isinstance(self.plane, DatumCutFrame) and self.plane not in ('XY', 'XZ', 'YZ'):
            raise ValueError('Choose a supported section plane.')
        if (type(self.first) not in (int, float) or not isfinite(self.first)
                or type(self.spacing) not in (int, float) or not isfinite(self.spacing)
                or abs(self.spacing) < 1.e-6
                or type(self.count) is not int or not 1 <= self.count <= MAX_SECTION_STATIONS
                or max(abs(self.first), abs(self.first + (self.count - 1) * self.spacing)) > 1.e9):
            raise ValueError('Choose 1–24 finite section offsets and a nonzero step.')
        if (type(self.circle_tolerance) not in (int, float) or not isfinite(self.circle_tolerance)
                or not 0. <= self.circle_tolerance <= 1000.):
            raise ValueError('Choose a supported circle fitting tolerance.')

    @property
    def offsets(self):
        # Repeated addition can drift into a nominally coincident plane.
        return tuple(self.first + i * self.spacing for i in range(self.count))


@dataclass(frozen=True)
class MeshSectionStation:
    index: int
    position: float
    paths: tuple
    closed_contours: int
    open_contours: int
    length_mm: float
    issue: str | None = None
    circles: tuple[StationCircle, ...] = ()
    shape_conflicts: int = 0

    @property
    def available(self):
        return bool(self.paths) and self.issue is None

    @property
    def segments(self):
        return sum(len(path) - 1 for path in self.paths)


@dataclass(frozen=True)
class MeshSectionStack:
    identity: str
    plan: SectionStackPlan
    stations: tuple[MeshSectionStation, ...]


def build_mesh_section_stack(source, plan, *, cancelled=None):
    if not isinstance(plan, SectionStackPlan):
        raise ValueError('Choose valid mesh section stack options.')
    if source.attachment is not None:
        raise ValueError('Resolve the mesh to its current world position before extracting sections.')
    if source.geometry.triangle_count * plan.count > MAX_SECTION_WORK:
        raise ValueError('This mesh and station count exceed the section comparison budget.')
    stopped = cancelled or (lambda: False)
    if stopped():
        return None
    status = diagnose_mesh(source.geometry)
    if any((status.non_manifold_edges, status.inconsistent_edges, status.duplicate_faces,
            status.degenerate_faces, status.coincident_vertices)):
        raise ValueError('Repair the mesh before extracting its section.')

    output = []
    for index, offset in enumerate(plan.offsets):
        if stopped():
            return None
        try:
            raw = mesh_section_paths(source.geometry, plan.plane, offset, cancelled=stopped)
            if raw is None:
                return None
            closed = sum(int(np.array_equal(item[0], item[-1])) for item in raw)
            length = sum(float(np.linalg.norm(np.diff(item, axis=0), axis=1).sum()) for item in raw)
            paths = tuple(tuple((float(x), float(y)) for x, y in path) for path in raw)
            reviewed = reviewed_station_circles(paths, plan.circle_tolerance, cancelled=stopped)
            if reviewed is None:
                return None
            circles, conflicts = reviewed
            station = MeshSectionStation(index, offset, paths, closed, len(paths) - closed, length,
                                         circles=circles, shape_conflicts=conflicts)
        except ValueError as exc:
            station = MeshSectionStation(index, offset, (), 0, 0, 0., _MISSING if str(exc) == _MISSING else str(exc))
        output.append(station)
    return None if stopped() else MeshSectionStack(source.identity, plan, tuple(output))


def selected_section_stations(stack, indices):
    if (not isinstance(stack, MeshSectionStack) or not isinstance(indices, (list, tuple, set, frozenset))
            or not indices or any(type(index) is not int or not 0 <= index < len(stack.stations) for index in indices)
            or len(set(indices)) != len(indices)):
        raise ValueError('Choose one or more valid reviewed mesh sections.')
    chosen = tuple(stack.stations[i] for i in sorted(indices))
    if any(not station.available for station in chosen):
        raise ValueError('Choose only mesh sections with valid contours.')
    return chosen


def station_world_paths(stack, station, *, fitted=False):
    if not any(station is actual for actual in stack.stations) or not station.available:
        raise ValueError('The selected mesh section is no longer available.')
    arrays = station_review_paths(station) if fitted else tuple(np.asarray(path, dtype=np.float64) for path in station.paths)
    world, _, _ = mesh_section_world_preview(stack.plan.plane, station.position, arrays)
    return world


def create_section_stack_features(stack, indices, source, *, construction=False, caption=None):
    """Build matching planes and editable profiles without importing a source dependency."""
    from UI.model.feature_graph import Feature

    if stack.identity != source.identity or type(construction) is not bool:
        raise ValueError('The reviewed section stack does not match the mesh.')
    features = []
    for station in selected_section_stations(stack, indices):
        title = caption(station.index + 1, source.name) if caption is not None else f'Section {station.index + 1}: {source.name}'
        origin, x_dir, normal, _ = _section_workplane(stack.plan.plane, station.position)
        plane = Feature.create((title + ' · Plane')[:128], 'datum_plane',
                               {'origin': origin, 'normal': normal, 'x_dir': x_dir})
        points, segments = {}, []
        replaced = {circle.contour: circle for circle in station.circles}
        for chain, path in enumerate(station.paths):
            if circle := replaced.get(chain):
                key = f'section_circle_{chain}'
                points[key] = list(circle.center)
                segments.append({'type': 'circle', 'center': key, 'radius': circle.radius, 'construction': construction})
                continue
            closed = path[-1] == path[0]
            vertex_ids = [f'section_{chain}_{i}' for i in range(len(path) - int(closed))]
            points.update((identity, list(point)) for identity, point in zip(vertex_ids, path[:len(vertex_ids)], strict=True))
            if closed:
                vertex_ids.append(vertex_ids[0])
            for i, j in zip(vertex_ids[:-1], vertex_ids[1:], strict=True):
                segments.append({'type': 'line', 'points': [i, j], 'construction': construction})
        features.extend((plane, Feature.create(title[:128], 'planar_sketch',
                                               {'entities': segments, 'points': points}, plane.id)))
    return tuple(features)


def mesh_section_dxf_path(path):
    out = Path(path).absolute()
    return out if out.suffix.casefold() == '.dxf' else out.with_suffix('.dxf')


def write_mesh_section_dxf(path, stack, indices, *, before_replace=None):
    """Exact 3D polyline exports on separate DXF layers, in model millimeters."""
    rows = selected_section_stations(stack, indices)
    target = mesh_section_dxf_path(path)
    doc = ezdxf.new('R2010')
    doc.header['$INSUNITS'] = 4
    space = doc.modelspace()
    for station in rows:
        layer = f'SECTION_{station.index + 1:03d}'
        doc.layers.new(layer, dxfattribs={'color': 1 + station.index % 6})
        circles = {circle.contour: circle for circle in station.circles}
        for i, (local, world) in enumerate(zip(station.paths, station_world_paths(stack, station), strict=True)):
            if circle := circles.get(i):
                origin, x, normal, _ = _section_workplane(stack.plan.plane, station.position)
                basis = np.asarray((x, np.cross(normal, x)))
                center = np.asarray(origin) + np.asarray(circle.center) @ basis
                coordinate_system = OCS(normal)
                space.add_circle(coordinate_system.from_wcs(center), circle.radius,
                                 dxfattribs={'layer': layer, 'extrusion': tuple(normal)})
                continue
            closed = local[0] == local[-1]
            coords = world[:-1] if closed else world
            entity = space.add_polyline3d([tuple(map(float, point)) for point in coords], dxfattribs={'layer': layer})
            if closed:
                entity.close()
    if doc.audit().has_errors:
        raise ValueError('The section DXF failed its contour checks.')
    with TemporaryDirectory(prefix='.fluentcad-section-stack-', dir=target.parent) as temp:
        staging = Path(temp) / 'sections.dxf'
        doc.saveas(staging)
        if before_replace is not None:
            before_replace()
        staging.replace(target)
    return target
