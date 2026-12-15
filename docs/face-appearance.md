# Solid face color

**Design → Modify → Appearance → Apply to: Faces** applies visual color to
individual faces. Select them in the model with Ctrl-click, or drag a swatch
directly onto a face. The panel outlines the selected boundaries and previews
the color. **Done** keeps the changes, and **Cancel** discards the entire preview.
**Reset** on selected faces removes their overrides and reveals the underlying
body color. Painting a body preserves its face colors unless **Also clear
individual face colors** is checked.

The palette's **In This Design** lists colors used by bodies and faces. Editing
a saved color changes its assignments only when you explicitly select the
recolor option. Removing a saved swatch does not erase a model's color. Body
opacity still applies to the colored face. Appearance does not change geometry,
physical material, density, mass or the modeling timeline. This is a viewport
appearance, not an exporter or slicer color assignment.

This command supports unambiguous planar and cylindrical faces with straight or
circular boundaries on solids with stable model identities. It stores a
bounded native geometric witness in the owning body's frame, not a triangle or
face number. Reordering, display tessellation and rigid native placement don't
reassign the color. If the body extents or a face boundary change, or the witness becomes ambiguous,
the face falls back to its body color rather than guessing; when the same
geometry and identity return, its original color can resolve again. This is
not general topological naming for split or replaced faces.

A project with saved face overrides uses .fcad v76. Projects without them
continue using the format version required by their other features.

Workflow reference: [Autodesk Fusion: Apply appearances to components, bodies,
and faces in a design](https://help.autodesk.com/cloudhelp/ENU/Fusion-Model/files/GUID-D59206EC-875D-4890-8088-AD23E5364951.htm).
