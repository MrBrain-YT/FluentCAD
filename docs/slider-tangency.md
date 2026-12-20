# Slider Tangency

In **Solid → Assemble → Tangent Relationship**, choose one solved independent
Slider, an exact native face on its moving occurrence, and an exact native
support face on a different body. You can Ctrl-select both faces before
opening the panel. Otherwise use the two Select buttons under the ViewCube.

Supported contact pairs are sphere–plane, complete cylinder–plane, truncated cone–plane,
sphere–sphere, sphere–cylinder and parallel full cylindrical sides. The
cylinder axis must be parallel to a planar support or to the other cylinder's
axis. A cone requires a plane aligned with a straight generator. Round faces are considered only over their actual trims: two cylinders
need a common axial segment, and a spherical contact must land on the
round side rather than a cap. An inward-facing cylindrical bore can also
support a smaller sphere or parallel cylinder. An inward-facing spherical
cavity supports a smaller sphere. The fitted orientation is inferred from
the native selected support and pinned in the saved recipe; changes to the
orientation do not silently turn an internal fit into an external one. Flat
plates may have inner boundaries: the actual contact point or cylindrical
generator must touch the selected trim, not merely its infinite extension.
A round pair can have two intersections along the Slider line. Choose the
positive or negative side to keep the follower on that side. The initial
nearest-side option is resolved once and saved, not substituted after a
later drive. A pin on the axis at a degenerate touch is rejected.

Preview shows the follower moved along the existing Slider axis, with a
teal point or segment at contact. Accept inserts one independently editable
Timeline relationship; Browser → Relationships → Tangent Relationships
provides Edit, Suppress and Show in Timeline. The source joint's authored
position is not changed by creating the relationship. Suppression returns
the follower to its authored Slider position; unsuppression solves it again.

The supporting body can be stationary, or moved by another independent
Slider or Revolute. When it has a driver, open **Drive Tangent Relationship**
to enter a driver coordinate, preview the exact pose or review 12 discrete
positions between the current and target coordinates. Review does not
interpolate uncertified positions. It stops before an invalid frame.
Accept writes the supporting joint position and preserves the exact
follower contact. Cancel restores the original assembly view and pose.

The relation checks the saved Slider limits, native face trims, opposing
surface normals, stable body identity, and volumetric interference between
the moving occurrence's bodies and the selected supporting body. It does
not simulate friction, rolling, contact forces, or collisions with the rest
of the assembly, and does not probe a continuous swept path. One active
tangency per assembly is supported at present; Contact Sets, Motion Links
and serial joints are not combined with it. Animate Model and Animate Joint
for either participant open the exact tangent drive review rather than
animating the driver alone and showing an invalid gap.

The recipe needs snapshot version 260 when present in the model or in
persisted Undo/Redo. Older projects without this relationship remain on
their previous required archive version.
