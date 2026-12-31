"""Compose occurrence filtering, existing Timeline groups and auxiliary swatches."""

from itertools import groupby

from PySide6 import QtCore

from UI.main.timeline_widget import (
    COMPONENT_NAMES_ROLE, COMPONENT_SWATCH_ROLE, ERROR_ROLE, FILTER_HIDDEN_ROLE, GROUP_ALERT_ROLE,
    GROUP_BOUNDARY_ROLE, GROUP_DIAGNOSTIC_ROLE, GROUP_NAME_ROLE, GROUP_RANGE_ROLE, GROUP_ROLE,
    GROUP_STATUS_ROLE, TIMELINE_BASE_TOOLTIP_ROLE, WARNING_ROLE, timeline_tooltip,
)
from UI.model.timeline_component_scope import Affiliation


def apply_timeline_view(widget, features, groups, scope, *, active=None, filter_inactive=False,
                        swatches=False, revealed=None, translate=lambda text: text):
    """Update view roles without moving, removing or re-numbering real history."""
    owner_by_feature = {key: group for group in groups for key in group['features']}
    suppressed = {feature.id: feature.suppressed for feature in features}
    rows = []
    for row in range(1, widget.count()):
        item = widget.item(row)
        key = item.data(QtCore.Qt.UserRole)
        if isinstance(key, str):
            rows.append((row, item, key, owner_by_feature.get(key)))
    protected = {key for _row, item, key, _group in rows if item.data(ERROR_ROLE) or item.data(WARNING_ROLE)}
    if revealed is not None:
        protected.add(revealed)
    allowed = scope.visible(active, protected=protected) if filter_inactive and active in scope.names else None
    blocked_by_filter = {key for _row, _item, key, _group in rows
                         if allowed is not None and key in scope.affiliations and key not in allowed}
    current = widget.currentRow()

    with QtCore.QSignalBlocker(widget):
        for _row, item, key, group in rows:
            item.setData(GROUP_ROLE, None)
            item.setData(GROUP_NAME_ROLE, None)
            item.setData(GROUP_STATUS_ROLE, None)
            item.setData(GROUP_BOUNDARY_ROLE, None)
            item.setData(GROUP_RANGE_ROLE, None)
            item.setData(GROUP_ALERT_ROLE, None)
            item.setData(GROUP_DIAGNOSTIC_ROLE, None)
            item.setData(FILTER_HIDDEN_ROLE, key in blocked_by_filter)
            item.setData(COMPONENT_SWATCH_ROLE, list(scope.swatches(key)) if swatches else None)
            item.setHidden(key in blocked_by_filter)
            item.setText(item.data(QtCore.Qt.UserRole + 1) or item.text())
            if item.data(TIMELINE_BASE_TOOLTIP_ROLE) is None:
                item.setData(TIMELINE_BASE_TOOLTIP_ROLE, item.toolTip())
            names = [scope.names[occ] for occ in scope.affiliations.get(key, Affiliation()).occurrences
                     if occ in scope.names]
            item.setData(COMPONENT_NAMES_ROLE, ', '.join(names) or None)
            item.setToolTip(timeline_tooltip(item, translate))
            if key in blocked_by_filter:
                item.setSelected(False)

        # A reordered group can have more than one canonical run. Never roll
        # through an unrelated gap just because its rows are filtered out.
        for group_key, run in groupby(rows, key=lambda record: id(record[3]) if record[3] else None):
            members = list(run)
            if group_key is None:
                continue
            group = members[0][3]
            visible = [record for record in members if record[2] not in blocked_by_filter]
            if not visible:
                continue
            first_row, header, _first_id, _group = visible[0]
            collapsed = group['collapsed']
            header.setData(GROUP_ROLE, 'collapsed' if collapsed else 'expanded')
            header.setData(GROUP_NAME_ROLE, group['name'])
            statuses = [suppressed[key] for _, _, key, _ in visible if key in suppressed]
            status = 'suppressed' if statuses and all(statuses) else 'mixed' if any(statuses) else 'active'
            header.setData(GROUP_STATUS_ROLE, status)
            header.setData(GROUP_BOUNDARY_ROLE, max(first_row, members[-1][0]))
            if len(members) == len(group['features']) and len(visible) == len(members):
                header.setData(GROUP_RANGE_ROLE, members[-1][0])
            header.setText(group['name'] if collapsed else f'{group["name"]} / {header.text()}')
            if collapsed:
                for _row, item, key, _ in visible[1:]:
                    item.setHidden(True)
                    item.setSelected(False)
                alert = ('error' if any(item.data(ERROR_ROLE) for _, item, _, _ in visible)
                         else 'warning' if any(item.data(WARNING_ROLE) for _, item, _, _ in visible) else None)
                header.setData(GROUP_ALERT_ROLE, alert)
                # The collapsed icon acts on the group. A double-click hint
                # for just its first feature would describe the wrong action.
                if alert:
                    role = ERROR_ROLE if alert == 'error' else WARNING_ROLE
                    issue = next(item for _, item, _, _ in visible if item.data(role))
                    header.setData(GROUP_DIAGNOSTIC_ROLE, issue.data(TIMELINE_BASE_TOOLTIP_ROLE))
                if swatches:
                    colors = list(dict.fromkeys(color for _, _, key, _ in visible for color in scope.swatches(key)))
                    header.setData(COMPONENT_SWATCH_ROLE, colors)
                participants = {occ for _, _, key, _ in visible
                                for occ in scope.affiliations.get(key, Affiliation()).occurrences if occ in scope.names}
                components = ', '.join(sorted(scope.names[occ] for occ in participants))
                header.setData(COMPONENT_NAMES_ROLE, components or None)
                header.setToolTip(timeline_tooltip(header, translate))
        if current >= 0 and widget.currentRow() != current:
            widget.setCurrentRow(current, QtCore.QItemSelectionModel.NoUpdate)
    widget.viewport().update()
