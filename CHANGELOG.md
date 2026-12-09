# Changelog

## Unreleased

- Reworked Inspect → Interference for body selection in the viewport or Browser, explicit compute, actual overlap and optional coincident faces, sortable groups, copyable results and zoom to result.
- Interference avoids comparing distant bodies in OCC; scan progress, cancellation and diagnostics keep incomplete checks distinct from a clean result.

- Added command-first Section Analysis with an on-canvas distance arrow and rotation rings, hatch and color controls, and saved Analysis entries in the Browser.
- Live sections reuse existing CAD tessellation instead of repeatedly rebuilding solids; saved cuts are view settings, not modeling steps.

- Added Inspect → Measure (I) for exact distances, angles, arc centers and body dimensions, with two selection slots, live viewport annotations and copyable values in two unit systems.
- Measuring works across the four CAD views and never creates a history entry or edits the model.

## v0.3.0

### Parametric Modeling and Workspace Tools

add:

- Context menus and mouse gestures in the 3D viewport, command search with favorites, and a toolbar that adapts to narrow windows.
- Document tabs with independent Undo and Redo history, saved views, selection sets, and recovery of unfinished parametric sketches.
- Operation panels with live previews, material difference highlighting, and editable timeline features.
- Timeline groups, drag-and-drop reordering, and a parameter table with named sketch measurements.
- A sketch palette, centerlines, 3D sketch dimensions and constraints, and editable keyboard shortcuts.
- Combine, Split Body, multi-tool Split Face, feature patterns, construction geometry, section and interference analysis, and DXF sketch import and export.
- Multi-profile Revolve, Extrude with taper from an inclined start, Sweep with a guide surface, and Loft with a centerline and G1/G2 end conditions.
- Parting-line Draft, threaded holes with depth to a selected face, and metric thread tolerance classes.

fix:

- Keep geometry references through compatible edits and allow ambiguous references to be replaced in the scene.
- Preserve compatible sketch constraints and placement when editing geometry and dimensions.
- Improve dark theme contrast, high-DPI controls, and selection of overlapping or obscured geometry.
- Reuse unchanged results when rebuilding long feature histories and retain Undo and Redo when reopening a project.
