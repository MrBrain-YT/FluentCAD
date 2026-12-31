"""One reviewed Delete Face candidate for the lifetime of a face editor."""
from copy import deepcopy
from dataclasses import replace
from functools import partial
from types import SimpleNamespace

import build123d as cad

from UI.main import heal_process
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.delete_face_heal import heal_executor
from UI.model.face_edit_feature import face_target_scope
from UI.model.geometry_references import GeometryReferenceBatch, GeometryReferenceUnavailable, make_reference


class HealPreview:
    def __init__(self, manager, window, translate, feature, source_id, saved_indices, hidden):
        # The worker belongs to the main window, even after the dialog is
        # reparented into the operation panel.
        self.window = window
        self.shell_language = SimpleNamespace(text=translate)
        self.graph = manager.parametric_graph
        self.part = manager.current_part
        self.marker = manager.marker_edit
        self.feature = feature
        self.source_id = source_id
        self.source = self.graph.results[source_id]
        self.saved_indices = saved_indices
        self.hidden = hidden
        self.key = self.candidate = self.mesh = None

    def current(self, manager):
        return (manager.current_part is self.part and self.graph.results.get(self.source_id) is self.source
                and manager.marker_edit is self.marker
                and manager.active_component_occurrence is None)

    def executor(self):
        return heal_executor(partial(heal_process.remove_in_worker, self))

    def parameters(self, indices, options, lookup=None):
        if not indices:
            raise ValueError('Select faces to remove and leave the supporting faces of the solid unselected.')
        saved = self.feature.parameters
        if indices == self.saved_indices and options == {k: v for k, v in saved.items() if k != 'target_faces'}:
            # Keep the exact pinned witnesses and their order when reopening a
            # saved Delete. The graph can reuse this operation and its suffix.
            return deepcopy(saved)
        source = self.source
        names = self.graph.body_names[self.source_id]
        lookup = lookup or GeometryReferenceBatch(source)
        refs = []
        for index in indices:
            try:
                ref = make_reference(self.source_id, source, 'face', index, names, body_frame=True, _lookup=lookup)
            except GeometryReferenceUnavailable:
                # Closely spaced identical holes need the same narrow witness
                # as a face removed directly from the viewport.
                ref = make_reference(self.source_id, source, 'face', index, names, body_frame=True,
                                     tolerance=1.e-7, _lookup=lookup)
                ref['exact_center'] = True
            if ref.get('version') != 3 or ref.get('body_frame') is not True:
                raise ValueError('This operation requires pinned body-local face references.')
            ref['track_survivors'] = False
            refs.append(ref)
        return {'target_faces': refs, **options}

    def evaluate(self, indices, options):
        key = indices, options
        if key == self.key:
            return self.candidate
        self.key = self.candidate = self.mesh = None
        lookup = GeometryReferenceBatch(self.source)
        parameters = self.parameters(indices, options, lookup)
        if any(ref.get('body_id') in self.hidden for ref in parameters['target_faces']):
            raise ValueError('Select visible faces in the current view.')
        feature = replace(self.feature, parameters=parameters, input_id=self.source_id)
        # This scope includes any dependent operations rebuilt by an edit.
        # Let HealStopped abort the entire evaluation without a fallback.
        with face_target_scope(lookup), self.executor():
            if self.saved_indices is None:
                candidate = self.graph.inserting(len(self.graph.features), [feature])
            else:
                candidate = self.graph.replacing(feature)
        if feature.id not in candidate.results:
            raise ValueError(candidate.blocked.get(feature.id, 'Face edit did not produce a valid solid.'))
        if candidate.blocked.keys() - self.graph.blocked.keys():
            raise ValueError('This face edit would block a downstream operation.')
        self.key, self.candidate = key, candidate
        return candidate

    def visible_mesh(self):
        if self.mesh is None:
            identity = self.feature.id
            result = self.candidate.results[identity]
            visible = [body for body, name in zip(result.solids(), self.candidate.body_names[identity], strict=True)
                       if name not in self.hidden]
            if not visible:
                raise ValueError('Select visible faces in the current view.')
            self.mesh = b123d_to_pro_mesh(cad.Part(visible), .025, .16)
        return self.mesh
