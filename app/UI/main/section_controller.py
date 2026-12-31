"""Section editor, saved Browser analyses, and current model scene integration."""
from dataclasses import replace
from types import SimpleNamespace

import build123d as cad
import numpy as np
import pyvista as pv
from PySide6 import QtWidgets
from vtkmodules.util.numpy_support import vtk_to_numpy
from vtkmodules.vtkRenderingCore import vtkCellPicker

from UI.main.section_dialog import SectionDialog
from UI.main.section_handle import section_handles
from UI.main.section_visual import SectionBody, SectionVisual
from UI.model.section_analysis import SectionBook, SectionPlane, SectionSupport
from UI.model.section_support_geometry import capture_section_face, resolve_section_support
from UI.model.section_sketch_copy import prepare_section_sketch_copy


class SectionController:
    def __init__(self, owner):
        self.owner = owner
        self.visual = SectionVisual(owner.action_manager.plotter or owner.plotter)
        self.book = SectionBook()
        self.editor = None
        self.preview = None
        self.handles = None
        self.pick = vtkCellPicker()
        self.pick.SetTolerance(.004)
        self.pick.PickFromListOn()
        self._surface = None
        self._surface_stamp = None
        self._topology = None
        self._pieces = ()
        self._hidden = frozenset()
        self._last_resolved = {}
        self._section_statuses = {}
        self._resolution_model = None
        self._resolution_cache = {}

    @property
    def manager(self):
        return self.owner.action_manager

    @property
    def plotter(self):
        return self.visual.plotter

    @property
    def browser(self):
        return self.owner.model_browser

    def snapshot(self):
        if not self.book.entries:
            return None
        book = self.book
        for entry in self.book.entries:
            if entry.support is not None:
                plane = self._resolve_entry(entry) or self._last_resolved.get(entry.identity)
                if plane is not None:
                    book = book.editing(entry.identity, plane=plane)
        return book.serialize()

    def _resolve(self, support):
        part, graph = self.manager.current_part, self.manager.parametric_graph
        # A graph replacement (including history Undo/Redo) invalidates all
        # per-model results. Exact face witness resolution is independent of
        # rendered visibility and does not repeat on every UI repaint.
        model = self._resolution_model
        if model is None or model[0] is not part or model[1] is not graph:
            self._resolution_model = part, graph
            self._resolution_cache.clear()
        if support not in self._resolution_cache:
            index = (self.browser.face_appearance_index()
                     if support.kind == 'face' and part is not None else None)
            found = resolve_section_support(support, graph, index)
            if len(self._resolution_cache) >= 128:
                self._resolution_cache.clear()
            self._resolution_cache[support] = found
        return self._resolution_cache[support]

    def _resolve_entry(self, entry):
        if entry.support is None:
            return entry.plane
        plane = self._resolve(entry.support)
        if plane is not None:
            self._last_resolved[entry.identity] = plane
        return plane

    def _refresh_browser(self, *, force=False):
        statuses = {}
        for entry in self.book.entries:
            if entry.support is not None and self._resolve_entry(entry) is None:
                statuses[entry.identity] = self._text('Section support is missing. Relink it or use its saved plane.')
        if force or statuses != self._section_statuses:
            self._section_statuses = statuses
            self.browser.set_section_analyses(self.book, statuses)

    def _text(self, value):
        translate = getattr(getattr(self.owner, 'shell_language', None), 'text', None)
        return translate(value) if translate is not None else value

    def restore(self, data):
        self.close_handles()
        cleared = self.visual.clear(render=False)
        self._surface = self._topology = None
        self._pieces = ()
        self.book = SectionBook.load(data)
        self._last_resolved.clear()
        self._resolution_model = None
        self._resolution_cache.clear()
        self._refresh_browser(force=True)
        self.refresh(force=cleared)

    def install(self, book):
        previous = self.book
        self.book = book
        for identity in tuple(self._last_resolved):
            entry = book.find(identity)
            if entry is None or entry.support != previous.find(identity).support:
                self._last_resolved.pop(identity)
        self._refresh_browser(force=True)
        self.refresh()
        if (documents := getattr(self.owner, 'documents', None)) is not None:
            documents.refresh()

    def _planar_face(self, part, index):
        if index < 0:
            return None
        faces = part.faces()
        if index >= len(faces) or faces[index].geom_type != cad.GeomType.PLANE:
            return None
        plane = SectionPlane.from_cad(cad.Plane(faces[index]))
        support = capture_section_face(self.browser.face_appearance_index(), index, plane)
        if support is not None:
            resolved = self._resolve(support)
            if resolved is None:
                support = None
            else:
                plane = resolved
        return plane, self._text('Face {number}').format(number=index + 1), support

    def _browser_plane(self, key):
        kind, identity = key
        if kind == 'origin':
            return SectionPlane.principal(identity), identity
        if kind == 'datum' and self.manager.parametric_graph is not None:
            plane = self.manager.parametric_graph.results.get(identity)
            if isinstance(plane, cad.Plane):
                label = next((feature.name for feature in self.manager.parametric_graph.features
                              if feature.id == identity), 'Construction plane')
                return SectionPlane.from_cad(plane), label, SectionSupport('datum', identity)
        if kind == 'construction':
            plane = self.manager._look_at_plane(key)
            if plane is not None:
                return SectionPlane.from_cad(cad.Plane(plane.center, z_dir=plane.normal)), 'Construction plane'
        return None

    def _construction_choices(self):
        graph = self.manager.parametric_graph
        if graph is None:
            return ()
        return tuple((feature.id, feature.name) for feature in graph.features
                     if isinstance(graph.results.get(feature.id), cad.Plane))

    def preselected(self):
        faces = self.manager.selected_face_ids
        if len(faces) == 1 and self.manager.current_part is not None:
            visible = self.plotter.actors.get('main_part')
            if visible is not None and visible.GetVisibility():
                index, = faces
                ids = visible.GetMapper().GetInput().GetCellData().GetArray('face_id')
                if ids is not None and np.any(vtk_to_numpy(ids) == index):
                    picked = self._planar_face(self.manager.current_part, index)
                    if picked is not None:
                        return picked
        if self.manager.project_selection is not None:
            keys = self.manager.project_selection.keys()
            if len(keys) == 1:
                return self._browser_plane(next(iter(keys)))
        return None

    def pointer_target(self):
        manager, plotter = self.manager, self.plotter
        renderer = plotter.renderer
        point = plotter.iren.get_event_position()
        body = plotter.actors.get('main_part')
        names = manager.project_plane_names()
        plane_actors = {actor: key for key, name in names.items()
                        if (actor := plotter.actors.get(name)) is not None
                        and actor.GetVisibility() and actor.GetPickable() and self._browser_plane(key) is not None}
        picker = self.pick
        picker.InitializePickList()
        for actor in (*plane_actors, body):
            if actor is not None and actor.GetVisibility() and actor.GetPickable():
                picker.AddPickList(actor)
        if not renderer.IsInViewport(*point) or not picker.Pick(*point, 0., renderer):
            return None
        selected = picker.GetActor()
        if selected in plane_actors:
            return self._browser_plane(plane_actors[selected])
        if selected != body or manager.current_part is None:
            return None
        face_ids = body.GetMapper().GetInput().GetCellData().GetArray('face_id')
        cell = picker.GetCellId()
        if face_ids is not None and 0 <= cell < face_ids.GetNumberOfTuples():
            return self._planar_face(manager.current_part, face_ids.GetValue(cell))
        return None

    def open(self, identity=None):
        if not self.owner._direct_model_allowed() or self.manager.current_part is None:
            self.owner.report_status('Open a solid model and finish the active operation before using Section Analysis.')
            return False
        entry = self.book.find(identity) if identity is not None else None
        if identity is not None and entry is None:
            return False
        translate = getattr(getattr(self.owner, 'shell_language', None), 'text', None)
        dialog = SectionDialog(self.owner, self.pointer_target, self.owner.window,
                               entry=entry, preselected=self.preselected() if entry is None else None,
                               translate=translate, measurement_source=self.measurement_source,
                               resolve_support=self._resolve, station_source=self.station_source,
                               construction_choices=self._construction_choices,
                               last_plane=self._last_resolved.get(identity),
                               sketch_copy=SimpleNamespace(available=self.can_copy_sketch,
                                                           prepare=self.prepare_sketch, apply=self.apply_sketch))
        self.editor, self.preview = dialog, None
        dialog.preview_changed.connect(self.preview_cut)
        bar = self.owner.window.statusBar() if isinstance(self.owner.window, QtWidgets.QMainWindow) else None
        if bar is not None:
            dialog.instruction_changed.connect(bar.showMessage)
            bar.showMessage(dialog.message.text())

        def finish(result):
            if bar is not None and bar.currentMessage() == dialog.message.text():
                bar.clearMessage()
            self.close_handles()
            self.editor, self.preview = None, None
            if result == QtWidgets.QDialog.Accepted and dialog.accepted_cut is not None:
                plane, parameters = dialog.accepted_cut
                support = dialog.accepted_support
                if support is not None and (live := self._resolve(support)) != plane:
                    self.owner.report_status(self._text('Section support changed. Reopen the analysis and try again.'))
                    self.refresh()
                    return
                try:
                    if entry is None:
                        label = translate('Section') if translate is not None else 'Section'
                        self.install(self.book.add(plane, parameters, label, support=support))
                    else:
                        self.install(self.book.editing(entry.identity, plane=plane, settings=parameters, support=support)
                                     .set_visible(entry.identity))
                except ValueError as exc:
                    self.owner.report_status(str(exc))
            self.refresh()

        self.owner.show_scene_operation(dialog, 'Section Analysis')
        dialog.finished.connect(finish)
        dialog.flush_preview()
        self.owner.plotter.setFocus()
        return True

    def can_copy_sketch(self):
        return (self.editor is not None and self.manager.parametric_graph is not None
                and self.manager.active_component_occurrence is None)

    def prepare_sketch(self, contours, *, combined, body):
        if not self.can_copy_sketch():
            raise ValueError('Activate the root component to create a section sketch.')
        return prepare_section_sketch_copy(self.manager.parametric_graph, contours, combined=combined, body=body,
                                           name=self._text('Section Sketch'), plane_name=self._text('Section Sketch Plane'))

    def apply_sketch(self, prepared):
        if not self.can_copy_sketch() or prepared.graph.latest_solid is not self.manager.current_part:
            self.owner.report_status(self._text('The model changed. No section sketch was created.'))
            return False
        current = self.manager.parametric_graph
        # The candidate only appends two features to the exact reviewed
        # graph. A metadata edit may leave the same native solid instance.
        if prepared.base is not current:
            self.owner.report_status(self._text('The model changed. No section sketch was created.'))
            return False
        editor = self.editor
        editor.reject()
        if (self.manager.parametric_graph is not current or
                not self.owner._direct_model_allowed() or self.manager.active_component_occurrence is not None):
            self.owner.report_status(self._text('The model changed. No section sketch was created.'))
            return False
        try:
            self.manager.install_parametric_graph(prepared.graph, preserve_camera=True)
            self.manager.show_parametric_profiles(prepared.sketch_id, append=True)
        except (ValueError, RuntimeError) as error:
            self.owner.report_status(self._text(str(error)))
            return False
        self.owner.report_status(self._text('Section sketch added. The original solid stayed unchanged.'))
        return True

    def measurement_source(self):
        editor = self.editor
        part = self.manager.current_part
        building = getattr(self.owner, 'active_operation_dialog', None)
        if editor is None or building is not editor or editor.selecting_plane or editor.plane is None or part is None:
            return None
        main = self.plotter.actors.get('main_part')
        if main is None or not main.GetVisibility():
            return None
        solids = list(part.solids())
        ids = tuple(index for index in range(len(solids)) if index not in self.browser.hidden_bodies)
        if not ids:
            return None
        # Represent the requested geometric plane without Flip or hatch
        # presentation flags; changing those must not invalidate a result.
        cut = editor.parameters().orient(editor.plane)
        labels = []
        text = getattr(getattr(self.owner, 'shell_language', None), 'text', lambda value: value)
        for index in ids:
            item = self.browser.object_rows.get(('body', index))
            labels.append(item.text(0) if item is not None else text('Body {number}').format(number=index + 1))
        identity = id(part), ids, tuple(labels), cut.origin, cut.normal, cut.x_axis, cut.y_axis
        # Preserve the count even for over-limit input so the explicit
        # measurement can report a useful error instead of silently omitting bodies.
        entries = tuple((index, label, solids[index]) for index, label in zip(ids, labels, strict=True))
        return identity, entries, cut

    def station_source(self):
        current = self.measurement_source()
        if current is None or self.editor.bounds is None:
            return None
        key, entries, _ = current
        # The station interval is relative to the zero-offset, tilted cut.
        # Display Flip/Hatch and the current station offset do not change it.
        cut = replace(self.editor.parameters(), offset=0.).orient(self.editor.plane)
        bounds = self.editor.bounds
        extent = (bounds.min.X, bounds.max.X, bounds.min.Y, bounds.max.Y, bounds.min.Z, bounds.max.Z)
        identity = (*key[:3], cut.origin, cut.normal, cut.x_axis, cut.y_axis)
        return identity, entries, cut, cut.offset_bounds(extent)

    def close_handles(self):
        if self.handles is not None:
            self.handles.close()
            self.handles = None

    def preview_cut(self, plane, settings):
        self.preview = None if plane is None else (plane, settings)
        if self.preview is None:
            self.close_handles()
            self.refresh()
            return
        if self.handles is None and self.editor is not None:
            try:
                self.handles = section_handles(self.editor)
            except (ValueError, RuntimeError) as exc:
                self.owner.report_status(str(exc))
        if self.handles is not None:
            self.handles.sync(render=False)
        self.refresh(render=False)
        self.plotter.render()

    def _current(self):
        if self.editor is not None:
            return self.preview
        manager = self.manager
        if (manager.sketch_editing or manager.selecting_sketch_plane or manager.pending_sketch
                or getattr(self.owner, 'timeline_preview', None) is not None):
            return None
        operation = getattr(self.owner, 'active_operation_dialog', None)
        if manager.interaction_locked and not getattr(operation, 'measure_read_only', False):
            return None
        entry = self.book.visible
        plane = self._resolve_entry(entry) if entry is not None else None
        return None if plane is None else (plane, entry.settings)

    def toggle(self, identity, visible=None):
        if self.book.find(identity) is not None and self.owner._direct_model_allowed():
            show = self.book.active != identity if visible is None else visible
            self.install(self.book.set_visible(identity, show))
            return True
        self._refresh_browser(force=True)
        return False

    def rename(self, identity):
        entry = self.book.find(identity)
        if entry is None or not self.owner._direct_model_allowed():
            return False
        text, accepted = QtWidgets.QInputDialog.getText(self.owner.window, 'Rename Section', 'Name:', text=entry.name)
        if not accepted:
            return False
        try:
            self.install(self.book.editing(identity, name=text))
            return True
        except ValueError as exc:
            self.owner.report_status(str(exc))
            return False

    def remove(self, identity):
        if self.book.find(identity) is not None and self.owner._direct_model_allowed():
            self.install(self.book.remove(identity))
            return True
        return False

    def _visible_bodies(self, main):
        source = main.GetMapper().GetInput()
        if source is None or self.manager.current_part is None:
            return ()
        topology = self.browser.body_topology()
        hidden = frozenset(self.browser.hidden_bodies)
        changed = self._surface is None or source.GetAddressAsString('') != self._surface.GetAddressAsString('')
        # A remesh can replace the cells or restore face IDs in place.
        stamp = source.GetMTime()
        if changed or stamp != self._surface_stamp or topology is not self._topology or self._hidden != hidden:
            self._surface, self._topology = source, topology
            self._surface_stamp = stamp
            self._hidden = hidden
            mesh = pv.wrap(source)
            faces = mesh.cell_data.get('face_id')
            solids = tuple(self.manager.current_part.solids())
            pieces = []
            if len(solids) == 1 and not hidden and mesh.n_cells:
                # A single solid needs no face-ID grouping. Some intermediate
                # display meshes have no face_id array during a rebuild.
                pieces.append((0, mesh, solids[0]))
            elif faces is None and mesh.n_cells:
                # The combined mesh cannot be assigned to any one body.
                # Intersect only visible native solids until the IDs return.
                pieces.extend((i, None, solid) for i, solid in enumerate(solids) if i not in hidden)
            elif faces is not None:
                # The Browser has already removed all cells belonging to
                # hidden bodies. Split only the remaining indexed surface.
                faces = np.asarray(faces, dtype=np.intp)
                indices = np.flatnonzero((faces >= 0) & (faces < len(topology.owners)))
                by_cell = topology.owners[faces[indices]]
                groups = set(by_cell) - {-1}
                for face_id in np.unique(faces[indices[by_cell == -1]]):
                    groups.update(topology.shared.get(face_id, ()))
                groups.difference_update(self.browser.hidden_bodies)
                for index in sorted(groups):
                    cells = indices[by_cell == index]
                    if topology.shared:
                        shared = [face for face, owners in topology.shared.items() if index in owners]
                        cells = np.union1d(cells, np.flatnonzero(np.isin(faces, shared)))
                    if len(cells):
                        piece = (mesh if len(cells) == mesh.n_cells else
                                 mesh.extract_cells(cells).extract_surface(algorithm='dataset_surface'))
                        solid = solids[index] if 0 <= index < len(solids) else None
                        pieces.append((int(index), piece, solid))
            self._pieces = tuple(pieces)
        colors = (getattr(self.browser, '_presented_material_colors', {}) |
                  getattr(self.browser, '_rendered_body_colors', {}) |
                  getattr(self.browser, '_presented_component_colors', {}))
        return tuple(SectionBody(index, mesh, colors.get(index), solid) for index, mesh, solid in self._pieces)

    def _overlays(self):
        controls = self.owner.view_controls
        return (controls.edge_overlay, *controls.secondary_overlays.values())

    def _linework(self):
        controls = self.owner.view_controls
        overlays = self._overlays()
        for actor in self.manager.shared_selection_geometry().values():
            yield actor.GetMapper()
        for overlay in overlays:
            yield overlay.line_mapper
            yield overlay.silhouette_mapper
        scene = controls.viewport_scene
        if scene is not None:
            for pane in scene.secondary.values():
                if (actor := pane.mirror.actor('main_part')) is not None:
                    yield actor.GetMapper()

    def refresh(self, *, render=True, force=False):
        self._refresh_browser()
        if self.editor is not None and self.editor.measurement is not None:
            self.editor.measurement.source_changed()
        actors = getattr(self.plotter, 'actors', None)
        current = self._current() if actors is not None else None
        main = actors.get('main_part') if current is not None else None
        changed = force
        if main is None or not main.GetVisibility():
            for overlay in self._overlays():
                changed = overlay.set_section_plane(None) or changed
            changed = self.visual.clear(render=False) or changed
        else:
            plane, settings = current
            for overlay in self._overlays():
                changed = overlay.set_section_plane(self.visual.plane) or changed
            changed = self.visual.refresh(main, self._visible_bodies(main), settings.orient(plane), settings,
                                          extra_mappers=tuple(self._linework()), render=False) or changed
        if changed:
            if (surface := getattr(self.owner, 'surface_analysis', None)) is not None:
                surface.refresh(render=False)
            if (mass := getattr(self.owner, 'mass_analysis', None)) is not None:
                mass.refresh(render=False)
        if render and changed and actors is not None:
            self.plotter.render()
