"""Lifecycle, scoped picks and persistent Browser data for Draft and Zebra."""
import build123d as cad
from PySide6 import QtWidgets
from vtkmodules.vtkRenderingCore import vtkCellPicker

from UI.main.surface_dialog import SurfaceDialog
from UI.main.comb_overlay import CombOverlay
from UI.main.surface_overlay import SurfaceOverlay
from UI.model.body_visibility import resolve_solid_body_reference, solid_body_reference
from UI.model.comb_references import make_comb_reference
from UI.model.measure_selection import MeasureSelection
from UI.model.surface_analysis import KINDS, NAMES, CombSettings, SurfaceBook


class SurfaceController:
    def __init__(self, owner):
        self.owner = owner
        self.plotter = self.manager.plotter or owner.plotter
        self.overlay = SurfaceOverlay(self.plotter)
        self.comb_overlay = CombOverlay(self.plotter)
        self.book = SurfaceBook()
        self.editor = None
        self.preview = None
        self.bodies = self.lineage = ()
        self._source = self._graph = self.selection = None
        self._resolved = {}
        self._statuses = None
        self.picker = vtkCellPicker()
        self.picker.SetTolerance(.004)
        self.picker.PickFromListOn()
        self.browser.body_visibility_changed.connect(self.refresh)

    @property
    def manager(self):
        return self.owner.action_manager

    @property
    def browser(self):
        return self.owner.model_browser

    def text(self, value):
        translate = getattr(getattr(self.owner, 'shell_language', None), 'text', None)
        return translate(value) if translate else value

    def snapshot(self):
        return self.book.serialize() if self.book.entries else None

    def restore(self, raw):
        if self.editor is not None:
            self.editor.reject()
        self.overlay.clear()
        self.comb_overlay.reset()
        self._source = self._graph = self.selection = None
        self.bodies = self.lineage = ()
        self.install(SurfaceBook.load(raw), notify=False)

    def install(self, book, *, notify=True):
        self.book = book
        self._resolved.clear()
        self._statuses = None
        self.refresh()
        if notify and (documents := getattr(self.owner, 'documents', None)) is not None:
            documents.refresh()

    def update_source(self):
        part, graph = self.manager.current_part, self.manager.parametric_graph
        if self._source is part and self._graph is graph:
            return
        self._source, self._graph = part, graph
        self.bodies = tuple(part.solids()) if part is not None else ()
        self.lineage = graph.body_names.get(graph.latest_solid_id, ()) if graph and graph.latest_solid is part else ()
        if len(self.lineage) != len(self.bodies):
            self.lineage = ()
        self.selection = MeasureSelection(self.manager) if part is not None else None
        self._resolved.clear()

    def references(self, body_ids, mode=None):
        if mode == 'comb':
            if len(body_ids) > 64:
                raise ValueError('Select at most 64 edges.')
            return tuple(make_comb_reference(self._source, edge, self.lineage) for edge in sorted(body_ids))
        refs = []
        for index in sorted(body_ids):
            ref = solid_body_reference(self.bodies, self.lineage, index)
            if resolve_solid_body_reference(ref, self.bodies, self.lineage) != index:
                raise ValueError('A selected body is missing or ambiguous.')
            refs.append(ref)
        return tuple(refs)

    def _active(self):
        if self.editor is not None:
            return self.preview
        operation = getattr(self.owner, 'active_operation_dialog', None)
        manager = self.manager
        if (manager.sketch_editing or manager.selecting_sketch_plane or manager.pending_sketch
                or getattr(self.owner, 'timeline_preview', None) is not None
                or manager.interaction_locked and not getattr(operation, 'measure_read_only', False)):
            return None
        if (entry := self.book.find(self.book.active)) is None:
            return None
        indices = self._resolved.get(entry.identity)
        return None if indices is None else (entry.settings, indices)

    def refresh(self, *, render=True):
        statuses = {}
        if self.book.entries or self.editor is not None:
            self.update_source()
            for entry in self.book.entries:
                if entry.identity not in self._resolved:
                    try:
                        self._resolved[entry.identity] = frozenset(entry.resolve(self.bodies, self.lineage, self._source))
                    except ValueError:
                        self._resolved[entry.identity] = None
                if self._resolved[entry.identity] is None:
                    statuses[entry.identity] = self.text('Saved bodies cannot be resolved. Edit to reselect them.')
        if statuses != self._statuses:
            self._statuses = statuses
            self.browser.set_surface_analyses(self.book, statuses)
        active = self._active()
        section = getattr(self.owner, 'section_analysis', None)
        plane = section.visual.plane if section is not None and section.visual.mappers else None
        if active is not None and self.selection is not None:
            settings, selected = active
            if isinstance(settings, CombSettings):
                changed = self.overlay.clear()
                targets = self.selection.edge_targets(sorted(selected))
                shown = frozenset(target.identity for target in targets)
                changed = self.comb_overlay.update(self._source, shown, settings, section_plane=plane) or changed
            else:
                changed = self.comb_overlay.clear()
                selected = self.selection.visible_body_ids().intersection(selected)
                main = self.plotter.actors.get('main_part')
                changed = self.overlay.update(main, self.browser.body_topology(), selected, settings,
                                              section_plane=plane, source=self._source) or changed
        else:
            changed = self.overlay.clear()
            changed = self.comb_overlay.clear() or changed
        if changed and render:
            self.plotter.render()

    def direction_for_browser_key(self, key):
        kind, identity = key
        graph = self.manager.parametric_graph
        name = self.manager.project_plane_names().get(key)
        actor = self.plotter.actors.get(name)
        if actor is None or not actor.GetVisibility():
            return None
        if kind == 'datum' and graph is not None and isinstance((result := graph.results.get(identity)), cad.Axis):
            return tuple(result.direction), 'Construction axis'
        if plane := self.manager._look_at_plane(key):
            return plane.normal, 'Construction plane'
        return None

    def direction_at_pointer(self):
        manager, plotter = self.manager, self.plotter
        renderer = plotter.renderer
        point = plotter.iren.get_event_position()
        if not renderer.IsInViewport(*point):
            return None
        main = plotter.actors.get('main_part')
        directions = {}
        for key, name in manager.project_plane_names().items():
            actor = plotter.actors.get(name)
            if actor is not None and actor.GetPickable() and (direction := self.direction_for_browser_key(key)):
                directions[actor] = direction
        picker = self.picker
        picker.InitializePickList()
        for actor in (*directions, main):
            if actor is not None and actor.GetVisibility() and actor.GetPickable():
                picker.AddPickList(actor)
        if not picker.Pick(*point, 0., renderer):
            return None
        actor = picker.GetActor()
        if actor in directions:
            return directions[actor]
        if actor is None or actor != main or manager.current_part is None:
            return None
        obscured = getattr(manager, 'section_obscures_pick', None)
        if obscured and obscured(renderer, point, picker.GetPickPosition()):
            return None
        ids = main.GetMapper().GetInputDataObject(0, 0).GetCellData().GetArray('face_id')
        cell = picker.GetCellId()
        if ids is None or not 0 <= cell < ids.GetNumberOfTuples():
            return None
        face_id = ids.GetValue(cell)
        manager._cache_body_topology()
        if not 0 <= face_id < len(manager._body_faces):
            return None
        edge_id = manager._edge_on_face(face_id, straight_only=True, tolerance=8.)
        if edge_id is not None:
            edge = manager._body_edges[edge_id]
            return tuple(edge.tangent_at(0.5)), self.text('Edge {number}').format(number=edge_id + 1)
        face = manager._body_faces[face_id]
        if face.geom_type == cad.GeomType.PLANE:
            return tuple(face.normal_at()), self.text('Face {number}').format(number=face_id + 1)
        return None

    def open(self, mode, identity=None):
        if mode not in KINDS:
            return False
        if not self.owner._direct_model_allowed() or self.manager.current_part is None:
            self.owner.report_status(self.text('Open a solid model and finish the active operation first.'))
            return False
        self.update_source()
        if not self.bodies:
            self.owner.report_status(self.text('Select at least one solid body.'))
            return False
        entry = self.book.find(identity) if identity is not None else None
        if identity is not None and (entry is None or entry.kind != mode):
            return False
        if getattr(self.manager, 'viewport_navigation_mode', None):
            self.owner.set_navigation_mode(None)
        dialog = self.editor = SurfaceDialog(self, mode, entry, self.text)
        self.preview = None
        self.owner.show_scene_operation(dialog, NAMES[mode])

        def finish(result):
            self.editor = self.preview = None
            if result == QtWidgets.QDialog.Accepted and dialog.saved_targets:
                refs, settings = dialog.saved_targets
                try:
                    book = (self.book.add(mode, refs, settings, self.text(NAMES[mode])) if entry is None
                            else self.book.edit(identity, targets=refs, settings=settings).show(identity, False))
                    if mode == 'environment':
                        book = book.show(book.entries[-1].identity if identity is None else identity)
                    self.install(book)
                except ValueError as exc:
                    self.owner.report_status(self.text(str(exc)))
                else:
                    self.owner.report_status(self.text('Analysis saved and visible.' if mode == 'environment' else
                                                            'Analysis saved. Show it from the Analysis folder.'))
                    return
            # Cancel discards the preview and restores an analysis only if
            # it was already displayed before opening the editor.
            self.refresh()

        dialog.finished.connect(finish)
        dialog.activate()
        self.owner.plotter.setFocus()
        return True

    def edit(self, identity):
        entry = self.book.find(identity)
        return self.open(entry.kind, identity) if entry is not None else False

    def toggle(self, identity, visible=None):
        if self.book.find(identity) is not None and self.owner._direct_model_allowed():
            visible = self.book.active != identity if visible is None else visible
            self.install(self.book.show(identity, visible))
            return True
        self.browser.set_surface_analyses(self.book, self._statuses or {})
        return False

    def rename(self, identity):
        entry = self.book.find(identity)
        if entry is None or not self.owner._direct_model_allowed():
            return False
        value, accepted = QtWidgets.QInputDialog.getText(self.owner.window, self.text('Rename Analysis'),
                                                         self.text('Name:'), text=entry.name)
        if accepted:
            try:
                self.install(self.book.edit(identity, name=value))
                return True
            except ValueError as exc:
                self.owner.report_status(self.text(str(exc)))
        return False

    def remove(self, identity):
        if self.book.find(identity) is not None and self.owner._direct_model_allowed():
            self.install(self.book.remove(identity))
            return True
        return False
