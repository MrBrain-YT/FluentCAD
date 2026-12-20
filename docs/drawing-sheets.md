# Linked model and flat-pattern drawings

The drawing commands in **File** work on local FluentCAD archives. They do
not copy data from another CAD application. Geometry on the drawing is
computed from the saved model, not from its viewport tessellation.

## From a solid design

1. Save a parametric design whose root contains the intended body.
2. Choose **File → Drawing From Design**, select the body, orientation and
   scale, then preview and confirm. The design stays open. FluentCAD creates
   a separate, unsaved drawing linked to the reviewed saved revision.
3. In the drawing tab, use **Projected Drawing View** to preview one or more
   of the four adjacent directions. An accepted preview records all new
   directions as one Undo action. Existing projections keep their settings.
4. Add a **Section Drawing View** or **Detail Drawing View** as appropriate.
   The Timeline can edit the base, projected, section or detail view.
   **Drawing Dimensions** creates or revises overall width and height,
   one circular diameter/radius or a visible arc radius, and center marks.
5. Use **View Drawing Sheet** to check the A4 layout, or **Export Drawing SVG**
   to choose the dependent views you want included. The export prompts
   before replacing a file and rejects changes to the reviewed target.
6. Save the drawing as a distinct `.fcad` archive. To use a revision saved
   later, choose **Update Drawing Source** and explicitly select and review
   that file. **Update Drawing** just recomputes views of the pinned revision.

The sheet uses landscape A4, standard fixed scales, and third-angle adjacent
views. Output supports exact straight, circular and elliptical projected
edges. General rational spline SVG export, multipage drawings, GD&T,
and arbitrary title-block templates are outside the base drawing workflow.
See [drawing annotations and vector PDF](drawing-annotations.md) for
reviewed dimensions, simple deviations and the fixed title block.

## From a saved sheet-metal flat pattern

Save a design with a previously recorded **Flat Pattern**, then choose
**File → Drawing From Flat Pattern**. Pick the pattern and paper scale,
review the outline/cutouts and choose whether to include bend centers and
extents. The result is a separate drawing with a copy of the exact reviewed
contours and guides. It reopens even if the source file is currently offline.

To advance this drawing, use **Update Flat Drawing Source** and choose
a saved revision of the same sheet project with the same Flat Pattern
identity. Changing the sheet revision never modifies the folded source.
The output is a paper-scale SVG drawing; use the sheet workspace DXF
commands when you need model-scale cutting or bend-guide coordinates.

A flat drawing's archived link stores the original basename, revision and
pattern identity. It does not store a live source path, silently reopen
external attachments, or follow moving revisions without a user review.
