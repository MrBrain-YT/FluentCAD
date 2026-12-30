"""Read-only validation of the actual ordinary shell, never a reconstructed copy."""

from dataclasses import dataclass

import build123d as cad
from OCP.Standard import Standard_Failure

from UI.model.form_bridge_chain import (
    FORM_BRIDGE_CHAIN_KIND, authored_form_chain_members, bridge_chain_ids, check_saved_form_bridge_chain,
)
from UI.model.form_bridge_quilt import (
    FormQuiltIssue, FormQuiltRejected, _review_shell_topology, quilt_tolerance_issue,
)
from UI.model.form_chain_surface import FORM_CHAIN_SHELL_KIND, chain_shell_route
from UI.model.surface_body import SewnSurfaceBody


@dataclass(frozen=True, slots=True)
class LinkedFormShellInspection:
    face_count: int = 0
    seam_count: int = 0
    perimeter: tuple = ()
    issue: FormQuiltIssue | None = None
    findings: tuple = ()
    operands: tuple = ()

    @property
    def passed(self):
        return self.issue is None


def _rejected(code, message, *, features=()):
    return LinkedFormShellInspection(issue=FormQuiltIssue(code, message, features=features))


def _native_alias(original, candidate):
    """Check all entity types that could carry a shared native owner."""
    if original.wrapped.IsPartner(candidate.wrapped):
        return True
    for collection in ('faces', 'edges', 'vertices'):
        owners = tuple(shape.wrapped for shape in getattr(original, collection)())
        if any(shape.wrapped.IsPartner(owner) for shape in getattr(candidate, collection)() for owner in owners):
            return True
    return False


def inspect_linked_form_shell(graph, identity):
    step = graph.feature_step(identity)
    if step is None or step.suppressed or step.kind != FORM_CHAIN_SHELL_KIND:
        return _rejected('shell-selection', 'Choose an active linked ordinary Form shell to inspect.')
    prefix = graph.features[:next(i for i, current in enumerate(graph.features) if current.id == identity)]
    parent = next((item for item in prefix if item.id == step.input_id and not item.suppressed
                   and item.kind == FORM_BRIDGE_CHAIN_KIND), None)
    if parent is None:
        return _rejected('shell-source', 'The original finished Form chain is unavailable.')
    try:
        route = chain_shell_route(step.parameters)
        axis, members, _ = authored_form_chain_members(bridge_chain_ids(parent.parameters), prefix)
        owners = tuple(member.id for member in members)
        if route != owners:
            return _rejected('shell-route', 'The finished Form chain no longer has the saved complete chart route.',
                             features=(parent.id,))
        try:
            original = check_saved_form_bridge_chain(parent, prefix, graph.results, source_ids=owners)
        except FormQuiltRejected:
            return _rejected('shell-source-unverified', 'Check the original Form chain before diagnosing its ordinary copy.',
                             features=(parent.id,))
        current = graph.results.get(identity)
        if (type(current) is not SewnSurfaceBody or current.operation != FORM_CHAIN_SHELL_KIND
                or not isinstance(current.shell, cad.Shell) or current.source_ids != route):
            return _rejected('shell-result', 'The linked ordinary shell has no matching saved native result.')
        if _native_alias(original.shell, current.shell):
            return _rejected('shell-alias', 'The linked ordinary shell shares native topology with its Form source.',
                             features=(parent.id, identity))
        verified, findings = _review_shell_topology(
            current.shell, original.source_faces, axis, route, operation=FORM_CHAIN_SHELL_KIND)
        if (len(current.source_faces) != len(verified.source_faces)
                or any(not saved.is_same(proven)
                       for saved, proven in zip(current.source_faces, verified.source_faces, strict=True))
                or len(current.free_edges) != len(verified.free_edges)
                or any(sum(saved.is_same(proven) for saved in current.free_edges) != 1
                       for proven in verified.free_edges)):
            return _rejected('shell-record', 'The linked ordinary shell no longer matches its saved charts or perimeter.',
                             features=(identity,))
        operands = tuple((member.id, member.name, face)
                         for member, face in zip(members, verified.source_faces, strict=True))
        issue = quilt_tolerance_issue(findings) if findings else None
        return LinkedFormShellInspection(
            len(verified.source_faces), len(verified.source_faces) - 1,
            verified.free_edges if issue is None else (), issue, findings, operands,
        )
    except FormQuiltRejected as error:
        # A failed source or unverified output association cannot identify
        # physical faces on this ordinary shell, even if the source checker did.
        return LinkedFormShellInspection(issue=error.issue)
    except (ValueError, RuntimeError, Standard_Failure):
        return _rejected('shell-read', 'The saved linked ordinary shell could not be verified.', features=(identity,))
