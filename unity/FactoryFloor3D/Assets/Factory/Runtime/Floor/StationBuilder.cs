using UnityEngine;

namespace Factory.Floor
{
    /// <summary>The four station pads in the north aisle and their props behind them.</summary>
    internal static class StationBuilder
    {
        const float PadWidth = 1.8f;
        const float PadY = 0.012f;
        const float PropsOffsetZ = 2.6f;
        const float TableTopThickness = 0.05f;

        public static FloorAnchor[] Build(LaneContext lane)
        {
            Transform parent = new GameObject("Stations").transform;
            parent.SetParent(lane.Root, false);
            float aisleOffset = FloorMetrics.AisleOffset(AisleSide.North);
            var anchors = new FloorAnchor[FloorMetrics.StationCount];

            for (int station = 0; station < anchors.Length; station++)
            {
                float x = FloorMetrics.SlotX(FloorMetrics.StationSlot(station));
                Shapes.FlatQuad(parent, "Pad" + station, new Vector3(x, PadY, aisleOffset), PadWidth, FloorMetrics.AisleWidth, lane.Materials.PadFor(station));
                BuildProps(parent, lane.Materials, station, x);
                anchors[station] = lane.Anchor(x, aisleOffset, 0f);
            }
            return anchors;
        }

        static void BuildProps(Transform parent, FloorMaterials materials, int station, float x)
        {
            switch (station)
            {
                case 0: BuildInvestigating(parent, materials, x); break;
                case 1: BuildImplementation(parent, materials, x); break;
                case 2: BuildReview(parent, materials, x); break;
                default: BuildVerification(parent, materials, x); break;
            }
        }

        static void BuildInvestigating(Transform parent, FloorMaterials materials, float x)
        {
            const float tableHeight = 0.75f;
            BuildTable(parent, "Desk", new Vector3(x, 0f, PropsOffsetZ), new Vector2(1.4f, 0.7f), tableHeight, materials.Wood, materials.DarkMetal);
            BuildMonitor(parent, materials, new Vector3(x, tableHeight + TableTopThickness * 0.5f, PropsOffsetZ + 0.1f), 0.6f);
        }

        static void BuildImplementation(Transform parent, FloorMaterials materials, float x)
        {
            const float tableHeight = 0.85f;
            foreach (float offset in new[] { -0.62f, 0.62f })
            {
                Vector3 centre = new Vector3(x + offset, 0f, PropsOffsetZ);
                BuildTable(parent, "Workbench", centre, new Vector2(1.0f, 0.6f), tableHeight, materials.Steel, materials.DarkMetal);
                Shapes.Box(parent, "Toolbox", new Vector3(centre.x, tableHeight + 0.1f, centre.z), new Vector3(0.4f, 0.16f, 0.22f), materials.SafetyYellow);
            }
        }

        static void BuildReview(Transform parent, FloorMaterials materials, float x)
        {
            Shapes.Box(parent, "LecternBase", new Vector3(x, 0.45f, PropsOffsetZ), new Vector3(0.6f, 0.9f, 0.5f), materials.DarkMetal);
            Quaternion tilt = Quaternion.Euler(-20f, 0f, 0f);
            Shapes.Box(parent, "LecternTop", new Vector3(x, 0.98f, PropsOffsetZ), tilt, new Vector3(0.7f, 0.05f, 0.55f), materials.Wood);
            Shapes.Box(parent, "LecternScreen", new Vector3(x, 1.01f, PropsOffsetZ - 0.01f), tilt, new Vector3(0.5f, 0.01f, 0.36f), materials.Screen);
        }

        static void BuildVerification(Transform parent, FloorMaterials materials, float x)
        {
            const float postHeight = 1.9f;
            const float archOffsetZ = 0.78f;
            foreach (int sign in new[] { -1, 1 })
            {
                Shapes.Box(parent, "ScannerPost", new Vector3(x, postHeight * 0.5f, sign * archOffsetZ), new Vector3(0.14f, postHeight, 0.14f), materials.DarkMetal);
            }
            Shapes.Box(parent, "ScannerBeam", new Vector3(x, postHeight + 0.09f, 0f), new Vector3(0.28f, 0.18f, 2f * archOffsetZ + 0.14f), materials.DarkMetal);
            Shapes.Box(parent, "ScannerGlow", new Vector3(x, postHeight - 0.005f, 0f), new Vector3(0.05f, 0.02f, 2f * archOffsetZ - 0.14f), materials.ScannerBeam);

            Shapes.Box(parent, "Console", new Vector3(x, 0.55f, PropsOffsetZ), new Vector3(0.7f, 1.1f, 0.5f), materials.DarkMetal);
            Shapes.Box(parent, "ConsoleScreen", new Vector3(x, 0.95f, PropsOffsetZ - 0.26f), new Vector3(0.5f, 0.3f, 0.02f), materials.Screen);
        }

        static void BuildTable(Transform parent, string name, Vector3 centre, Vector2 size, float height, Material top, Material legs)
        {
            Shapes.Box(parent, name, new Vector3(centre.x, height - TableTopThickness * 0.5f, centre.z), new Vector3(size.x, TableTopThickness, size.y), top);
            float legX = size.x * 0.5f - 0.05f;
            float legZ = size.y * 0.5f - 0.05f;
            foreach (int signX in new[] { -1, 1 })
            {
                foreach (int signZ in new[] { -1, 1 })
                {
                    Shapes.Box(parent, name + "Leg", new Vector3(centre.x + signX * legX, (height - TableTopThickness) * 0.5f, centre.z + signZ * legZ), new Vector3(0.05f, height - TableTopThickness, 0.05f), legs);
                }
            }
        }

        static void BuildMonitor(Transform parent, FloorMaterials materials, Vector3 baseCentre, float width)
        {
            float height = width * 0.6f;
            Shapes.Box(parent, "MonitorStand", new Vector3(baseCentre.x, baseCentre.y + 0.09f, baseCentre.z), new Vector3(0.06f, 0.18f, 0.06f), materials.Plastic);
            float panelY = baseCentre.y + 0.18f + height * 0.5f;
            Shapes.Box(parent, "MonitorBody", new Vector3(baseCentre.x, panelY, baseCentre.z), new Vector3(width, height, 0.04f), materials.Plastic);
            Shapes.Box(parent, "MonitorScreen", new Vector3(baseCentre.x, panelY, baseCentre.z - 0.025f), new Vector3(width - 0.05f, height - 0.05f, 0.01f), materials.Screen);
        }
    }
}
