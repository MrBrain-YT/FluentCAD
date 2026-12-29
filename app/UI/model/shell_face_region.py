"""Exact seed regions and provenance for native open-shell face selection."""
from dataclasses import dataclass

import numpy as np
import pyvista as pv
from vtkmodules.util.numpy_support import vtk_to_numpy

from UI.model.seed_boundary import build_native_incidence
from UI.model.form_bridge_chain import FORM_BRIDGE_CHAIN_KIND
from UI.model.axial_surface_range import AXIAL_SURFACE_RANGE_KIND
from UI.model.axial_surface_offset import AXIAL_SURFACE_OFFSET_KIND
from UI.model.ruled_surface_loft import RULED_LOFT_KIND
from UI.model.shell_region_bookmark import ShellRegionBookmark, is_extrusion_span_id, is_loft_span_id
from UI.model.surface_body_pattern import SURFACE_PATTERN_KIND
from UI.model.surface_body import EXTRUDE_SURFACE_KIND, SewnSurfaceBody, unstitch_selection


@dataclass(frozen=True)
class ShellFaceRegion:
    source: object
    seed: int
    edges: frozenset
    faces: frozenset
    source_face_ids: tuple


class OpenShellTopology:
    """The canonical native face/edge tables of a displayed sewn shell."""
    def __init__(self, source):
        native = source.native
        if not isinstance(native, SewnSurfaceBody) or native.shell.wrapped.Closed():
            raise ValueError('Choose an open sewn surface shell.')
        self.source = source
        self.faces = tuple(native.shell.faces())
        self.edges = tuple(native.shell.edges())
        self.edge_ids = {edge: i for i, edge in enumerate(self.edges)}
        if not 2 <= len(self.faces) <= 48 or len(self.edge_ids) != len(self.edges):
            raise ValueError('This shell has no bounded, unique native face and edge table.')
        # Generated shells carry authored span identities rather than extractable
        # source faces. Pattern copies retain those identities at new locations.
        slots = native.region_face_ids
        loft = bool(slots and native.operation in (RULED_LOFT_KIND, SURFACE_PATTERN_KIND)
                    and all(map(is_loft_span_id, slots)))
        extrude = bool(slots and native.operation in (EXTRUDE_SURFACE_KIND, SURFACE_PATTERN_KIND, AXIAL_SURFACE_RANGE_KIND, AXIAL_SURFACE_OFFSET_KIND)
                       and all(map(is_extrusion_span_id, slots)))
        if slots and (native.source_ids or len(slots) != len(self.faces) or not (loft or extrude)):
            raise ValueError('This shell has no unambiguous authored face span identities.')
        numbered = {key: position for position, key in enumerate(slots, 1)}
        self.loft_spans = numbered if loft else {}
        self.extrusion_spans = numbered if extrude else {}
        self.can_copy_form_charts = native.operation == FORM_BRIDGE_CHAIN_KIND
        self.can_unstitch = not slots and not self.can_copy_form_charts
        authored = slots or native.source_ids
        if self.can_copy_form_charts and (
                len(self.faces) not in (5, 7, 9) or not native.shell.is_valid
                or len(authored) != len(self.faces) or len(native.source_faces) != len(self.faces)
                or any(not isinstance(key, str) or not 1 <= len(key) <= 128 for key in authored)
                or any(len(face.edges()) != 4 for face in self.faces)):
            raise ValueError('This Form chain has no unambiguous original chart identities.')
        provenance = []
        for face in self.faces:
            ids = [key for key, original in zip(authored, native.source_faces) if face.is_same(original)]
            if len(ids) != 1:
                raise ValueError('The shell does not identify each sewn face unambiguously.')
            if self.can_unstitch:
                unstitch_selection(native, ids[0])
            provenance.append(ids[0])
        if len(set(provenance)) != len(self.faces):
            raise ValueError('The shell contains repeated source faces.')
        self.face_sources = tuple(provenance)
        self.incidence = build_native_incidence(range(len(self.faces)), self.faces, self.edge_ids)
        if self.incidence.non_manifold:
            raise ValueError('The shell has non-manifold face adjacency.')
        self.seams = frozenset(index for index, incident in self.incidence.incident_faces.items() if len(incident) == 2)
        if not self.seams:
            raise ValueError('The shell has no shared native boundary edges.')

        mesh = source.mesh
        ids = mesh.GetCellData().GetArray('face_id') if mesh is not None else None
        if ids is None or ids.GetNumberOfTuples() != mesh.GetNumberOfCells() or ids.GetNumberOfComponents() != 1:
            raise ValueError('The displayed shell does not have a certified face map.')
        self._ids = vtk_to_numpy(ids).copy()
        if self._ids.dtype.kind not in 'iu' or set(self._ids.tolist()) != set(range(len(self.faces))):
            raise ValueError('Some native shell faces are absent from the displayed face map.')
        self._mesh_time = mesh.GetMTime()

    def current(self, source):
        return self.source.corresponds(source) and self.source.mesh.GetMTime() == self._mesh_time

    def seam_edges(self, face_index):
        return self.incidence.face_edges.get(face_index, frozenset()) & self.seams

    def region(self, seed, seam_indices):
        indices = frozenset(seam_indices)
        if not indices or not indices <= self.seams:
            raise ValueError('Choose at least one shared edge of the shell. Its free rims already stop the region.')
        if seed not in self.incidence.face_edges:
            raise ValueError('Choose the shell face that seeds the region.')
        faces = frozenset(self.incidence.flood(seed, indices))
        records = tuple(key for i, key in enumerate(self.face_sources) if i in faces)
        return ShellFaceRegion(self.source, seed, indices, faces, records)

    def region_from_faces(self, seed, barrier_faces):
        barriers = frozenset(barrier_faces)
        if seed not in self.incidence.face_edges:
            raise ValueError('Choose the shell face that seeds the region.')
        if not barriers or seed in barriers:
            raise ValueError('Choose a seed and at least one different boundary face.')
        if not barriers <= self.incidence.face_edges.keys():
            raise ValueError('Every boundary face must belong to this visible shell.')
        faces, edges = self.incidence.flood_to_faces(seed, barriers)
        records = tuple(key for i, key in enumerate(self.face_sources) if i in faces)
        return ShellFaceRegion(self.source, seed, edges, frozenset(faces), records)

    def bookmark(self, region):
        return ShellRegionBookmark(self.source.identity, self.face_sources[region.seed], region.source_face_ids)

    def restore(self, bookmark):
        if (bookmark.shell != self.source.identity or bookmark.seed not in self.face_sources
                or not set(bookmark.faces) < set(self.face_sources)):
            raise ValueError('The saved shell region no longer has the same source faces.')
        inside = {i for i, key in enumerate(self.face_sources) if key in bookmark.faces}
        separating = {edge for edge in self.seams
                      if sum(face in inside for face in self.incidence.incident_faces[edge]) == 1}
        candidate = self.region(self.face_sources.index(bookmark.seed), separating)
        if candidate.faces != inside:
            raise ValueError('The saved shell region no longer forms one bounded region.')
        return candidate

    def mesh_for(self, indices):
        ids = np.flatnonzero(np.isin(self._ids, tuple(indices)))
        if not len(ids):
            return None
        return pv.wrap(self.source.mesh).extract_cells(ids).extract_surface(algorithm='dataset_surface')

    def seam_curve(self, index):
        edge = self.edges[index]
        sample_count = max(2, min(129, int(edge.length * 5.) + 2))
        points = np.asarray([tuple(edge.position_at(t)) for t in np.linspace(0., 1., sample_count)])
        return pv.lines_from_points(points)
