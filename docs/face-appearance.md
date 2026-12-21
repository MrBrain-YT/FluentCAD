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

This command supports unambiguous planar and regular analytic round faces
on solids with stable model identities. See the exact trim limits below. It stores a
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
the stored pattern does not jump to a neighboring face. For cylindrical wrap and embedded images, see below.
To bound rendering memory, use up to 32
patterned faces and increase pitch if a very dense texture is rejected.
A design containing a pattern uses .fcad v79. The patterns do not change the
solid, mass, or exported manufacturing geometry.

## Images and patterns on cylindrical faces

**Appearance → Faces → Image Texture** and **Set face pattern** can use a flat
face, a complete regular cylindrical side, or a cylindrical sector bounded
by two circular rims and straight axial edges. This includes the inner wall
of a regular bore. A hole cut into a cylinder wall, an arbitrary trimmed surface, or a cylinder
whose exact identity cannot be resolved is not wrapped. Conical, spherical and
toroidal charts use the separate controls below. Planar textures and
older patterns still use their original plane coordinates.

For a cylindrical face the chart is in physical model units: horizontal
distance is arc length around the cylinder and vertical distance runs along
its axis. The native seam of a full cylinder, or the two sides of a
sector, form the chart boundaries. The chart centre is the zero-offset
position. Move an image with **Image Offset X/Y** or drag its miniature
preview; use **Image Width** and **Image Rotation** to set its scale and angle
on that unwrapped rectangle. The texture stretches only as prescribed by
these controls: the solid dimensions and saved faces are unchanged. The
preview's crosshair marks the zero-offset positioning reference.

A complete band offers two additional options:

- **Wrap image across seam** (single image): put the image at the seam
  using the horizontal offset, and the same image continues on the other
  side. A rotated image is allowed as long as its developed width is less
  than one circumference. There is no overlap or second copy stored.
- **Fit repeats around full circumference** (repeated image or procedural
  pattern): specify 1–96 repeats. The width or pitch is derived from the
  actual circumference for each selected face. Rotation is zero in this
  mode; turn it off to use an arbitrary rotation or physically fixed width.
  Repeated images retain their aspect ratio.

The full-cylinder seam is split only in the display mesh's UV coordinates.
The model mesh retains its native face and cell identity for selection,
measurements and downstream geometry. With arbitrary placement a visible
color change at the seam may be intentional; no triangle smears the
texture across the circumference. **Preview on Face** adds the texture to
the reversible Appearance draft. **Done** keeps it, **Cancel** restores the
original surface, and **Remove pattern** preserves color, finish, opacity
and physical material. The PNG pixels of an imported image are embedded,
without its local path or metadata. Cylinder mapping requires archive
format 262; planar-only documents keep the versions they already used.
All of this is viewport appearance, not an exported manufacturing texture.

## Conical, spherical and toroidal texture controls

Choose **Appearance → Faces → Image** or **Pattern**, then select a regular
analytic side. Appearance stays in the operation panel below ViewCube.
Paint, roughness, body opacity, and physical material are independent of the
image or pattern. **Preview on Face** updates the reversible Appearance draft;
**Done** keeps it, **Cancel** restores the previous state.

| Surface | What the texture chart measures | Boundary and seam behavior |
|---|---|---|
| Cone or frustum | An isometric flat sector cut along the native seam. Lengths measured in this sector are surface lengths. | Complete or partial cone, including a single native apex. The gray part of the chart is outside the development. A rectangular repeat cannot be made seamless across two rotated sector boundaries. |
| Sphere | Longitude measured in millimeters at the equator; vertical distance along a meridian. Horizontal images narrow toward the poles. | Complete sphere, bands, and regular patches clipped by meridians and parallels. On full-longitude bands, fit repeating image widths or move one image over the longitude seam. |
| Ring torus | Longitudinal distance along the outer circle, and meridian distance along the small tube. The inner side compresses the image. | Full ring or regular rectangular parameter trims. A complete main ring supports longitudinal image wrap. Fitted **Grid** can align independently around both directions on a complete torus using **Fit Around Tube**. A single image does not wrap across the second seam. |

Concave spherical cavities and regularly trimmed inward round surfaces use the
same coordinate rules. Irregular cuts, holes across curved faces, freeform
surfaces, self-intersecting tori, and ambiguous face references are not
reassigned or painted approximately. The renderer splits only texture
coordinates at periodic seams and poles. It preserves native geometry,
triangle order, pick IDs, per-cell colors and material data.

### Place an image on the 3D model

1. Select **one visible face** and open **Image**. Load an image, then use
   **Pick Image Center** to set its offset without changing width or rotation.
   **Fit by Two Points** uses the two ends of the image's horizontal midline on
   that same face. It sets width, rotation and center while preserving the
   image's aspect ratio. The small amber marker shows the first point.
2. Pick inside the face, not on a silhouette, pole, apex or exact seam.
   Picking uses the visible cell to identify the face and intersects the
   viewing ray with its native surface. It does not position the decal on
   the display triangles. The fitted distance is in chart coordinates,
   not a 3D chord. On cylinders, spheres or tori a single image can cross
   the first seam only with wrap explicitly on. Fitted repeat counts
   must be turned off before fitting a width by two points.
3. **Esc** stops the pending points without applying a change. The successful
   pick updates editor fields; confirm with **Preview on Face** and **Done**.
   For a procedural pattern, edit its X/Y position or drag it directly on the
   preview to shift the repeating motif without changing its pitch.

### Review and recover texture assignments

**Appearance → Faces → Textures** lists images and procedural patterns saved
with the design, including ones whose original face no longer matches. Select
a row to see an embedded image preview or to highlight the intact face.
After changing geometry, filter for **Lost Faces**. To keep its texture on a
new face, first select one visible face in Appearance, then open **Textures**,
select the old row, and choose **Move to Target** or **Copy to Target**.
Replacement on a textured target requires confirmation. Geometry-specific
seam options must be valid on the new surface; they are not silently removed.
Removing a texture does not discard a face's color, roughness or metalness.

Archive v264 is needed for new round-face overrides and nonzero offsets of
procedural patterns. Earlier planar/cylindrical recipes keep their previous
save requirements. Placement alone does not put a transform in the Timeline
or affect physical material, exported manufacturing meshes or interchange.
