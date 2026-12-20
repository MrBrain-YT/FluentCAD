"""Section editor, saved Browser analyses, and current model scene integration."""
import build123d as cad
import numpy as np
import pyvista as pv
from PySide6 import QtWidgets
from vtkmodules.util.numpy_support import vtk_to_numpy
from vtkmodules.vtkRenderingCore import vtkCellPicker

from UI.main.section_dialog import SectionDialog
from UI.main.section_handle import section_handles
from UI.main.section_visual import SectionBody, SectionVisual
from UI.model.section_analysis import SectionBook, SectionPlane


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
        self._topology = None
        self._pieces = ()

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
        return self.book.serialize() if self.book.entries else None

    def restore(self, data):
        self.close_handles()
        cleared = self.visual.clear(render=False)
        self._surface = self._topology = None
        self._pieces = ()
        self.book = SectionBook.load(data)
        self.browser.set_section_analyses(self.book)
        self.refresh(force=cleared)

    def install(self, book):
        self.book = book
        self.browser.set_section_analyses(book)
        self.refresh()
        if (documents := getattr(self.owner, 'documents', None)) is not None:
            documents.refresh()

    @staticmethod
    def _planar_face(part, index):
        if index < 0:
            return None
        faces = part.faces()
        if index >= len(faces) or faces[index].geom_type != cad.GeomType.PLANE:
            return None
        return SectionPlane.from_cad(cad.Plane(faces[index])), f'Face {index + 1}'

    def _browser_plane(self, key):
        kind, identity = key
        if kind == 'origin':
            return SectionPlane.principal(identity), identity
        if kind == 'datum' and self.manager.parametric_graph is not None:
            plane = self.manager.parametric_graph.results.get(identity)
            if isinstance(plane, cad.Plane):
                label = next((feature.name for feature in self.manager.parametric_graph.features
                              if feature.id == identity), 'Construction plane')
                return SectionPlane.from_cad(plane), label
        if kind == 'construction':
            plane = self.manager._look_at_plane(key)
            if plane is not None:
                return SectionPlane.from_cad(cad.Plane(plane.center, z_dir=plane.normal)), 'Construction plane'
        return None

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
                               translate=translate, measurement_source=self.measurement_source)
        self.editor, self.preview = dialog, None
        dialog.preview_changed.connect(self.preview_cut)

        def finish(result):
            self.close_handles()
            self.editor, self.preview = None, None
            if result == QtWidgets.QDialog.Accepted and dialog.accepted_cut is not None:
                plane, parameters = dialog.accepted_cut
                try:
                    if entry is None:
                        label = translate('Section') if translate is not None else 'Section'
                        self.install(self.book.add(plane, parameters, label))
                    else:
                        self.install(self.book.editing(entry.identity, plane=plane, settings=parameters)
                                     .set_visible(entry.identity))
                except ValueError as exc:
                    self.owner.report_status(str(exc))
            self.refresh()

        self.owner.show_scene_operation(dialog, 'Section Analysis')
        dialog.finished.connect(finish)
        dialog.flush_preview()
        self.owner.plotter.setFocus()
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
        identity = id(part), ids, tuple(labels), cut.origin, cut.normal
        # Preserve the count even for over-limit input so the explicit
        # measurement can report a useful error instead of silently omitting bodies.
        entries = tuple((index, label, solids[index]) for index, label in zip(ids, labels, strict=True))
        return identity, entries, cut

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
        return None if entry is None else (entry.plane, entry.settings)

    def toggle(self, identity, visible=None):
        if self.book.find(identity) is not None and self.owner._direct_model_allowed():
            show = self.book.active != identity if visible is None else visible
            self.install(self.book.set_visible(identity, show))
            return True
        self.browser.set_section_analyses(self.book)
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
        changed = self._surface is None or source.GetAddressAsString('') != self._surface.GetAddressAsString('')
        if changed or topology is not self._topology:
            self._surface, self._topology = source, topology
            mesh = pv.wrap(source)
            faces = mesh.cell_data.get('face_id')
            pieces = []
            if faces is not None:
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
                        pieces.append((int(index), piece))
            self._pieces = tuple(pieces)
        colors = (getattr(self.browser, '_presented_material_colors', {}) |
                  getattr(self.browser, '_rendered_body_colors', {}) |
                  getattr(self.browser, '_presented_component_colors', {}))
        return tuple(SectionBody(index, mesh, colors.get(index)) for index, mesh in self._pieces)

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
