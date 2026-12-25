"""Use the normal profile operation panel against an earlier timeline state."""
from dataclasses import replace

import build123d as cad

from UI.main.extrude_dialog import ExtrudeDialog, RevolveDialog
from UI.main.timeline_preview import TimelinePreview
from UI.model.ActionManager import ActionManager
from UI.model.component_multi_profile_extrude import (
    OWNED_EXTRUDE_PROFILES, check_owned_extrude_history_edit, owned_extrude_edit_recipe, owned_extrude_record,
)
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.feature_graph import sketch_profile_index
from UI.model.expressions import evaluate_expression
from UI.model.operation_geometry import affected_bodies, resolve_operation_geometry
from UI.model.sketch_projection_curves import projectable_sketch_curves
from UI.model.transforms import body_index_for_face


def _choose(combo, value):
    index = combo.findData(value)
    if index < 0 and isinstance(value, dict) and value.get('kind') == 'plane':
        combo.addItem('Saved plane', value)
        index = combo.count() - 1
    if index < 0:
        raise ValueError(f'The saved option {value} is unavailable.')
    combo.setCurrentIndex(index)


class ProfileOperationHistory(ActionManager):
    def __init__(self, manager, feature, *, hidden_body_ids=None, translate=None):
        super().__init__(manager.plotter)
        self.feature = feature
        self.translate = translate
        self.hidden_body_ids = hidden_body_ids
        self.original_graph = manager.parametric_graph
        self.opening_occurrence = manager.active_component_occurrence
        self.owned_profile_edit = feature.kind == 'extrude' and OWNED_EXTRUDE_PROFILES in feature.parameters
        if self.owned_profile_edit:
            record = owned_extrude_record(feature.parameters)
            if self.opening_occurrence not in (None, record['occurrence']):
                raise ValueError('Activate Root or the original owner before editing this Extrude.')
            if not check_owned_extrude_history_edit(self.original_graph, self.original_graph,
                                                    feature.id, self.opening_occurrence):
                raise ValueError('This independent component extrusion or its assignment is no longer editable.')
        self.parametric_graph = self.original_graph.before(feature.id)
        self.base_id = feature.parameters.get('base_id')
        self.current_part = self.parametric_graph.results.get(self.base_id)
        self.document_units = manager.document_units
        self.construction_planes = manager.construction_planes
        self.project_selection.surface_scene = manager.project_selection.surface_scene
        self.section_obscures_pick = manager.section_obscures_pick
        self.status_callback = manager.status_callback
        self.operation_history_preview = TimelinePreview(manager)
        self.actors = []
        try:
            self.operation_history_preview.show_solid(self.base_id, pickable=True)
            self.indices = self._load_profiles()
            self._refresh_profile_selection()
        except Exception:
            self.close()
            raise

    def profile_operation_base(self):
        return self.base_id

    def build_extrusion(self, *arguments, **options):
        if not self.owned_profile_edit:
            return super().build_extrusion(*arguments, **options)
        edited = owned_extrude_edit_recipe(self.feature, self.extrusion_feature(*arguments, **options))
        preview = self.parametric_graph.inserting(len(self.parametric_graph.features), [edited])
        if edited.id not in preview.results:
            raise ValueError(preview.blocked.get(edited.id, 'The independent component extrusion could not be rebuilt.'))
        return preview.results[edited.id]

    def _get_face_under_mouse(self, actor=None):
        if (actor := actor or self.operation_history_preview.actor) is None:
            return -1, None
        return super()._get_face_under_mouse(actor)

    def _add_profile(self, **profile):
        name = f'history_operation_profile_{len(self.profiles)}'
        actor = self.plotter.add_mesh(b123d_to_pro_mesh(profile['face']), name=name,
                                     color='#3498db', opacity=.45, reset_camera=False, render=False)
        self.actors.append(actor)
        self.profiles.append({'name': name, **profile})

    def _load_profiles(self):
        args = self.feature.parameters
        source_id = self.feature.input_id
        sketch = self.parametric_graph.results.get(source_id)
        if refs := args.get('profile_faces'):
            names = self.parametric_graph.body_names.get(self.base_id)
            chosen = [resolve_operation_geometry({'kind': 'face', 'reference': ref},
                                                  self.current_part, self.base_id, names)[0] for ref in refs]
            for index, face in enumerate(self.current_part.faces()):
                if face.geom_type.name == 'PLANE':
                    self._add_profile(face=face, face_index=index, temporary=True)
            self.selected_profile_indices = [i for i, profile in enumerate(self.profiles) if profile['face_index'] in chosen]
        else:
            for feature_id, result in self.parametric_graph.results.items():
                if isinstance(result, cad.Face):
                    self._add_profile(face=result, sketch_id=feature_id, profile_index=0, direct_face=True)
                for index, face in enumerate(getattr(result, 'profiles', ())):
                    self._add_profile(face=face, sketch_id=feature_id, profile_index=index)
                for index, (_, edge) in enumerate(projectable_sketch_curves(result)):
                    actor = self.draw_sketch_edge(edge, '#258399', 2)
                    self.actors.append(actor)
                    self.sketch_curve_sources[actor] = feature_id, index
            if not args.get('curves'):
                records = args.get('profiles', [args])
                if any('sketch_id' in record for record in records):
                    from UI.model.operation_geometry import multi_sketch_extrusion_profiles

                    chosen = multi_sketch_extrusion_profiles(records, source_id, self.parametric_graph.results)
                elif isinstance(sketch, cad.Face):
                    chosen = [(source_id, 0)]
                elif not hasattr(sketch, 'profiles'):
                    raise ValueError('The operation no longer has a sketch profile. Reselect the profile first.')
                else:
                    chosen = [(source_id, sketch_profile_index(sketch, record)) for record in records]
                indices_by_reference = {(profile.get('sketch_id'), profile['profile_index']): i
                                        for i, profile in enumerate(self.profiles)}
                self.selected_profile_indices = [indices_by_reference[reference] for reference in chosen]
        return tuple(self.selected_profile_indices)

    def _set_scope(self, dialog, refs):
        if dialog.affected is None or not refs:
            return
        body_ids = affected_bodies(refs, self.current_part, self.base_id,
                                  self.parametric_graph.body_names.get(self.base_id))
        for action in dialog.affected.menu().actions():
            action.setChecked(body_index_for_face(self.current_part, action.data()) in body_ids)

    def dialog(self, parent):
        args = self.feature.parameters
        variables = self.parametric_graph.values_for()
        if self.feature.kind == 'revolve':
            axis = args.get('axis_selection')
            self.coordinate_axis = None
            if axis is None and 'sketch_axis' not in args:
                self.coordinate_axis = {
                    'kind': 'coordinates',
                    'origin': [evaluate_expression(str(x), variables) for x in args.get('axis_origin', (0, 0, 0))],
                    'direction': [evaluate_expression(str(x), variables) for x in args.get('axis_direction', (0, 1, 0))],
                }
                axis = self.coordinate_axis
            dialog = RevolveDialog(self, self.indices, parent, axis=(axis, 'Saved axis') if axis else None,
                                   saved_component_scope=args.get('component_revolve_scope'), hidden_body_ids=self.hidden_body_ids,
                                   translate=self.translate)
            if not axis:
                _choose(dialog.axis, args.get('sketch_axis', 'horizontal'))
            dialog.project_axis.setChecked(args.get('project_axis', False))
            dialog.angle.load_parameter(args.get('angle', 360.), variables)
            if args.get('full_revolution') is True:
                _choose(dialog.direction, 'full')
            elif 'opposite_target' in args:
                _choose(dialog.direction, 'to_two_surfaces')
                _choose(dialog.limit_surface, args['target'])
                _choose(dialog.opposite_surface, args['opposite_target'])
                dialog.flip_limit.setChecked(args.get('reverse', False))
            elif target := args.get('target'):
                _choose(dialog.direction, 'to_surface' if target['kind']=='surface_shell' else 'to_' + target['kind'])
                if target['kind'] == 'plane':
                    _choose(dialog.limit_plane, target)
                elif target['kind'] in ('surface','surface_shell'):
                    _choose(dialog.limit_surface,target)
                else:
                    dialog.limit_selection = target
                    dialog.pick_limit.setText('Saved limit · Change')
                dialog.flip_limit.setChecked(args.get('reverse', False))
            elif args.get('second_angle') is not None:
                _choose(dialog.direction, 'two')
                dialog.second_angle.load_parameter(args['second_angle'], variables)
        else:
            dialog = ExtrudeDialog(self, self.indices, parent, curves=args.get('curves', ()),
                                   tangent_chain=args.get('thin_tangent_chain'), hidden_body_ids=self.hidden_body_ids,
                                   saved_cut_scope=args.get('extrude_cut_targets'),
                                   saved_intersect_scope=args.get('extrude_intersect_targets'), editing=True,
                                   directional_all=args.get('directional_all', False),
                                   saved_wall=args.get('wall', 'symmetric') if 'thickness' in args else None,
                                   saved_component_target=args.get('component_extrude_target'),
                                   lock_profiles=self.owned_profile_edit)
            for name in dialog.parameter_fields:
                if args.get(name) is not None:
                    getattr(dialog, name).load_parameter(args[name], variables)
            _choose(dialog.extent, args.get('extent', 'distance'))
            if args.get('second_extent') or args.get('second_distance') is not None:
                _choose(dialog.direction, 'two')
                _choose(dialog.second_extent, args.get('second_extent', 'distance'))
            elif args.get('symmetric'):
                _choose(dialog.direction, 'symmetric')
                _choose(dialog.measurement, args.get('distance_measurement', 'half'))
            if target := args.get('target'):
                _choose(dialog.target, target['kind'])
                if target['kind'] == 'plane':
                    _choose(dialog.target_plane, target)
                else:
                    dialog.target_selection, dialog.target_label = target, 'Saved target'
                    dialog._update_target_button()
            if start := args.get('start'):
                _choose(dialog.start, start['kind'])
                if start['kind'] == 'plane':
                    _choose(dialog.start_plane, start)
                else:
                    dialog.start_selection = start
                    dialog.start_label = 'Saved face'
            elif args.get('start_offset_mode') or args.get('offset', 0):
                _choose(dialog.start, 'offset')
            if target := args.get('second_target'):
                _choose(dialog.second_target, target['kind'])
                if target['kind'] == 'plane':
                    _choose(dialog.second_plane, target)
                else:
                    dialog.second_selection = target
                    dialog.second_label = 'Saved target'
            _choose(dialog.target_extend, args.get('target_extend', 'to_target'))
            _choose(dialog.second_target_extend, args.get('second_target_extend', 'to_target'))
            dialog.reverse.setChecked(args.get('reverse', False))
            dialog.thin.setChecked(bool(args.get('thickness')))
            if 'thickness' in args:
                _choose(dialog.wall, args.get('wall', 'symmetric'))
        _choose(dialog.operation, args.get('operation', 'new_body'))
        if self.owned_profile_edit:
            for control in (dialog.profile_input, dialog.operation, dialog.thin, dialog.extent, dialog.second_extent):
                control.setEnabled(False)
            for option in ('face', 'plane'):
                index = dialog.start.findData(option)
                if index >= 0:
                    dialog.start.removeItem(index)
            label = 'The saved profiles stay selected; only extrusion dimensions can change.'
            dialog.profile_input.setToolTip(self.translate(label) if self.translate else label)
        self._set_scope(dialog, args.get('affected'))
        dialog.setWindowTitle(f'Edit {dialog.windowTitle()}')
        dialog.history_operation = self
        dialog.finished.connect(self.close)
        if not dialog.flush_preview():
            dialog.update_preview()
        return dialog

    def rebuild_with(self, dialog):
        if self.feature.kind == 'extrude':
            edited = self.extrusion_feature(*dialog.extrusion_arguments(), **dialog.feature_options())
            if self.owned_profile_edit:
                edited = owned_extrude_edit_recipe(self.feature, edited)
        else:
            edited = self.revolution_feature(dialog.profile_selection(), dialog.current_axis(), dialog.effective_angle(),
                                             dialog.operation.currentData(), **dialog.feature_options())
            if self.coordinate_axis is not None and dialog.current_axis() == self.coordinate_axis:
                edited.parameters.pop('axis_selection')
                for field in ('axis_origin', 'axis_direction'):
                    if field in self.feature.parameters:
                        edited.parameters[field] = self.feature.parameters[field]
        replacement = self.original_graph.replacing(
            replace(self.feature, parameters=edited.parameters, input_id=edited.input_id))
        if self.owned_profile_edit and not check_owned_extrude_history_edit(
                self.original_graph, replacement, self.feature.id, self.opening_occurrence):
            raise ValueError('This independent component extrusion or its assignment is no longer editable.')
        return replacement

    def close(self, *_):
        for actor in self.actors:
            self.plotter.remove_actor(actor, render=False)
        self.actors.clear()
        self.operation_history_preview.close()
