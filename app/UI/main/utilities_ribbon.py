"""Local Tools ribbon, sharing the Design workspace command implementations."""
import math

from PySide6 import QtWidgets

from UI.main.mesh_export import save_mesh_command
from UI.main.viewport_panel_visibility import edit_viewport_panels


def check_solid_geometry(part):
    """Report OCC validity and positive finite volume by model body index."""
    solids = tuple(part.solids()) if part is not None else ()
    issues = []
    for index, body in enumerate(solids, start=1):
        reasons = []
        if not body.is_valid:
            reasons.append('invalid boundary representation')
        volume = body.volume
        if not math.isfinite(volume) or volume <= 0.:
            reasons.append('no positive finite volume')
        if reasons:
            issues.append((index, tuple(reasons)))
    return len(solids), tuple(issues)


def check_model_geometry(owner):
    """Inspect the current solid result without rebuilding or changing it."""
    title = 'Check Model Geometry'
    try:
        count, issues = check_solid_geometry(owner.action_manager.current_part)
    except (ValueError, RuntimeError) as exc:
        QtWidgets.QMessageBox.warning(owner.window, title, f'The solid geometry could not be checked: {exc}')
        return
    if not count:
        message = 'Create or open a solid body first.'
    elif issues:
        details = '\n'.join(f'Body {index}: {", ".join(reasons)}' for index, reasons in issues[:20])
        remainder = f'\n…and {len(issues) - 20} more.' if len(issues) > 20 else ''
        message = f'{len(issues)} of {count} solid bodies have geometry issues:\n{details}{remainder}'
    else:
        message = f'Checked {count} solid bodies: all passed boundary and volume checks.'
    if count:
        message += '\n\nThis check does not detect interference between bodies. Use Interference for that.'
    display = QtWidgets.QMessageBox.warning if issues else QtWidgets.QMessageBox.information
    display(owner.window, title, message)


def populate_utilities_ribbon(owner, layout):
    """Build the utility panels using shared workspace callbacks."""
    owner.ribbon_group(layout, 'utilities_make', 'Make', [
        ('save_as_mesh', 'Save As Mesh…', lambda: save_mesh_command(owner)),
        ('utilities_printing', '3D Printing', owner.enter_printing_workspace),
    ], {'save_as_mesh'}, wide=('utilities_printing',))
    owner.ribbon_group(layout, 'utilities_inspect', 'Inspect', [
        ('inspect', 'Measure', owner.open_measure),
        ('interference', 'Interference', lambda: owner.inspect_solid_analysis('interference')),
        ('section_analysis', 'Section Analysis', lambda: owner.inspect_solid_analysis('section')),
        ('center_of_mass', 'Center of Mass', lambda: owner.inspect_solid_analysis('mass')),
        ('draft_analysis', 'Draft Analysis', lambda: owner.inspect_solid_analysis('draft')),
        ('zebra_analysis', 'Zebra Analysis', lambda: owner.inspect_solid_analysis('zebra')),
        ('environment_analysis', 'Environment Map Analysis', lambda: owner.inspect_solid_analysis('environment')),
        ('curvature_analysis', 'Curvature Map Analysis', lambda: owner.inspect_solid_analysis('curvature')),
        ('check_model_geometry', 'Check Model Geometry…', lambda: check_model_geometry(owner)),
        ('timeline_compute_time', 'Timeline Compute Time…', owner.show_timeline_compute_time),
    ], {'inspect', 'interference', 'section_analysis', 'check_model_geometry'},
        wide=('center_of_mass', 'draft_analysis', 'zebra_analysis', 'curvature_analysis',
              'environment_analysis', 'timeline_compute_time'))
    owner.ribbon_group(layout, 'utilities_select', 'Select', [
        ('clear_selection', 'Clear Selection', owner.action_manager.clear_scene_selection),
        ('invert_selection', 'Invert Selection', owner.invert_view_selection),
        ('selection_filters', 'Selection Filters', owner.edit_selection_filters),
    ], {'clear_selection'}, wide=('selection_filters', 'invert_selection'))
    owner.ribbon_group(layout, 'utilities_materials', 'Materials', [
        ('manage_materials', 'Manage Materials…', owner.manage_materials),
    ], {'manage_materials'})
    owner.ribbon_group(layout, 'utilities_workspace', 'Workspace', [
        ('viewport_panels', 'Viewport Panels…', lambda: edit_viewport_panels(owner)),
    ], {'viewport_panels'})
