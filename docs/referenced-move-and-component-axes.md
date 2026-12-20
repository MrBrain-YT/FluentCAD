# Move/Copy with reviewed geometry

## Solid bodies

1. Select the moving bodies and press **M** (Design → Modify → Move / Copy).
2. In **Rotate**, choose a rotation support. The project axes, an earlier
   construction axis, an axis of a named coordinate system, and an axis of an
   eligible independent root component are listed. For a straight model edge,
   complete circular rim, or cylindrical model face, use **Select axis
   geometry**. The orange arrow shows the positive axis direction; **Reverse
   axis** changes that direction. Enter an angle or an angle expression.
3. In **Translate**, choose a coordinate space. XYZ is a displacement vector:
   the reference origin is not added. In **Point to Position**, XYZ is a
   destination: the selected frame's origin and orientation both apply. In the
   local-coordinate fields, the document display unit or an explicit length
   unit can be used, for example `travel + 2 mm`.
4. In either point mode, enable **Use centers and construction points** for a
   vertex, straight-edge midpoint, or circular-rim center. **Point to Point**
   can additionally target project origin, a named earlier construction
   point, or the origin of a named coordinate system. The blue marker is
   the source and the green marker is the destination. A moving body is a
   valid destination only with **Create Copy**.
5. The preview does not edit the document. **OK** records one undoable step;
   **Cancel** removes preview actors, point markers, and the axis arrow.
   The Timeline editor uses the operation's original solid, not the latest
   visible shape. It can change a number, switch the applicable support, or
   pick another point. It refuses to save if replay would block a downstream
   step or change body identities.

Native references are body-local and fail closed on ambiguous ownership or
unsupported geometry. A missing or suppressed named support does not fall
back to project coordinates. A full-turn rotation is the identity; as in
other Move modes, only an explicit copy may create an overlapping copy.
Copied bodies are not duplicated component occurrences.

## Independent root components

Select component occurrence rows in Browser and press **M**, or use
**Position and Rotate** in a component's context menu. A mixed selection of
component rows and bodies is rejected instead of moving a different set.
The dialog can use project axes, each eligible component's own axes at the
input position, or a named coordinate system. The translation arrows and
rotation rings use that same frame. Changing the coordinate display alone
does not move any component. **Apply Motion to All** interprets the same
numeric offsets and angles in each selected frame and preserves each pivot.

The component editor captures root-space poses in one undoable operation;
the coordinate frame used for entry does not become an assembly relation.
As before, pinned or otherwise ineligible occurrences are not moved by this
editor. This is not a general joint solver, geometry fit, or support for
shared/nested/external occurrence positioning. Legacy Euler Move, standard
Point to Point, and stored component poses remain supported.

An archive containing a referenced body Move (including Undo/Redo history)
requires snapshot version 255. Merely using a different input frame in the
component position editor does not bump the captured pose's archive version.

## Scale with Reference

In Design → Modify, choose **Scale with Reference** for several bodies at once.
Check the bodies, then choose the axes and either enter center coordinates or
pick exact center geometry. Named construction points and frame origins can
also be selected from the center list. The chosen axis system governs
non-uniform X/Y/Z factors and numeric center coordinates, but does not move a
selected geometric center. Uniform factors preserve native shape types where
supported. Non-uniform factors use a general affine B-rep transformation:
a former circular feature need not remain circular.

The operation checks that each target stays one valid solid with the expected
volume, that unselected solids remain untouched, and that output body names
and ordering are stable. Copies are appended using explicit source names.
The Timeline editor reopens the original solid; it refuses changes that block
a later operation. Hidden bodies are not available for a new selection.
A referenced Scale in the project or its Undo/Redo history requires archive
version 256; older fixed-axis Scale records remain unchanged.
