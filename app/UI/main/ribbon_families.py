"""Variants shared by ribbon panels, keyed by stable command IDs."""

# Intersect these with the commands in each panel. For example, Plastic
# has a single fillet tool, while Solid offers two. Panel-specific families
# (Sketch creation and the full Solid pattern list) take precedence.
_VARIANTS = {
    'Pattern': ('rectangular_pattern', 'circular_pattern'),
    'Offset': ('offset', 'offset_copy'),
    'Sweep': ('sweep', 'linear_solid_sweep', 'sweep_surface', 'arc_sweep_surface'),
    'Loft': ('loft_surface', 'ruled_surface_loft'),
    'Fillet': ('fillet_selected', 'fillet_all'),
    'Chamfer': ('chamfer_selected', 'chamfer_all'),
    'Offset Face': ('offset_face', 'offset_face_sets'),
    'Split': ('split_face', 'split_body', 'split_body_planes', 'split_body_mixed'),
    'Scale': ('scale', 'scale_referenced'),
    'Mirror': ('mirror', 'component_mirror', 'entity_mirror'),
    'Joint Origin': ('joint_origin', 'joint_origin_between_faces', 'joint_origin_edge_intersection',
                     'joint_origin_circle_center', 'joint_origin_face_center'),
    'Joint': ('rigid_joint_aligned', 'rigid_joint_as_built', 'revolute_joint_circle',
              'slider_joint_axis', 'cylindrical_joint_axis', 'pin_slot_joint_orthogonal',
              'planar_joint_face', 'ball_joint_center'),
    'Plane': ('plane', 'plane_three_points', 'plane_two_edges', 'plane_perpendicular',
              'plane_along_path', 'plane_midplane', 'plane_angle', 'plane_tangent'),
    'Axis': ('axis_two_points', 'axis_two_planes', 'axis_normal_through_point', 'axis_geometry'),
    'Point': ('datum_point', 'point_edge_plane', 'point_center', 'point_three_planes', 'point_two_edges',
              'point_extended_edges', 'point_extended_arc', 'point_along_path'),
    'Measure': ('inspect', 'inspect_face', 'inspect_model', 'inspect_edges'),
    'Surface analysis': ('draft_analysis', 'zebra_analysis', 'environment_analysis',
                         'curvature_analysis', 'comb_analysis', 'isocurve_analysis'),
    'Insert Derive': ('derive_solid', 'derive_sketch', 'derive_parameter_pin'),
    'Select by': ('select_by_boundary', 'seed_boundary', 'select_by_name', 'select_by_size'),
    'Selection sets': ('save_selection_set', 'manage_selection_sets'),
    'Flange': ('sheet_base_flange', 'sheet_edge_flange'),
    'Bend': ('sheet_line_bend', 'sheet_parallel_bends', 'sheet_position_bends'),
    'Relief': ('sheet_corner_relief', 'sheet_perimeter_relief'),
    'Form Box': ('form_box', 'form_shared_box'),
    'Local form edits': ('form_local_lattice', 'form_local_rows', 'form_local_tensor_basis'),
    'Form bridge': ('form_bridge', 'form_bridge_chain'),
    'Form mosaic': ('form_mosaic', 'form_mosaic_joint'),
    'T junction': ('form_t_junction', 'form_t_junction_joint'),
    'Patch': ('patch_surface', 'patch_boundary', 'patch_spatial_boundary', 'surface_rail_patch',
              'surface_point_patch', 'surface_two_point_patch'),
    'Stitch': ('surface_stitch_shell', 'surface_stitch_planar', 'surface_stitch_tolerant',
               'surface_stitch_capped', 'surface_stitch_convex', 'surface_stitch_closed',
               'surface_stitch_manifold', 'surface_stitch_cavity', 'surface_stitch_independent'),
    'Copy form surfaces': ('surface_copy_form_charts', 'surface_copy_form_shell'),
    'Trim': ('surface_trim', 'surface_trim_parametric', 'surface_trim_solid', 'surface_split_trim'),
    'Untrim': ('surface_untrim', 'surface_untrim_native', 'surface_untrim_circular', 'surface_restore_trim'),
    'Extend': ('surface_extend', 'surface_extend_parametric', 'surface_extend_opposite',
               'surface_extend_cylinder', 'surface_extend_sphere', 'surface_extend_torus'),
    'Offset Surface': ('offset_surface', 'offset_surface_review', 'offset_spherical_surface',
                       'offset_toroidal_surface', 'offset_conical_surface', 'offset_cylindrical_surface'),
    'Thicken': ('surface_thicken', 'thicken_surface_review'),
    'Mesh section': ('mesh_section_sketch', 'mesh_section_stack'),
    'Face groups': ('mesh_display_groups', 'mesh_inspect_groups', 'mesh_generate_face_groups',
                    'mesh_combine_face_groups', 'mesh_split_face_group', 'mesh_extract_face_groups',
                    'mesh_remove_face_groups', 'mesh_clear_face_groups'),
    'Repair mesh': ('mesh_repair_ribbon', 'mesh_batch_repair'),
    'Planar face group': ('mesh_optimize_planar_group', 'mesh_refine_planar_group', 'mesh_reduce_planar_group'),
    'Smooth mesh': ('mesh_smooth', 'mesh_smooth_faces'),
    'Erase and fill': ('mesh_erase_fill_faces', 'mesh_erase_fill_group'),
    'Convert mesh': ('mesh_convert_faceted', 'mesh_convert_faceted_surface', 'mesh_convert_prismatic',
                     'mesh_reconstruct_batch'),
    'Export mesh': ('mesh_export_obj', 'mesh_export_native_stl', 'mesh_export_native_3mf'),
}

_BY_KEY = {key: title for title, keys in _VARIANTS.items() for key in keys}


def command_families(commands, families):
    """Keep the original action order in the caption, More and button menus."""
    explicit = {key: title for title, keys in families for key in keys}
    grouped = {}
    for key, action in commands.items():
        title = explicit.get(key) or action.property('commandFamily') or _BY_KEY.get(key)
        if title:
            grouped.setdefault(title, []).append(action)
    result = {}
    for title, rows in grouped.items():
        if len(rows) == 1:
            rows[0].setProperty('commandFamily', None)
            continue
        result[title] = rows
        for action in rows:
            action.setProperty('commandFamily', title)
    return result


def sketch_button_variants(families):
    """Dimension and projection commands still support independent custom pins."""
    variants = {}
    for title, rows in families.items():
        if title not in ('Dimension', 'Project / Include'):
            keys = tuple(a.property('toolKey') for a in rows)
            variants.update(dict.fromkeys(keys, keys))
    return variants


def distinct_buttons(keys, variants):
    """Represent each figure at the position of its first saved variant."""
    first = {}
    for key in keys:
        first.setdefault(variants.get(key, (key,)), key)
    return list(first.values())
