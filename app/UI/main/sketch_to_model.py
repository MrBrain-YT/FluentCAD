"""Reviewed ribbon transitions from an active 2D sketch to native 3D tools."""
from collections import Counter

from UI.model.profiles import sketch_edges
from UI.model.sketch_projection_curves import projectable_sketch_curves,sketch_curve_name

# Only profile-consuming commands and independent primitive creation are
# eligible. Edit commands that require an existing body/face remain explicit
# Sketch Finish workflows; never trigger an incompatible command implicitly.
FINISH_SKETCH_COMMANDS={
    'solid':frozenset(('extrude','revolve','sweep','loft','pipe','coil','box','cylinder','sphere','cone','torus',
                       'rib','web','placed_primitive')),
    'surface':frozenset(('patch_surface','extrude_surface','revolve_surface','sweep_surface','arc_sweep_surface',
                         'loft_surface','ruled_surface_loft')),
    'sheet_metal':frozenset(('sheet_base_flange',)),
}


def can_finish_sketch_for(action):
    return action is not None and not action.property('sketchRibbonCommand') and action.property('toolKey') in         FINISH_SKETCH_COMMANDS.get(action.property('designWorkspace'),())


def unfinished_sketch_reason(manager):
    if (getattr(manager,'interaction_locked',False) or getattr(manager,'selecting_sketch_plane',False)
            or getattr(manager,'inline_spatial_session',None) is not None
            or getattr(manager,'sketch_modifier',None) is not None
            or getattr(manager,'history_drag_name',None) is not None):
        return 'Complete or cancel the active sketch edit before starting a 3D command.'
    tool=getattr(manager,'active_tool',None)
    if tool is not None and getattr(tool,'is_drawing',False):
        try:
            complete=bool(tool.points) if tool.type=='point' else bool(sketch_edges([tool],manager.active_normal))
        except (ValueError,RuntimeError,AttributeError):
            complete=False
        if not complete or not getattr(tool,'geometry_ready',True) or getattr(tool,'precision_invalid',False):
            return 'Finish placing the current sketch geometry before starting a 3D command.'
    return None


def capture_curve_selection(manager):
    graph,identity=manager.history_edit_graph,manager.history_edit_id
    if graph is None or identity is None or identity not in graph.results:
        return None,()
    sketch=graph.results[identity]
    entities=sketch.entities
    count=Counter(name for name,_ in projectable_sketch_curves(sketch))
    names=[]
    for index,segment in manager._history_segment_selection():
        if type(index) is not int or not 0<=index<len(entities):
            continue
        name=sketch_curve_name(entities[index],segment)
        if count[name]==1 and name not in names:
            names.append(name)
    return identity,tuple(names)


def restore_curve_selection(manager,identity,names):
    if not identity or not names or manager.parametric_graph is None:
        return ()
    sketch=manager.parametric_graph.results.get(identity)
    curves=projectable_sketch_curves(sketch)
    count=Counter(name for name,_ in curves)
    requested=set(names)
    restored=[]
    for actor,(source,index) in manager.sketch_curve_sources.items():
        if (source!=identity or not 0<=index<len(curves) or not actor.GetVisibility()):
            continue
        name=curves[index][0]
        if name in requested and count[name]==1 and actor not in manager.selected_scene_actors:
            manager._toggle_scene_actor(actor,render=False)
            restored.append(name)
    if restored:
        manager.plotter.render()
        manager.project_selection.changed()
    return tuple(restored)


def finish_for_model_command(owner,action):
    manager=owner.action_manager
    if not manager.sketch_editing:
        return True
    if not can_finish_sketch_for(action):
        return True
    if reason:=unfinished_sketch_reason(manager):
        translate=getattr(getattr(owner,'shell_language',None),'text',str)
        owner.report_status(translate(reason))
        return False
    identity,names=capture_curve_selection(manager)
    try:
        owner.disable_active_tool()
        manager.exit_sketch_mode()
    except (ValueError,RuntimeError) as error:
        # Keep the sketch editor open if rebuilding its downstream features
        # fails. The established repair dialog remains an explicit option.
        if not getattr(manager,'history_edit_id',None) or not owner.offer_reference_repair(error,finish_sketch=True):
            owner.report_status(str(error))
        return False
    if manager.sketch_editing:
        return False
    owner.leave_sketch_workspace()
    restore_curve_selection(manager,identity,names)
    return True


def include_model_catalog(owner,entries):
    """Expose compatible 3D commands in S while remaining in sketch context."""
    if not owner.action_manager.sketch_editing:
        return entries
    from UI.main.ribbon_group import RibbonGroup
    for workspace in FINISH_SKETCH_COMMANDS:
        tab=owner.tool_tabs_widgets.get(workspace)
        if tab is None or not owner.tool_tabs.isTabVisible(owner.tool_tabs.indexOf(tab)):
            continue
        for group in tab.findChildren(RibbonGroup):
            for key,action in group.commands.items():
                if can_finish_sketch_for(action):
                    entries.setdefault(key,action)
    return entries
