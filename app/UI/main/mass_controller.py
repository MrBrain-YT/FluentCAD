"""Center of Mass lifecycle, document persistence and exact Measure points."""
from PySide6 import QtWidgets

from UI.main.mass_dialog import MassDialog
from UI.main.mass_markers import MassMarkers
from UI.model.mass_analysis import MassBook, MassCache
from UI.model.measure_selection import MeasureSelection


class MassController:
    def __init__(self, owner):
        self.owner = owner
        self.book = MassBook()
        self.editor = None
        self.preview = None
        self.cache = MassCache()
        self.selection = None
        self.bodies = ()
        self.lineage = ()
        self._source = self._graph = None
        self._results = {}
        self._rows = None
        self._plotter = self.manager.plotter or owner.plotter
        self.markers = MassMarkers(self._plotter, self.renderers, self.device_scale)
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

    def device_scale(self):
        method = getattr(self._plotter, 'devicePixelRatioF', None)
        return method() if method is not None else 1.

    def renderers(self):
        primary = self._plotter.renderer
        scene = getattr(self.owner.view_controls, 'viewport_scene', None)
        return (primary,) if scene is None else (primary, *(pane.renderer for pane in scene.secondary.values()))

    def snapshot(self):
        return self.book.serialize() if self.book.entries else None

    def restore(self, data):
        if self.editor is not None:
            self.editor.reject()
        self.preview = None
        self._source = self._graph = None
        self.bodies = self.lineage = ()
        self.selection = None
        self._results.clear()
        self.cache.transition(())
        self.install(MassBook.load(data), notify=False)

    def install(self, book, *, notify=True):
        self.book = book
        self._results.clear()
        self._rows = None
        self.refresh()
        if notify and (documents := getattr(self.owner, 'documents', None)) is not None:
            documents.refresh()

    def update_source(self):
        manager = self.manager
        part, graph = manager.current_part, manager.parametric_graph
        if self._source is part and self._graph is graph:
            return
        self._source, self._graph = part, graph
        self.selection = MeasureSelection(manager) if part is not None else None
        self.bodies = tuple(part.solids()) if part is not None else ()
        self.lineage = graph.body_names.get(graph.latest_solid_id, ()) if graph and graph.latest_solid is part else ()
        if len(self.lineage) != len(self.bodies):
            self.lineage = ()
        self.cache.transition(self.bodies)
        self._results.clear()

    def allowed(self):
        manager = self.manager
        if (manager.sketch_editing or manager.selecting_sketch_plane or manager.pending_sketch
                or getattr(self.owner, 'timeline_preview', None) is not None):
            return False
        operation = getattr(self.owner, 'active_operation_dialog', None)
        return not manager.interaction_locked or operation is self.editor or getattr(operation, 'measure_read_only', False)

    def refresh(self, *, render=True):
        points, statuses = {}, {}
        if self.book.entries or self.editor is not None:
            self.update_source()
            allowed = self.allowed()
            visible = self.selection.visible_body_ids() if self.selection is not None and allowed else set()
            editing = getattr(self, '_edited_id', None) if self.editor is not None else None
            for entry in self.book.entries:
                if entry.identity not in self._results:
                    try:
                        indices = entry.resolve(self.bodies, self.lineage)
                        data = self.cache.evaluate(entry, self.bodies, self.lineage, indices=indices)
                        self._results[entry.identity] = frozenset(indices), data, ''
                    except ValueError:
                        self._results[entry.identity] = (
                            frozenset(), None, 'Saved bodies cannot be resolved. Edit to reselect them.')
                indices, data, status = self._results[entry.identity]
                if status:
                    statuses[entry.identity] = self.text(status)
                elif allowed and entry.visible and not indices <= visible:
                    statuses[entry.identity] = self.text('The marker is hidden because at least one selected body is hidden.')
                elif entry.visible and entry.identity != editing and allowed:
                    points[entry.identity] = (data.center_mm, False)
            if self.editor is not None and self.preview is not None and allowed:
                points['__preview__'] = (self.preview, True)
        sections = getattr(self.owner, 'section_analysis', None)
        if sections is not None and sections.visual.mappers:
            plane = sections.visual.plane
            points = {identity: (center, preview) for identity, (center, preview) in points.items()
                      if plane.EvaluateFunction(center) >= -1.e-7}
        if self._rows != statuses:
            self._rows = statuses
            self.browser.set_mass_analyses(self.book, statuses)
        if self.markers.assign(points) and render:
            self._plotter.render()

    def pick(self):
        plotter = self._plotter
        if not self.allowed() or not self.markers.points:
            return None
        return self.markers.pick(plotter.renderer, *plotter.iren.get_event_position())

    def open(self, identity=None):
        if not self.owner._direct_model_allowed() or self.manager.current_part is None:
            self.owner.report_status(self.text('Open a solid model and finish the active operation before using Center of Mass.'))
            return False
        self.update_source()
        if not self.bodies:
            self.owner.report_status(self.text('Center of Mass requires at least one closed solid body.'))
            return False
        entry = self.book.find(identity) if identity is not None else None
        if identity is not None and entry is None:
            return False
        if getattr(self.manager, 'viewport_navigation_mode', None):
            self.owner.set_navigation_mode(None)
        dialog = self.editor = MassDialog(self, entry, self.text)
        self._edited_id = identity
        self.preview = None
        self.owner.show_scene_operation(dialog, 'Center of Mass')

        def finish(result):
            self.editor = self.preview = self._edited_id = None
            if result == QtWidgets.QDialog.Accepted and dialog.accepted_targets is not None:
                try:
                    book = (self.book.add(dialog.accepted_targets, label=self.text('Center of Mass')) if entry is None
                            else self.book.edit(identity, targets=dialog.accepted_targets, visible=True))
                    self.install(book)
                except ValueError as exc:
                    self.owner.report_status(str(exc))
            self.refresh()

        dialog.finished.connect(finish)
        dialog.activate()
        self.owner.plotter.setFocus()
        return True

    def toggle(self, identity, visible=None):
        entry = self.book.find(identity)
        if entry is None or not self.owner._direct_model_allowed():
            self.browser.set_mass_analyses(self.book, self._rows or {})
            return False
        self.install(self.book.edit(identity, visible=not entry.visible if visible is None else visible))
        return True

    def rename(self, identity):
        entry = self.book.find(identity)
        if entry is None or not self.owner._direct_model_allowed():
            return False
        value, accepted = QtWidgets.QInputDialog.getText(self.owner.window, self.text('Rename Center of Mass'), self.text('Name:'), text=entry.name)
        if accepted:
            try:
                self.install(self.book.edit(identity, name=value))
                return True
            except ValueError as exc:
                self.owner.report_status(str(exc))
        return False

    def remove(self, identity):
        if self.book.find(identity) is not None and self.owner._direct_model_allowed():
            self.install(self.book.remove(identity))
            return True
        return False
