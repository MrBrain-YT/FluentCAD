"""Reject local association edits that would silently harm downstream features."""


def dependent_profile_selections(graph, sketch_id):
    """Cover both explicit profile keys and the old implicit profile zero."""
    from UI.model.feature_graph import feature_dependencies

    for dependent in graph.features:
        if sketch_id not in feature_dependencies(dependent):
            continue
        args = dependent.parameters
        if dependent.kind == 'loft':
            selections = (item for item in args.get('sections', ()) if item.get('sketch_id') == sketch_id)
        elif dependent.kind == 'emboss' and 'native_emboss' in args:
            selections = (item for item in args['native_emboss']['profiles'] if item.get('sketch_id') == sketch_id)
        elif dependent.kind == 'emboss' or dependent.kind == 'extrude' and any(
                'sketch_id' in item for item in args.get('profiles', ())):
            selections = (item for item in args.get('profiles', ()) if item.get('sketch_id') == sketch_id)
        elif (dependent.input_id == sketch_id and dependent.kind in ('extrude', 'revolve', 'sweep')
              and not any(field in args for field in ('curves', 'profile_faces'))):
            selections = args.get('profiles', [args])
        else:
            continue
        yield from ((dependent, selection) for selection in selections)


def unsafe_profile_selection(before, after, selection):
    key = selection.get('profile_key')
    if isinstance(key, str):
        return before.profile_keys.count(key) != 1 or after.profile_keys.count(key) != 1
    index = selection.get('profile_index', 0)
    return (type(index) is not int or not 0 <= index < min(len(before.profile_keys), len(after.profile_keys))
            or before.profile_keys[index] is None or before.profile_keys[index] != after.profile_keys[index])


def require_sketch_association_edit(graph, candidate, sketch_id, operation):
    if (candidate.blocked.keys() - graph.blocked.keys()
            or any(issues.keys() - graph.link_issues.get(key, {}).keys()
                   for key, issues in candidate.link_issues.items())):
        raise ValueError(f'{operation} would leave a dependent feature or projected link unresolved.')

    before, after = graph.results[sketch_id], candidate.results[sketch_id]
    for dependent, selection in dependent_profile_selections(graph, sketch_id):
        if unsafe_profile_selection(before, after, selection):
            raise ValueError(f'{operation} would replace or remove a profile required by downstream feature “{dependent.name}”.')
