using UnityEngine;

namespace Factory.Floor
{
    /// <summary>Concrete floor, back and side walls and the road beyond the OUT doors.</summary>
    internal static class EnvironmentBuilder
    {
        const float MarginWest = 10.5f;
        const float MarginEast = 3f;
        const float MarginSouth = 4.5f;
        const float MarginNorth = 4.5f;
        const float WallHeight = 8f;
        const float WorkMarginX = 1.8f;
        const float WorkMarginZ = 0.4f;
        const float WorkHeight = 2.4f;
        const float WallThickness = 0.2f;
        const float ConcreteTileMetres = 3f;
        const float RoadWidth = 4f;
        const float RoadOverrun = 10f;
        const float RoadY = 0.006f;
        const float DashLength = 1.2f;
        const float DashSpacing = 3f;

        /// <summary>Local-space bounds of floor and walls for the given lane count (at least one lane).</summary>
        public static Bounds LocalBounds(int laneCount)
        {
            int lanes = Mathf.Max(1, laneCount);
            float xMin = -MarginWest;
            float xMax = FloorMetrics.RoadX + RoadWidth * 0.5f + MarginEast;
            float zMin = FloorMetrics.AisleZ(0, AisleSide.South) - MarginSouth;
            float zMax = FloorMetrics.AisleZ(lanes - 1, AisleSide.North) + MarginNorth;
            var bounds = new Bounds();
            bounds.SetMinMax(new Vector3(xMin, 0f, zMin), new Vector3(xMax, WallHeight, zMax));
            return bounds;
        }

        /// <summary>Local-space bounds of the belts, aisles and station areas; excludes the road and the walls.</summary>
        public static Bounds LocalWorkBounds(int laneCount)
        {
            int lanes = Mathf.Max(1, laneCount);
            float xMin = FloorMetrics.CrossingX(BeltEnd.Start) - WorkMarginX;
            float xMax = FloorMetrics.CrossingX(BeltEnd.End) + WorkMarginX;
            float zMin = FloorMetrics.AisleZ(0, AisleSide.South) - FloorMetrics.AisleWidth * 0.5f - WorkMarginZ;
            float zMax = FloorMetrics.AisleZ(lanes - 1, AisleSide.North) + FloorMetrics.AisleWidth * 0.5f + WorkMarginZ;
            var bounds = new Bounds();
            bounds.SetMinMax(new Vector3(xMin, 0f, zMin), new Vector3(xMax, WorkHeight, zMax));
            return bounds;
        }

        public static void Build(Transform parent, FloorMaterials materials, Bounds local)
        {
            Transform environment = new GameObject("Environment").transform;
            environment.SetParent(parent, false);

            BuildFloor(environment, materials, local);
            BuildWalls(environment, materials, local);
            BuildRoad(environment, materials, local);
        }

        static void BuildFloor(Transform parent, FloorMaterials materials, Bounds local)
        {
            materials.Concrete.SetTextureScale("_BaseMap", new Vector2(local.size.x / ConcreteTileMetres, local.size.z / ConcreteTileMetres));
            Shapes.FlatQuad(parent, "ConcreteFloor", new Vector3(local.center.x, 0f, local.center.z), local.size.x, local.size.z, materials.Concrete);
        }

        static void BuildWalls(Transform parent, FloorMaterials materials, Bounds local)
        {
            Shapes.Box(parent, "NorthWall", new Vector3(local.center.x, WallHeight * 0.5f, local.max.z + WallThickness * 0.5f), new Vector3(local.size.x + 2f * WallThickness, WallHeight, WallThickness), materials.WallPaint);
            Shapes.Box(parent, "WestWall", new Vector3(local.min.x - WallThickness * 0.5f, WallHeight * 0.5f, local.center.z), new Vector3(WallThickness, WallHeight, local.size.z), materials.WallPaint);
        }

        static void BuildRoad(Transform parent, FloorMaterials materials, Bounds local)
        {
            float length = local.size.z + 2f * RoadOverrun;
            Shapes.FlatQuad(parent, "Road", new Vector3(FloorMetrics.RoadX, RoadY, local.center.z), RoadWidth, length, materials.Asphalt);

            float zStart = local.center.z - length * 0.5f + DashLength;
            for (float z = zStart; z < local.center.z + length * 0.5f - DashLength; z += DashSpacing)
            {
                Shapes.FlatQuad(parent, "RoadDash", new Vector3(FloorMetrics.RoadX, RoadY + 0.002f, z), 0.12f, DashLength, materials.RoadPaint);
            }
        }
    }
}
