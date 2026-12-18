# Undo/Redo for committed appearance edits (#0995–0996)

Appearance Done records the model colors, per-face overrides and design
palette together. Browser body opacity also participates in the per-document
session history. Mesh edits and supported CAD edits keep their chronological
order with those appearance commits. Dismissing Appearance or saving a
swatch to app-wide Favorites does not create a document Undo entry.

Appearance-only undo/redo redraws those layers without reinstalling geometry,
changing the camera, or replacing mesh bodies. Failed restoration must not
advance the history cursor. Parameter rebuilds capture any associated legacy
body-style rebinding in the same edit. This does not persist a unified
cross-tool history in the project archive or port all older commands.
