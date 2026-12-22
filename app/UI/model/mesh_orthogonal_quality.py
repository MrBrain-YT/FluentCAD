"""Aspect-ratio recovery for native orthogonal polyhedra, including cutouts.

All native planar supports and boundary edges are certified against one
orthogonal frame. Their coordinates partition space into exact rectangular
cells: a cell interior cannot meet the boundary. Classification is therefore
not voxel approximation. Only the exposed faces of certified interior cells
are tessellated, with shared integral addresses on every station boundary.
"""
from collections import defaultdict
from dataclasses import dataclass
from itertools import product
from math import sqrt

import build123d as cad
import numpy as np
from OCP.BRepClass3d import BRepClass3d_SolidClassifier
from OCP.gp import gp_Pnt
from OCP.TopAbs import TopAbs_IN, TopAbs_OUT

from UI.model.mesh_rectangular_quality import UnsupportedRectangularMesh

_TOL = 1.e-7
_MAX_FACES = 96
_MAX_STATIONS = 64
_MAX_CELLS = 100_000


@dataclass(frozen=True)
class NativeFace:
    face: object
    axis: int
    station: int
    sign: int
    area: float


@dataclass(frozen=True)
class OrthogonalDomain:
    origin: np.ndarray
    axes: np.ndarray
    stations: tuple
    faces: tuple
    occupied: np.ndarray
    boundary: tuple
    volume: float


@dataclass(frozen=True)
class BoundaryTile:
    face: int
    axis: int
    station: int
    sign: int
    u: int
    v: int


def _native_vertices(shape):
    result = np.asarray([tuple(vertex.center()) for vertex in shape.vertices()], dtype=float)
    if result.ndim != 2 or result.shape[1] != 3 or not np.all(np.isfinite(result)):
        raise UnsupportedRectangularMesh('The orthogonal source has invalid vertices.')
    return result


def _frame(solid):
    points = _native_vertices(solid)
    if len(points) < 8 or len(points) > 1024:
        raise UnsupportedRectangularMesh('The orthogonal source exceeds the reviewed vertex range.')
    origin = np.asarray(min(points, key=lambda p: tuple(p)))
    edges = tuple(solid.edges())
    if not edges or len(edges) > 2048 or any(edge.geom_type != cad.GeomType.LINE for edge in edges):
        raise UnsupportedRectangularMesh('Orthogonal quality recovery requires straight native edges.')
    vectors = []
    for edge in edges:
        ends = _native_vertices(edge)
        if len(ends) != 2:
            raise UnsupportedRectangularMesh('An orthogonal edge must have two distinct vertices.')
        vector = ends[1] - ends[0]
        length = np.linalg.norm(vector)
        if length <= 10 * _TOL:
            raise UnsupportedRectangularMesh('An orthogonal edge is too small to certify.')
        direction = vector / length
        # Deterministic canonical orientation, to avoid topology order dependence.
        if direction[np.argmax(np.abs(direction))] < 0:
            direction = -direction
        vectors.append(direction)
    x = vectors[0]
    y = next((v for v in vectors if abs(float(v @ x)) < 1.e-10), None)
    if y is None:
        raise UnsupportedRectangularMesh('No independent orthogonal edge frame was found.')
    z = np.cross(x, y)
    z /= np.linalg.norm(z)
    y = np.cross(z, x)
    axes = np.stack((x, y, z))
    for edge in edges:
        local = _native_vertices(edge) @ axes.T
        delta = local[1] - local[0]
        dominant = int(np.argmax(np.abs(delta)))
        if np.max(np.abs(np.delete(delta, dominant))) > _TOL:
            raise UnsupportedRectangularMesh('A source edge is not parallel to an orthogonal station axis.')
    return origin, axes, (points - origin) @ axes.T


def _stations(values):
    result = []
    for value in sorted(float(x) for x in values):
        if not result or value - result[-1] > _TOL:
            result.append(value)
        elif value - result[-1] > _TOL / 10:
            raise UnsupportedRectangularMesh('Near-coincident orthogonal stations cannot be certified.')
    if not 2 <= len(result) <= _MAX_STATIONS or min(np.diff(result)) < 10 * _TOL:
        raise UnsupportedRectangularMesh('The source has too many or too-close orthogonal stations.')
    return np.asarray(result)


def _station_index(stations, value):
    candidates = np.flatnonzero(np.abs(stations-value) <= _TOL)
    if len(candidates) != 1:
        raise UnsupportedRectangularMesh('A source vertex does not match one certified station.')
    return int(candidates[0])


def _review_faces(solid, origin, axes, stations):
    faces = tuple(solid.faces())
    if not 6 <= len(faces) <= _MAX_FACES:
        raise UnsupportedRectangularMesh('The source exceeds the orthogonal face review range.')
    reviewed = []
    for face in faces:
        if face.geom_type != cad.GeomType.PLANE or not face.is_valid:
            raise UnsupportedRectangularMesh('Orthogonal quality recovery requires valid native planar faces.')
        vertices = (_native_vertices(face) - origin) @ axes.T
        local_normal = np.asarray(tuple(face.normal_at())) @ axes.T
        axis = int(np.argmax(np.abs(local_normal)))
        sign = 1 if local_normal[axis] > 0 else -1
        if abs(abs(local_normal[axis]) - 1.) > 1.e-10 or np.max(np.abs(np.delete(local_normal, axis))) > 1.e-10:
            raise UnsupportedRectangularMesh('A native face is not perpendicular to a station axis.')
        station = _station_index(stations[axis], vertices[0,axis])
        if np.max(np.abs(vertices[:,axis] - stations[axis][station])) > _TOL:
            raise UnsupportedRectangularMesh('A native face is not wholly on one station plane.')
        for dim in range(3):
            for value in vertices[:,dim]:
                _station_index(stations[dim], value)
        if not np.isfinite(face.area) or face.area <= _TOL**2:
            raise UnsupportedRectangularMesh('An orthogonal face has no certified positive area.')
        reviewed.append(NativeFace(face, axis, station, sign, float(face.area)))
    return tuple(reviewed)


def _classify_cells(solid, origin, axes, stations):
    """No boundary lies in any open cell: one exact native classification suffices."""
    dimensions = tuple(len(values)-1 for values in stations)
    if int(np.prod(dimensions)) > _MAX_CELLS:
        raise UnsupportedRectangularMesh('The orthogonal station cell count exceeds the review budget.')
    mids = tuple((values[1:]+values[:-1])*.5 for values in stations)
    widths = tuple(np.diff(values) for values in stations)
    occupied = np.empty(dimensions, dtype=bool)
    classifier = BRepClass3d_SolidClassifier(solid.wrapped)
    volume = 0.
    for cell in np.ndindex(dimensions):
        local = np.asarray([mids[i][cell[i]] for i in range(3)])
        world = origin + local @ axes
        classifier.Perform(gp_Pnt(*map(float, world)), _TOL)
        state = classifier.State()
        if state not in (TopAbs_IN, TopAbs_OUT):
            raise UnsupportedRectangularMesh('An open station cell could not be classified unambiguously.')
        occupied[cell] = state == TopAbs_IN
        if occupied[cell]:
            volume += float(np.prod([widths[i][cell[i]] for i in range(3)]))
    if not occupied.any() or not np.isclose(volume, solid.volume, rtol=1.e-9, atol=1.e-8):
        raise UnsupportedRectangularMesh('The orthogonal cell volume does not reproduce the native solid.')
    return occupied, volume


def _boundary_tiles(origin, axes, stations, faces, occupied):
    by_station = defaultdict(list)
    for i, record in enumerate(faces):
        by_station[record.axis, record.station, record.sign].append(i)
    covered = np.zeros(len(faces))
    boundary = []
    for cell in zip(*np.nonzero(occupied), strict=True):
        for axis in range(3):
            u,v = (axis+1)%3, (axis+2)%3
            for sign in (-1,1):
                adjacent = list(cell)
                adjacent[axis] += sign
                if 0 <= adjacent[axis] < occupied.shape[axis] and occupied[tuple(adjacent)]:
                    continue
                station = cell[axis] + (sign > 0)
                local = np.zeros(3)
                local[axis] = stations[axis][station]
                u0,u1 = stations[u][cell[u]:cell[u]+2]
                v0,v1 = stations[v][cell[v]:cell[v]+2]
                local[u],local[v] = (u0+u1)/2, (v0+v1)/2
                candidates = by_station[axis,station,sign]
                # All native face edges are on station boundaries, so a tile
                # interior has no trim crossings. Verify a central witness
                # and independent offset interior witnesses on the same face.
                match = [i for i in candidates if faces[i].face.is_inside(tuple(origin+local@axes), tolerance=_TOL)]
                if len(match) != 1:
                    raise UnsupportedRectangularMesh('An exposed cell tile has no unique native face witness.')
                identity = match[0]
                for a,b in product((.25,.75), repeat=2):
                    local[u],local[v] = u0+(u1-u0)*a,v0+(v1-v0)*b
                    if not faces[identity].face.is_inside(tuple(origin+local@axes), tolerance=_TOL):
                        raise UnsupportedRectangularMesh('The exposed tile does not preserve the native face trim.')
                covered[identity] += (u1-u0)*(v1-v0)
                boundary.append(BoundaryTile(identity,axis,int(station),sign,int(cell[u]),int(cell[v])))
    if not np.allclose(covered, [item.area for item in faces], rtol=1.e-9, atol=1.e-8):
        raise UnsupportedRectangularMesh('Exposed station tiles do not cover every native face exactly.')
    return tuple(boundary)


def review_domain(solid):
    if not solid.is_valid or not np.isfinite(solid.volume) or solid.volume <= 0:
        raise UnsupportedRectangularMesh('Orthogonal quality recovery requires a valid positive solid.')
    origin,axes,local = _frame(solid)
    stations = tuple(_stations(local[:,i]) for i in range(3))
    faces = _review_faces(solid,origin,axes,stations)
    occupied,volume = _classify_cells(solid,origin,axes,stations)
    tiles = _boundary_tiles(origin,axes,stations,faces,occupied)
    return OrthogonalDomain(origin,axes,stations,faces,occupied,tiles,volume)


def _choose_counts(domain, max_edge, max_aspect, budget):
    if max_aspect < 2:
        raise UnsupportedRectangularMesh('An orthogonal right-triangle grid cannot meet aspect below two.')
    widths = tuple(np.diff(values) for values in domain.stations)
    shortest = min(float(min(values)) for values in widths)
    target = min(shortest,max_edge/sqrt(2)) if max_edge is not None else shortest
    best = None
    # All local steps are close to one common spacing. Both rounding schemes
    # are considered and exact per-tile diameter/aspect are checked.
    for divisor in range(1,129):
        spacing = target / divisor
        for rounding in (np.ceil, np.rint):
            raw = tuple(np.maximum(1,rounding(values/spacing)) for values in widths)
            if any(not np.all(np.isfinite(values)) or np.any(values>budget) for values in raw):
                continue
            counts = tuple(values.astype(np.int64) for values in raw)
            steps = tuple(w/c for w,c in zip(widths,counts,strict=True))
            total = 0
            valid = True
            for tile in domain.boundary:
                u,v = (tile.axis+1)%3,(tile.axis+2)%3
                a,b = steps[u][tile.u], steps[v][tile.v]
                if a/b+b/a > max_aspect or (max_edge is not None and np.hypot(a,b) > max_edge):
                    valid = False
                    break
                total += 2*int(counts[u][tile.u])*int(counts[v][tile.v])
                if total>budget or best is not None and total>=best[0]:
                    valid = False
                    break
            if valid:
                best = total,counts
        if best is not None:
            break
    if best is None:
        raise UnsupportedRectangularMesh('No orthogonal quality grid fits the exact aspect, edge length and triangle budget.')
    return best


def _subdivide(stations, counts):
    coordinates, offsets = [stations[0]], [0]
    for i,count in enumerate(counts):
        coordinates.extend(np.linspace(stations[i],stations[i+1],int(count)+1)[1:])
        offsets.append(len(coordinates)-1)
    return np.asarray(coordinates),np.asarray(offsets,dtype=int)


def _surface_grid(domain, counts, expected):
    grid,offset = zip(*[_subdivide(stations,count) for stations,count in zip(domain.stations,counts,strict=True)],strict=True)
    addresses = {}
    points,triangles,owners = [],[],[]

    def vertex(address):
        address = tuple(address)
        if address not in addresses:
            addresses[address] = len(points)
            local = np.asarray([grid[i][address[i]] for i in range(3)])
            points.append(domain.origin+local@domain.axes)
        return addresses[address]

    for tile in domain.boundary:
        axis = tile.axis
        u,v = (axis+1)%3,(axis+2)%3
        for i in range(offset[u][tile.u],offset[u][tile.u+1]):
            for j in range(offset[v][tile.v],offset[v][tile.v+1]):
                corners = []
                for du,dv in ((0,0),(1,0),(1,1),(0,1)):
                    address = [0,0,0]
                    address[axis] = offset[axis][tile.station]
                    address[u],address[v] = i+du,j+dv
                    corners.append(vertex(address))
                if tile.sign<0:
                    corners.reverse()
                a,b,c,d = corners
                triangles.extend(((a,b,c),(a,c,d)))
                owners.extend((tile.face,tile.face))
    if len(triangles)!=expected:
        raise UnsupportedRectangularMesh('The conforming station grid is incomplete.')
    return np.asarray(points),np.asarray(triangles,dtype=np.int64),np.asarray(owners,dtype=int)


def _review_output(domain,points,facets,owners,format_name,max_edge,max_aspect):
    from UI.model.mesh_export_quality import _encode_points,_measure

    encoded = _encode_points(points,format_name)
    if len(np.unique(encoded,axis=0))!=len(points):
        raise UnsupportedRectangularMesh('Orthogonal grid vertices collapse at output precision.')
    try:
        edges,aspects = _measure(encoded,facets)
    except ValueError as exc:
        raise UnsupportedRectangularMesh('The orthogonal grid degenerates at output precision.') from exc
    if aspects.max()>max_aspect or max_edge is not None and edges.max()>max_edge:
        raise UnsupportedRectangularMesh('The encoded orthogonal grid exceeds the requested quality limits.')
    # Check every directed edge has exactly one reverse incident edge.
    pairs = facets[:,(0,1,1,2,2,0)].reshape(-1,2)
    order = np.lexsort((pairs[:,1],pairs[:,0]))
    reverse = pairs[:,::-1]
    rev_order = np.lexsort((reverse[:,1],reverse[:,0]))
    if (not np.array_equal(pairs[order],reverse[rev_order])
            or np.any(np.all(pairs[order][1:]==pairs[order][:-1],axis=1))):
        raise UnsupportedRectangularMesh('The orthogonal grid is not a closed oriented manifold.')
    local = encoded.astype(np.float64)-domain.origin
    a,b,c = local[facets].transpose(1,0,2)
    normals = np.cross(b-a,c-a)
    area2 = np.linalg.norm(normals,axis=1)
    volume = np.einsum('ij,ij->i',a,np.cross(b,c)).sum()/6
    if not np.isclose(volume,domain.volume,rtol=2.e-5,atol=1.e-8):
        raise UnsupportedRectangularMesh('The encoded orthogonal grid does not preserve native volume.')
    station_coordinates = local@domain.axes.T
    scale = max(float(np.max(np.abs(encoded))),1.)
    tolerance = (4*np.finfo(np.float32).eps*scale if format_name=='stl-binary'
                 else 2.e-7 if format_name=='3mf' else 1.e-9)
    for i,face in enumerate(domain.faces):
        mask = owners==i
        if not mask.any():
            raise UnsupportedRectangularMesh('An encoded orthogonal native face has no triangles.')
        unit = normals[mask]/area2[mask,None]
        expected = domain.axes[face.axis]*face.sign
        if (np.min(unit@expected)<1.-2.e-5
                or np.max(np.abs(station_coordinates[facets[mask],face.axis]-
                                domain.stations[face.axis][face.station]))>tolerance
                or not np.isclose(area2[mask].sum()/2,face.area,rtol=2.e-5,atol=1.e-8)):
            raise UnsupportedRectangularMesh('An encoded orthogonal face no longer matches the native support.')
    return encoded,facets


def orthogonal_quality_grid(solid,format_name,max_edge,max_aspect,budget):
    domain = review_domain(solid)
    expected,counts = _choose_counts(domain,max_edge,max_aspect,budget)
    points,facets,owners = _surface_grid(domain,counts,expected)
    return _review_output(domain,points,facets,owners,format_name,max_edge,max_aspect)
