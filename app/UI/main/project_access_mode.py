"""Snapshot the desktop's project file mode for commands that own dialogs."""
from typing import NamedTuple


class ProjectAccessMode(NamedTuple):
    panel: object
    epoch: int
    offline: tuple | None

    def workspace(self, owner):
        if self.offline is None or project_access(owner) != self:
            raise ValueError('The offline project folder changed. Open the project again.')
        workspace = self.panel.offline_folder()
        if project_access(owner) != self:
            raise ValueError('The offline project folder changed. Open the project again.')
        return workspace


def project_access(owner):
    panel = getattr(owner, 'data_panel', None)
    offline = panel.offline_context() if getattr(panel, 'project_offline', False) is True else None
    return ProjectAccessMode(panel, getattr(panel, 'workspace_epoch', 0), offline)
