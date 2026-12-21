"""Match a reviewed collection of scan meshes to native CAD solid candidates."""
from dataclasses import dataclass
from math import isfinite

import build123d as cad

from UI.model.document_mesh import mesh_document
from UI.model.document_mesh_axial import MeshFitDeviationError, fit_axial_mesh
from UI.model.document_mesh_cone import fit_conical_mesh
from UI.model.document_mesh_faceted import MAX_FACETED_TRIANGLES, convert_faceted_mesh
from UI.model.document_mesh_polygonal_prism import fit_polygonal_prism
from UI.model.document_mesh_prism_fit import fit_prism_mesh
from UI.model.document_mesh_sphere import fit_spherical_mesh
from UI.model.document_mesh_torus import fit_toroidal_mesh


MAX_RECONSTRUCTION_BODIES = 8
MAX_RECONSTRUCTION_TRIANGLES = 4_800
FITTERS = {
    'sphere': fit_spherical_mesh, 'torus': fit_toroidal_mesh, 'cone': fit_conical_mesh,
    'axial': fit_axial_mesh, 'prism': fit_prism_mesh, 'polygonal': fit_polygonal_prism,
}
MODES = ('automatic', *FITTERS, 'faceted')


@dataclass(frozen=True)
class ReconstructionRequest:
    mesh_id: str
    mode: str

    def __post_init__(self):
        if not isinstance(self.mesh_id, str) or not self.mesh_id or self.mode not in MODES:
            raise ValueError('Choose a supported mesh reconstruction mode.')


@dataclass(frozen=True)
class ReconstructedMesh:
    asset: object
    proposed: str
    mode: str | None = None
    solid: object = None
    deviation: float | None = None
    mesh_volume: float | None = None
    solid_volume: float | None = None
    issue: str | None = None

    @property
    def accepted(self):
        return self.solid is not None and self.issue is None


@dataclass(frozen=True)
class ReconstructionReview:
    rows: tuple[ReconstructedMesh, ...]
    limit: float


def _fit_assigned(mesh, request, limit, stopped):
    if request.mode == 'faceted':
        result = convert_faceted_mesh(mesh.geometry, cancelled=stopped)
        if result is None:
            return None
        volume = result.volume
        return ReconstructedMesh(mesh, request.mode, request.mode, result, 0., volume, volume)

    modes = tuple(FITTERS) if request.mode == 'automatic' else (request.mode,)
    for name in modes:
        if stopped():
            return None
        try:
            fit = FITTERS[name](mesh, limit, cancelled=stopped)
        except MeshFitDeviationError as exc:
            # This geometry qualified for a concrete analytic type. Do not
            # silently fall back to planar polygonal geometry to pass a limit.
            return ReconstructedMesh(mesh, request.mode, name, deviation=exc.bound,
                                     issue='The recognized shape exceeds the allowed surface deviation.')
        except ValueError:
            if len(modes) == 1:
                raise
            continue
        if fit is None:
            return None
        return ReconstructedMesh(mesh, request.mode, name, fit.solid, fit.surface_bound,
                                 fit.mesh_volume, fit.solid_volume)
    return ReconstructedMesh(mesh, request.mode,
                             issue='No reviewed analytic shape could be verified. Select a mode or use Faceted explicitly.')


def review_native_reconstructions(meshes, requests, limit, *, cancelled=None):
    if type(limit) not in (int, float) or not isfinite(limit) or not 1.e-6 <= limit <= 1.e6:
        raise ValueError('Choose a finite mesh reconstruction tolerance between 0.000001 and 1000000 mm.')
    sources = mesh_document(meshes)
    offered = {source.identity: source for source in sources}
    settings = tuple(requests)
    if (not 1 <= len(settings) <= MAX_RECONSTRUCTION_BODIES
            or not all(isinstance(request, ReconstructionRequest) for request in settings)
            or len({request.mesh_id for request in settings}) != len(settings)
            or any(request.mesh_id not in offered for request in settings)):
        raise ValueError('Select 1–8 distinct mesh bodies for reconstruction.')
    selected = tuple(offered[request.mesh_id] for request in settings)
    if sum(source.geometry.triangle_count for source in selected) > MAX_RECONSTRUCTION_TRIANGLES:
        raise ValueError('Review up to 4,800 source triangles at a time.')
    if any(source.attachment is not None for source in selected):
        raise ValueError('Resolve the selected meshes to world coordinates before reconstruction.')
    stopped = cancelled or (lambda: False)
    reviewed = []
    for source, request in zip(selected, settings, strict=True):
        if stopped():
            return None
        if not 4 <= source.geometry.triangle_count <= MAX_FACETED_TRIANGLES:
            reviewed.append(ReconstructedMesh(source, request.mode, issue='Faceted conversion supports 4–1200 triangles.'))
            continue
        try:
            result = _fit_assigned(source, request, float(limit), stopped)
        except (ValueError, RuntimeError) as exc:
            result = ReconstructedMesh(source, request.mode, issue=str(exc))
        if result is None:
            return None
        if result.accepted and (not isinstance(result.solid, cad.Solid) or not result.solid.is_valid
                                or result.solid_volume <= 0. or result.deviation > limit):
            result = ReconstructedMesh(source, request.mode, issue='The reconstructed solid could not be verified.')
        reviewed.append(result)
    return None if stopped() else ReconstructionReview(tuple(reviewed), float(limit))


def selected_reconstructions(report, identities):
    if (not isinstance(report, ReconstructionReview) or not isinstance(identities, (list, tuple, set, frozenset))
            or not identities or not all(isinstance(item, str) for item in identities)
            or len(frozenset(identities)) != len(identities)):
        raise ValueError('Choose at least one verified reconstruction.')
    requested = frozenset(identities)
    entries = tuple(row for row in report.rows if row.accepted and row.asset.identity in requested)
    if len(entries) != len(requested):
        raise ValueError('Choose only verified reconstructions.')
    return entries


def reconstruction_graph(graph, report, identities, name):
    """Build all reviewed BReps first and install the candidate in one Undo."""
    from UI.model.feature_graph import Feature
    from UI.model.legacy_conversion import encode_body

    rows = selected_reconstructions(report, identities)
    input_id = graph.latest_solid_id
    inserted = []
    for row in rows:
        title = name(row.asset.name, row.mode).strip()
        if not title:
            raise ValueError('Choose a name for the reconstructed solid.')
        inserted.append(Feature.create(title[:128], 'frozen_body',
                                        {'brep': encode_body(row.solid), 'imported_project': True}, input_id))
        input_id = inserted[-1].id
    candidate = graph.inserting(len(graph.features), inserted)
    expected = len(graph.latest_solid.solids()) if graph.latest_solid is not None else 0
    for step in inserted:
        expected += 1
        part = candidate.results.get(step.id)
        if part is None or len(part.solids()) != expected:
            raise ValueError('Not all reconstructed solids were preserved. No result was added.')
    return candidate
