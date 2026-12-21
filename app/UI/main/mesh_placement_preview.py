"""Move attached mesh actors with component previews, never their saved geometry."""
from dataclasses import dataclass

from UI.main.mesh_scene import apply_mesh_actor_matrix
from UI.model.mesh_attachment import MeshPlacementFrame
from UI.model.mesh_component_document import mesh_geometry_envelope, placed_mesh_display


@dataclass
class _Witness:
    mesh: object
    actor: object
    original: object
    base: object
    envelope: tuple
    applied: object = None
    owns_matrix: bool = False


class MeshPlacementPreview:
    def __init__(self, scene, occurrences):
        self.scene = scene
        selected = frozenset(occurrences)
        self.witnesses = []
        if scene is None or not selected:
            return
        for mesh in scene.meshes:
            binding = mesh.attachment
            if binding is None or binding.occurrence not in selected:
                continue
            actor = scene.actors.get(mesh.identity)
            base = scene.presentation(mesh.identity)
            if actor is not None and base is not None and base.visible and base.pose is not None:
                self.witnesses.append(_Witness(mesh, actor, actor.GetUserMatrix(), base,
                                               mesh_geometry_envelope(mesh.geometry)))

    def current(self):
        return all(self.scene.find(w.mesh.identity) is w.mesh
                   and self.scene.actors.get(w.mesh.identity) is w.actor
                   and self.scene.presentation(w.mesh.identity) == w.base
                   and w.actor.GetUserMatrix() is (w.applied if w.owns_matrix else w.original)
                   for w in self.witnesses)

    def update(self, locations):
        if not self.witnesses:
            return True
        if not self.current():
            self.restore()
            return False
        candidates = []
        try:
            for witness in self.witnesses:
                delta = MeshPlacementFrame.from_location(locations[witness.mesh.attachment.occurrence])
                pose = witness.base.pose.transformed_by(delta)
                output = placed_mesh_display(witness.mesh, pose, visible=True, envelope=witness.envelope)
                if output.issue is not None:
                    raise ValueError(output.issue)
                candidates.append((witness, output.matrix))
            for witness, matrix in candidates:
                apply_mesh_actor_matrix(witness.actor, matrix)
                witness.applied = witness.actor.GetUserMatrix()
                witness.owns_matrix = True
        except (ValueError, KeyError, RuntimeError):
            self.restore()
            return False
        return True

    def restore(self):
        for witness in self.witnesses:
            if (witness.owns_matrix and self.scene.actors.get(witness.mesh.identity) is witness.actor
                    and witness.actor.GetUserMatrix() is witness.applied):
                visible = self.scene.presentation(witness.mesh.identity)
                if visible == witness.base:
                    witness.actor.SetUserMatrix(witness.original)
                elif visible is not None:
                    apply_mesh_actor_matrix(witness.actor, visible.matrix)
            witness.applied = None
            witness.owns_matrix = False
