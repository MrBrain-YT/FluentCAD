"""Match a reviewed collection of scan meshes to native CAD solid candidates."""
from dataclasses import dataclass
from math import isfinite

import build123d as cad

from UI.model.document_mesh import mesh_document
from UI.model.document_mesh_axial import MeshFitDeviationError, fit_axial_mesh
from UI.model.document_mesh_cone import fit_conical_mesh
from UI.model.document_mesh_faceted import MAX_FACETED_TRIANGLES, convert_faceted_mesh
from UI.model.document_mesh_polygonal_prism import fit_polygonal_prism
from UI.model.document_mesh_planar_regions import fit_planar_regions
from UI.model.document_mesh_orthogonal_fit import fit_orthogonal_regions
from UI.model.document_mesh_grouped_fit import fit_grouped_planar_regions
from UI.model.document_mesh_group_plane_fit import fit_group_planes
from UI.model.document_mesh_planar_large import MAX_PLANAR_TRIANGLES
from UI.model.document_mesh_prism_fit import fit_prism_mesh
from UI.model.document_mesh_sphere import fit_spherical_mesh
from UI.model.document_mesh_torus import fit_toroidal_mesh


MAX_RECONSTRUCTION_BODIES = 8
MAX_RECONSTRUCTION_TRIANGLES = 4_800
MAX_PLANAR_RECONSTRUCTION_TRIANGLES = 40_000
FITTERS = {
    'sphere': fit_spherical_mesh, 'torus': fit_toroidal_mesh, 'cone': fit_conical_mesh,
    'axial': fit_axial_mesh, 'prism': fit_prism_mesh, 'polygonal': fit_polygonal_prism,
}
EXPLICIT_PLANAR_MODES = ('planar_regions','orthogonal_regions','grouped_planar_regions','fit_group_planes')
MODES = ('automatic', *FITTERS, *EXPLICIT_PLANAR_MODES, 'faceted')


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
    group_faces: tuple = ()
    vertex_displacement: float | None = None
    normal_deviation_deg: float | None = None
    group_area_comparison: tuple = ()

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
            fitter = {'planar_regions':fit_planar_regions,'orthogonal_regions':fit_orthogonal_regions,
                      'grouped_planar_regions':fit_grouped_planar_regions,'fit_group_planes':fit_group_planes}.get(name) or FITTERS[name]
            fit = fitter(mesh, limit, cancelled=stopped)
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
                                 fit.mesh_volume, fit.solid_volume, group_faces=getattr(fit,'groups',()),
                                 vertex_displacement=getattr(fit,'vertex_displacement',None),
                                 normal_deviation_deg=getattr(fit,'normal_deviation_deg',None),
                                 group_area_comparison=fit.area_comparison() if hasattr(fit,'area_comparison') else ())
    return ReconstructedMesh(mesh, request.mode,
                             issue='No reviewed analytic shape could be verified. Select a mode or use Faceted explicitly.')



def reconstruction_budget(entries):
    """Review legacy analytic/faceted and explicit direct-planar limits separately."""
    entries=tuple(entries)
    if not 1<=len(entries)<=MAX_RECONSTRUCTION_BODIES:
        return False
    legacy=0
    total=0
    for count,mode in entries:
        if type(count) is not int or count<4 or mode not in MODES:
            return False
        if mode in EXPLICIT_PLANAR_MODES:
            if count>MAX_PLANAR_TRIANGLES:
                return False
        else:
            if count>MAX_FACETED_TRIANGLES:
                return False
            legacy+=count
        total+=count
    return legacy<=MAX_RECONSTRUCTION_TRIANGLES and total<=MAX_PLANAR_RECONSTRUCTION_TRIANGLES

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
    total=sum(source.geometry.triangle_count for source in selected)
    legacy=sum(source.geometry.triangle_count for source,request in zip(selected,settings,strict=True)
               if request.mode not in EXPLICIT_PLANAR_MODES)
    if legacy>MAX_RECONSTRUCTION_TRIANGLES or total>MAX_PLANAR_RECONSTRUCTION_TRIANGLES:
        raise ValueError('Review up to 4,800 analytic/faceted triangles and 40,000 total planar-region triangles.')
    if any(source.attachment is not None for source in selected):
        raise ValueError('Resolve the selected meshes to world coordinates before reconstruction.')
    stopped = cancelled or (lambda: False)
    reviewed = []
    for source, request in zip(selected, settings, strict=True):
        if stopped():
            return None
        maximum = MAX_PLANAR_TRIANGLES if request.mode in EXPLICIT_PLANAR_MODES else MAX_FACETED_TRIANGLES
        if not 4 <= source.geometry.triangle_count <= maximum:
            issue = ('Planar-region reconstruction supports 4–20,000 triangles.'
                     if request.mode in EXPLICIT_PLANAR_MODES else 'Faceted conversion supports 4–1200 triangles.')
            reviewed.append(ReconstructedMesh(source,request.mode,issue=issue))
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
