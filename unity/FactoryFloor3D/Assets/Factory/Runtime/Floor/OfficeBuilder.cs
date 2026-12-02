using UnityEngine;

namespace Factory.Floor
{
    /// <summary>The OFFICE booth west of the belt start: glass walls, desk and money box.</summary>
    internal static class OfficeBuilder
    {
        const float CentreX = -5.5f;
        const float CentreZ = 1.0f;
        const float SizeX = 2.4f;
        const float SizeZ = 2.0f;
        const float WallHeight = 2.2f;
        const float WallThickness = 0.04f;
        const float DoorWidth = 0.9f;

        public static OfficeAnchors Build(LaneContext lane)
        {
            FloorMaterials materials = lane.Materials;
            Transform booth = new GameObject("Office").transform;
            booth.SetParent(lane.Root, false);
            booth.localPosition = new Vector3(CentreX, 0f, CentreZ);

            BuildShell(booth, materials);
            Vector3 moneyBox = BuildDesk(booth, materials, lane);
            Labels.Create(booth, "OfficeLabel", "OFFICE", new Vector3(0f, 2.0f, -SizeZ * 0.5f - 0.05f), 0.05f, Color.white);

            return new OfficeAnchors
            {
                Booth = booth,
                Entrance = lane.Anchor(CentreX, CentreZ - SizeZ * 0.5f - 0.6f, 0f),
                Desk = lane.Anchor(CentreX, CentreZ - 0.2f, 0f),
                MoneyBox = moneyBox
            };
        }

        static void BuildShell(Transform booth, FloorMaterials materials)
        {
            Shapes.Box(booth, "BoothFloor", new Vector3(0f, 0.025f, 0f), new Vector3(SizeX, 0.05f, SizeZ), materials.BoothFloor);
            Shapes.Box(booth, "Roof", new Vector3(0f, WallHeight + 0.03f, 0f), new Vector3(SizeX + 0.1f, 0.06f, SizeZ + 0.1f), materials.DarkMetal);

            foreach (int signX in new[] { -1, 1 })
            {
                foreach (int signZ in new[] { -1, 1 })
                {
                    Shapes.Box(booth, "CornerPost", new Vector3(signX * SizeX * 0.5f, WallHeight * 0.5f, signZ * SizeZ * 0.5f), new Vector3(0.06f, WallHeight, 0.06f), materials.DarkMetal);
                }
            }

            AddGlass(booth, materials, "NorthWall", new Vector3(0f, WallHeight * 0.5f, SizeZ * 0.5f), new Vector3(SizeX, WallHeight, WallThickness));
            AddGlass(booth, materials, "WestWall", new Vector3(-SizeX * 0.5f, WallHeight * 0.5f, 0f), new Vector3(WallThickness, WallHeight, SizeZ));
            AddGlass(booth, materials, "EastWall", new Vector3(SizeX * 0.5f, WallHeight * 0.5f, 0f), new Vector3(WallThickness, WallHeight, SizeZ));

            float segmentWidth = (SizeX - DoorWidth) * 0.5f;
            float segmentX = DoorWidth * 0.5f + segmentWidth * 0.5f;
            foreach (int sign in new[] { -1, 1 })
            {
                AddGlass(booth, materials, "FrontWall", new Vector3(sign * segmentX, WallHeight * 0.5f, -SizeZ * 0.5f), new Vector3(segmentWidth, WallHeight, WallThickness));
            }
        }

        static Vector3 BuildDesk(Transform booth, FloorMaterials materials, LaneContext lane)
        {
            const float deskHeight = 0.75f;
            const float deskZ = 0.55f;
            Shapes.Box(booth, "DeskTop", new Vector3(0f, deskHeight - 0.025f, deskZ), new Vector3(1.4f, 0.05f, 0.6f), materials.Wood);
            foreach (int sign in new[] { -1, 1 })
            {
                Shapes.Box(booth, "DeskPanel", new Vector3(sign * 0.65f, (deskHeight - 0.05f) * 0.5f, deskZ), new Vector3(0.05f, deskHeight - 0.05f, 0.55f), materials.DarkMetal);
            }

            var boxLocal = new Vector3(0.3f, deskHeight + 0.11f, deskZ);
            Shapes.Box(booth, "MoneyBox", boxLocal, new Vector3(0.35f, 0.22f, 0.25f), materials.MoneyGreen);
            Shapes.Box(booth, "MoneyBoxLid", boxLocal + new Vector3(0f, 0.12f, 0f), new Vector3(0.37f, 0.03f, 0.27f), materials.DarkMetal);
            Labels.Create(booth, "MoneySign", "$", boxLocal + new Vector3(0f, 0f, -0.14f), 0.03f, Color.white);

            return lane.Point(CentreX + boxLocal.x, boxLocal.y, CentreZ + boxLocal.z);
        }

        static void AddGlass(Transform booth, FloorMaterials materials, string name, Vector3 centre, Vector3 size)
        {
            Transform wall = Shapes.Box(booth, name, centre, size, materials.Glass);
            Shapes.DisableShadows(wall);
        }
    }
}
