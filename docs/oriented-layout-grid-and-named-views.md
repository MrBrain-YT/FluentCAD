# Layout Grid planes and named display views

Open **Grid and Snaps → Grid Settings** in Design to change the plane of the
layout grid:

- **Standard XY Grid** keeps the legacy world XY grid.
- **Automatic by View** follows the working ground while orbiting. Near a
  cube face it switches to that face's plane. In a split viewport each camera
  chooses independently. The modeling up axis is respected.
- **XY, XZ, YZ** place the grid on an explicit origin plane.
- A named construction plane uses that plane's origin and local X/Y axes.
  Moving the plane updates the grid. Suppressing or removing it hides the grid
  instead of silently switching back to XY.

The grid meets each camera's actual visible frustum, including perspective
and split view extents. It is not model geometry and never enters model
picking, bounds fitting, DXF/export, or undoable geometry operations. A plane
outside the near/far clipping range or viewed edge-on may be hidden. Fixed
spacing retains its lattice while thinning dense lines when zooming out.
Preview temporarily shows the selected grid without changing project
settings. Cancel restores the original grid, and the sketch snap increment is
not modified.

In **Viewports → Active View: Layout Grid**, change the active pane's own
visibility, plane, or spacing. Other panes continue using the document grid or
their own settings. **Use Document Grid** clears that pane's override without
resetting its camera or display style. Overrides are preserved when reopening
the project or applying a saved four-pane display view.

**Save View with Display** is available from the Named Views menu and Browser.
In addition to the camera, it remembers the visual style, hybrid projection,
and document grid. If saved in the four-view layout, it also records the four
camera poses, active pane, independent styles and camera modes, and the
synchronization setting. Activating that named view restores those settings.
A view saved from a single pane does not rearrange an open four-pane layout.
Camera-only named views keep their existing behavior.

The Named Views manager can capture style and grid along with the camera.
Its **Preview** button previews only the saved camera, so browsing presets
doesn't change the display or pane layout. These presets don't change
geometry, visibility of individual bodies, appearance, or sketch snap.
Configured grid planes use project format 245, named display views use 246, and
per-pane grid overrides use 247.
Older saved views and the Standard XY Grid continue to open unchanged.
