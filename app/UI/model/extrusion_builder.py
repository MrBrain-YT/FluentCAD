"""Exact extrusion and profile selection shared by the UI and CAD worker."""
import build123d as cad_core
import numpy as np

from UI.model.feature_graph import Feature
from UI.model.operation_geometry import extrusion_target
from UI.model.solid_operations import build_extrusion


class ExtrusionBuilder:
    """Consumes profiles and document geometry, independent of any Qt viewport."""

    def profile_operation_base(self):
        return self.parametric_graph.latest_solid_id if self.parametric_graph is not None else None

    def extrusion_profile_normal(self, index):
        profile = self.profiles[index]
        if profile.get('temporary') or profile.get('direct_face'):
            return np.array(tuple(profile['face'].normal_at()))
        graph = self.parametric_graph
        sketch = graph.results.get(profile.get('sketch_id')) if graph is not None else None
        return np.array(tuple(sketch.plane.z_dir)) if sketch is not None else self.active_normal

    def build_extrusion(self, index, amount, operation="new_body", offset=0.0,
                        taper=0.0, symmetric=False, second_distance=None, extent="distance", target=None, reverse=False,
                        **options):
        from UI.model.operation_geometry import affected_bodies, thin_sketch_chains
        from UI.model.component_extrude_scope import COMPONENT_EXTRUDE_TARGET,component_target_index,validate_component_extrude_options
        scope=options.pop(COMPONENT_EXTRUDE_TARGET,None)
        active=getattr(self,'active_component_occurrence',None)
        if active is not None and operation!='new_body' and (not isinstance(scope,dict) or scope.get('occurrence')!=active):
            raise ValueError('Choose one reviewed owned body for a component Extrude boolean.')
        if operation == 'new_component':
            if self.parametric_graph is None or self.active_component_occurrence is not None:
                raise ValueError('Activate Root in a parametric design to create an extruded component.')
            operation = 'new_body'
        indices = (index,) if isinstance(index, int) else index
        graph = self.parametric_graph
        curves = options.pop('curves', None)
        tangent_chain = options.pop('thin_tangent_chain', None)
        if tangent_chain is not None and not curves:
            raise ValueError('Tangent Chain needs one or more thin sketch curves.')
        if curves and graph is not None:
            profiles, normal = thin_sketch_chains(curves, curves[0][0], graph.results,
                                                 tangent_chain=tangent_chain, wall=options.get('wall'))
        else:
            if not indices or any(not 0 <= i < len(self.profiles) for i in indices):
                raise ValueError("Select a closed profile or thin sketch chain.")
            records = [self.profiles[i] for i in indices]
            if graph is not None and len({record.get('sketch_id') for record in records}) != 1:
                self._multi_sketch_extrusion_selections(records)
            profiles, normal = [record['face'] for record in records], self.extrusion_profile_normal(indices[0])
        if active is not None and operation == 'new_body' and not curves and len(indices) > 1:
            from UI.model.component_graph import active_component_creation
            from UI.model.component_multi_profile_extrude import owned_extrude_profile_keys
            from UI.model.component_sketch_scope import read_sketch_scope

            owner = active_component_creation(graph, active) if graph is not None else None
            source_id = records[0].get('sketch_id')
            source = graph.feature_step(source_id) if graph is not None and source_id is not None else None
            if (owner is None or source is None or source.kind != 'planar_sketch'
                    or read_sketch_scope(source.parameters) != (owner[0], active)
                    or any(row.get('temporary') or row.get('direct_face') or row.get('sketch_id') != source_id
                           for row in records)):
                raise ValueError('Choose named closed profiles of one component sketch.')
            sketch = graph.results[source_id]
            selectors = [self.profile_selection_parameters(sketch, row['profile_index'], row.get('pick_point'))
                         for row in records]
            owned_extrude_profile_keys({**options, 'operation': operation, 'extent': extent, 'profiles': selectors,
                                        'target': target})
            options['separate_profiles'] = True
        base_id = self.profile_operation_base()
        names, results = (graph.body_names.get(base_id), graph.results) if graph else (None, None)
        if scope is not None:
            validate_component_extrude_options({'operation':operation,'extent':extent,**options,
                                                 'curves':curves,'profile_faces':any(item.get('temporary') for item in records) if not curves else False})
            options['component_scope_index']=component_target_index(graph,scope,names,self.current_part,
                                                                   [item.get('sketch_id') for item in records])
        limit = (extrusion_target(target, self.current_part, base_id, names, results,
                                  extend=options.get('target_extend', 'to_target')) if extent == 'to_object' else None)
        if options.get('start'):
            options['start'] = extrusion_target(options['start'], self.current_part, base_id, names, results)
        if options.get('second_target'):
            options['second_target'] = extrusion_target(
                options['second_target'], self.current_part, base_id, names, results,
                extend=options.get('second_target_extend', 'to_target'))
        if options.get('affected') is not None:
            options['affected'] = affected_bodies(options['affected'], self.current_part, base_id, names)
        for boolean in ('cut', 'intersect'):
            if scope_ids := options.pop(f'{boolean}_scope_body_ids', None):
                from UI.model.extrude_cut_scope import cut_target_indices

                options[f'{boolean}_scope'] = cut_target_indices(scope_ids, names, self.current_part, operation=boolean)
        capture = options.get('capture_cut_scope', False) or options.get('capture_intersect_scope', False)
        result = build_extrusion(profiles, normal, amount, operation, self.current_part, offset, taper, symmetric,
                               second_distance, extent, limit, reverse, **options)
        if capture:
            shape, touched = result
            return shape, tuple(names[index] for index in touched)
        return result

    def extrusion_feature(self, index, distance, operation='new_body', offset=0.0,
                          taper=0.0, symmetric=False, second_distance=None, extent='distance', target=None,
                          reverse=False, *, expressions=None, **options):
        args = {'distance':float(distance), 'operation':operation, 'offset':float(offset),
                'taper':float(taper), 'symmetric':bool(symmetric),
                'second_distance':float(second_distance) if second_distance is not None else None, 'extent':extent}
        if extent == 'to_object':
            args['target'] = target
        if extent == 'to_object' or options.get('second_extent') or options.get('directional_all'):
            args['reverse'] = bool(reverse)
        args.update(options)
        args.update(expressions or {})
        if curves := args.get('curves'):
            graph = self.parametric_graph
            if (base_id := self.profile_operation_base()) is not None:
                args['base_id'] = base_id
            return Feature.create('Extrude', 'extrude', args, curves[0][0])
        indices = (index,) if isinstance(index, int) else index
        if self.parametric_graph is not None and indices and all(0 <= i < len(self.profiles) for i in indices):
            records = [self.profiles[i] for i in indices]
            if len({record.get('sketch_id') for record in records}) > 1:
                args['profiles'] = self._multi_sketch_extrusion_selections(records)
                if (base_id := self.profile_operation_base()) is not None:
                    args['base_id'] = base_id
                return Feature.create('Extrude', 'extrude', args, args['profiles'][0]['sketch_id'])
        return self._profile_feature(index, 'Extrude', 'extrude', args)

    def _multi_sketch_extrusion_selections(self, records):
        from UI.model.operation_geometry import MULTI_EXTRUDE_MAX_PROFILES

        if len(records) > MULTI_EXTRUDE_MAX_PROFILES:
            raise ValueError('Select at most 128 profiles for a multi-sketch Extrude.')
        selections, identities = [], set()
        for profile in records:
            identity = profile.get('sketch_id')
            sketch = self.parametric_graph.results.get(identity)
            if sketch is None or not hasattr(sketch, 'profiles') or profile.get('temporary'):
                raise ValueError('Multi-sketch Extrude needs closed sketch profiles, not model faces.')
            index = profile['profile_index']
            if (identity, index) in identities:
                raise ValueError('The same profile was selected more than once.')
            identities.add((identity, index))
            selections.append({'sketch_id': identity, **self.profile_selection_parameters(
                sketch, index, profile.get('pick_point'))})
        return selections

    def _profile_feature(self, index, name, kind, args):
        indices = (index,) if isinstance(index, int) else index
        if self.parametric_graph is None or not indices or any(not 0 <= i < len(self.profiles) for i in indices):
            raise ValueError('Select a parametric sketch profile.')
        profiles = [self.profiles[i] for i in indices]
        base_id = self.profile_operation_base()
        if all(profile.get('temporary') for profile in profiles):
            input_id = base_id
            args['profile_faces'] = [
                self.operation_geometry_selection('face', profile['face_index'],
                                                  anchor=profile.get('pick_point'))['reference'] for profile in profiles
            ]
        else:
            input_id = profiles[0].get('sketch_id')
            sketch = self.parametric_graph.results.get(input_id)
            if sketch is None:
                raise ValueError('The selected profile is not part of a parametric sketch.')
            if any(profile.get('sketch_id') != input_id for profile in profiles):
                raise ValueError('Select profiles from the same sketch.')
            if not isinstance(sketch, cad_core.Face):
                if kind == 'extrude':
                    args['along_sketch_normal'] = True
                selections = [self.profile_selection_parameters(sketch, profile['profile_index'], profile.get('pick_point'))
                              for profile in profiles]
                if len(selections) == 1:
                    args.update(selections[0])
                else:
                    args['profiles'] = selections
        if base_id: args['base_id'] = base_id
        return Feature.create(name, kind, args, input_id)

    @staticmethod
    def profile_selection_parameters(sketch, index, anchor=None):
        from UI.model.feature_graph import sketch_profile_witness
        key = sketch.profile_keys[index]
        if key is not None:
            selection = {'profile_index': index, 'profile_count': len(sketch.profiles), 'profile_key': key}
            witness = sketch_profile_witness(sketch, index, anchor)
            if witness is not None:
                selection['profile_witness'] = witness
            return selection
        if len(sketch.profiles) > 1:
            raise ValueError('The selected profile cannot be identified unambiguously after rebuild.')
        return {'profile_index': index, 'profile_count': len(sketch.profiles)}
