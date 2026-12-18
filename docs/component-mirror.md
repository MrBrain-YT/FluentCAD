# Mirror Component

At the root, select one original independent local component in the model
Browser. Use **Mirror Component** in its menu or in Solid → Modify. Choose
a world or earlier construction plane, an optional signed offset, and the
new component name. Up to 16 owned solids are reflected exactly. The source
bodies are not replaced and the reflected bodies have separate native
topology and component identity.

The operation records its source component, original body identities and
support. Upstream geometric changes rebuild the reflection; changing source
membership or suppressing its plane blocks it. Copies with volumetric
overlap are refused. This version does not mirror nested components,
linked copies, joints, or later Timeline steps as a group.
