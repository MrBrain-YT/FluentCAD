# Changelog

## v0.4.0

### 3D Printing and Design Workspace

add:

- A 3D Printing workspace for OrcaSlicer, Bambu Studio and Anycubic Slicer Next, with slicer discovery and configuration in Preferences and embedded slicer windows on Windows.
- Send the current model or drag saved `.fcad` projects into the printing workspace. Choose exact STEP geometry or color-preserving 3MF and save a default format in Preferences.
- A local Data Panel for projects, a bundled example design, reorderable document tabs and a resizable project Browser.
- Four interactive CAD views with independent display settings, body colors and opacity, visual styles, display environments and expanded ViewCube navigation.
- A draggable Timeline marker, feature editing from history, suppression of steps and groups, and Compute All with rebuild diagnostics.
- In-canvas selection and live previews for Fillet, Chamfer and Hole, including variable fillet radius points and hole placement from reference edges. Shell, Draft and Offset Face retain associative targets.
- Live Measure with copyable dimensions in two unit systems, saved Section Analysis with on-canvas controls, and Interference with optional coincident faces, progress and cancellation.
- Associative Center of Mass analysis, Draft and Zebra surface analysis, curvature maps and edge curvature combs.

fix:

- Keep temporary slicer splash and settings windows out of the Windows viewport and detach hosted slicer windows safely on shutdown.
- Improve selection depth precision, keep the Sketch Palette clear of command panels and fit modeling controls in short windows.
- Keep Measure point markers visible on front-facing surfaces across Windows OpenGL drivers.
- Reuse CAD tessellation for live sections and batch viewport mesh generation to reduce preview rebuild work.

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
