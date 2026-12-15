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

## Named appearance swatches and Favorites

Use **+** in **In This Design** or right-click a library color and choose
**Save Color to Design** to create a named swatch. Applying or dragging a named
swatch from this design links only the selected bodies or faces to it. The
panel shows when a linked swatch is selected; typing a color directly applies
a literal RGB value instead.

Use the swatch's menu to **Duplicate Appearance**, even if the copy will start
with the same RGB; the two swatches remain independent. **Edit Saved Color**
updates only bodies and faces linked to that specific swatch. **Remove Saved
Color** detaches its assignments while preserving their current color. This
doesn't delete the painted appearance or reset it to the underlying body
style. **Cancel** discards project palette and appearance changes together.

Older palette rows and their literal colors are not silently turned into links.
Use **Duplicate Appearance** to create an independent modern swatch from an
older row, then apply it explicitly. The resulting project uses .fcad v77
whenever it contains named swatch identities or linked assignments. Body
exports that already supported design color continue to see the current
resolved RGB; individual face overrides remain viewport-only.

**Copy to Favorites** saves an independent color copy on this computer, not
inside the document. Find it in the Library's **Favorites** list. Applying it
directly uses literal RGB; adding it to a design creates a new named swatch.
Local Favorites changes are independent of the document's Done/Cancel.

## Surface finish

In a modern swatch's **Edit Saved Color** dialog, enable **Customize Surface
Finish** and set **Roughness** and **Metalness** (0–100%). These are appearance
controls, not physical material properties. A lower roughness makes reflected
highlights sharper. Metalness determines how the base color and incident light
contribute to reflections; it does not assign any material or density.

An applied swatch covers either a body or an individually identified face.
An explicit face appearance wins over the body's appearance; resetting that
face restores both the inherited body color and finish. Editing a linked swatch
updates every linked use of that swatch, including uses currently hidden.
Deleting the swatch freezes the applied color and finish. Duplication and local
Favorites copy both settings without linking to the original swatch.
Wireframe views continue to show linework; independent shaded panes retain
finish and their own camera.

Saved finishes require .fcad v78. Ordinary project colors continue to use the
previous format rules. Slicer handoff is unchanged: where 3MF exports body RGB,
it exports the same resolved color, not face colors or finish. No geometry,
measurement, mass, opacity or manufacturing finish is changed. Procedural
texture mapping and image textures are not part of this feature.

## Planar patterns

In Appearance, choose Faces, select one or more visible flat faces, then
choose Set planar pattern. Stripes and Grid use a pitch in model millimeters,
an angle in the face's body-local plane, and a contrast percentage. The result
is previewed on the model; Done keeps it and Cancel restores the old surface.
Remove pattern restores the unpatterned surface without removing its color or
finish. A face with only a pattern continues to inherit the body's current
color and finish.

Patterns are resolved against the same exact face identity as face colors
and move with the body. If an edit removes or changes the referenced face,
the stored pattern does not jump to a neighboring face. Cylindrical faces and
external images are not supported. To bound rendering memory, use up to 32
patterned faces and increase pitch if a very dense texture is rejected.
A design containing a pattern uses .fcad v79. The patterns do not change the
solid, mass, or exported manufacturing geometry.
