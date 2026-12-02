using UnityEngine;

namespace Factory.Floor
{
    /// <summary>Steel frame, legs, rollers and the scrolling rubber surface of one belt, plus the aisle markings.</summary>
    internal static class BeltBuilder
    {
        const float RailY = 0.62f;
        const float RailOffsetZ = 0.62f;
        const float RollerSpacing = 0.5f;
        const float RollerLength = 1.18f;
        const float SurfaceThickness = 0.03f;
        const float SurfaceInset = 0.04f;
        const float LineWidth = 0.08f;
        const float LineY = 0.014f;
        const float LineOverrun = 2.4f;

        public static BeltScroller Build(LaneContext lane)
        {
            Transform parent = new GameObject("Belt").transform;
            parent.SetParent(lane.Root, false);

            BuildFrame(parent, lane.Materials);
            BuildRollers(parent, lane.Materials);
            return BuildSurface(parent, lane.Materials);
        }

        public static void BuildAisleLines(LaneContext lane)
        {
            Transform parent = new GameObject("AisleLines").transform;
            parent.SetParent(lane.Root, false);
            float length = FloorMetrics.BeltLength + 2f * LineOverrun;
            float centreX = FloorMetrics.BeltLength * 0.5f;
            float innerOffset = FloorMetrics.BeltWidth * 0.5f + LineWidth;
            float outerOffset = FloorMetrics.BeltWidth * 0.5f + FloorMetrics.AisleWidth - LineWidth * 0.5f;

            foreach (int sign in new[] { -1, 1 })
            {
                Shapes.FlatQuad(parent, "InnerLine", new Vector3(centreX, LineY, sign * innerOffset), length, LineWidth, lane.Materials.SafetyYellow);
                Shapes.FlatQuad(parent, "OuterLine", new Vector3(centreX, LineY, sign * outerOffset), length, LineWidth, lane.Materials.SafetyYellow);
            }
        }

        static void BuildFrame(Transform parent, FloorMaterials materials)
        {
            float length = FloorMetrics.BeltLength;
            float legHeight = RailY;

            foreach (int sign in new[] { -1, 1 })
            {
                Shapes.Box(parent, "Rail", new Vector3(length * 0.5f, RailY, sign * RailOffsetZ), new Vector3(length + 0.4f, 0.08f, 0.06f), materials.Steel);
            }
            foreach (float x in new[] { -0.2f, length + 0.2f })
            {
                Shapes.Box(parent, "EndCap", new Vector3(x, RailY, 0f), new Vector3(0.08f, 0.08f, 1.3f), materials.Steel);
            }
            for (int i = 0; i <= FloorMetrics.SlotCount; i++)
            {
                float x = i * FloorMetrics.SlotSpacing;
                foreach (int sign in new[] { -1, 1 })
                {
                    Shapes.Box(parent, "Leg", new Vector3(x, legHeight * 0.5f, sign * RailOffsetZ), new Vector3(0.07f, legHeight, 0.07f), materials.Steel);
                }
                Shapes.Box(parent, "Brace", new Vector3(x, 0.2f, 0f), new Vector3(0.05f, 0.05f, 2f * RailOffsetZ), materials.Steel);
            }
        }

        static void BuildRollers(Transform parent, FloorMaterials materials)
        {
            int count = Mathf.RoundToInt(FloorMetrics.BeltLength / RollerSpacing);
            for (int i = 0; i <= count; i++)
            {
                bool isDrum = i == 0 || i == count;
                float diameter = isDrum ? 0.2f : 0.1f;
                float centreY = FloorMetrics.BeltTopHeight - diameter * 0.5f - (isDrum ? 0f : 0.03f);
                Shapes.Cylinder(parent, isDrum ? "Drum" : "Roller", new Vector3(i * RollerSpacing, centreY, 0f), diameter, RollerLength, CylinderAxis.Z, materials.Steel);
            }
        }

        static BeltScroller BuildSurface(Transform parent, FloorMaterials materials)
        {
            float length = FloorMetrics.BeltLength;
            float width = FloorMetrics.BeltWidth - SurfaceInset;
            float top = FloorMetrics.BeltTopHeight;

            Shapes.Box(parent, "BeltBody", new Vector3(length * 0.5f, top - SurfaceThickness * 0.5f, 0f), new Vector3(length, SurfaceThickness, width), materials.Rubber);

            Material beltMaterial = materials.CreateBelt();
            Transform surface = Shapes.FlatQuad(parent, "BeltSurface", new Vector3(length * 0.5f, top + 0.001f, 0f), length, width, beltMaterial);
            BeltScroller scroller = surface.gameObject.AddComponent<BeltScroller>();
            scroller.Configure(beltMaterial, FloorMaterials.BeltTilesPerMetre);
            return scroller;
        }
    }
}
