using UnityEngine;

namespace Factory.Floor
{
    /// <summary>The OFFICE booth west of the belt start: glass walls, desk, money box and the owner's big armchair.</summary>
    internal static class OfficeBuilder
    {
        const float CentreX = -5.5f;
        const float CentreZ = 1.0f;
        const float SizeX = 2.4f;
        const float SizeZ = 2.0f;
        const float WallHeight = 2.2f;
        const float WallThickness = 0.04f;
        const float DoorWidth = 0.9f;
        /// <summary>Booth-local Z where the owner's feet rest in front of the armchair.</summary>
        const float DeskStandZ = 0.05f;
        const float ChairZ = -0.33f;
        const float ChairWidth = 0.9f;
        const float SeatHeight = 0.44f;
        const float SeatDepth = 0.6f;
        const float BackZ = ChairZ - SeatDepth * 0.5f - 0.08f;
        /// <summary>Booth-local Z of the walkway between the armchair back and the front wall.</summary>
        const float WalkwayZ = -0.86f;
        const float AisleX = 0.8f;
        const float DoorwayX = 0.25f;

        public static OfficeAnchors Build(LaneContext lane)
        {
            FloorMaterials materials = lane.Materials;
            Transform booth = new GameObject("Office").transform;
            booth.SetParent(lane.Root, false);
            booth.localPosition = new Vector3(CentreX, 0f, CentreZ);

            BuildShell(booth, materials);
            Vector3 moneyBox = BuildDesk(booth, materials, lane);
            Transform armchair = BuildArmchair(booth, materials);
            Labels.Create(booth, "OfficeLabel", "OFFICE", new Vector3(0f, 2.0f, -SizeZ * 0.5f - 0.05f), 0.05f, Color.white);

            return new OfficeAnchors
            {
                Booth = booth,
                Entrance = lane.Anchor(CentreX, CentreZ - SizeZ * 0.5f - 0.6f, 0f),
                Desk = lane.Anchor(CentreX, CentreZ + DeskStandZ, 0f),
                Armchair = armchair,
                DeskToEntrance = new[]
                {
                    lane.Point(CentreX + AisleX, 0f, CentreZ + DeskStandZ),
                    lane.Point(CentreX + AisleX, 0f, CentreZ + WalkwayZ),
                    lane.Point(CentreX + DoorwayX, 0f, CentreZ + WalkwayZ),
                    lane.Point(CentreX + DoorwayX, 0f, CentreZ - SizeZ * 0.5f - 0.2f),
                    lane.Point(CentreX, 0f, CentreZ - SizeZ * 0.5f - 0.6f)
                },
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

        static Transform BuildArmchair(Transform booth, FloorMaterials materials)
        {
            Transform chair = new GameObject("Armchair").transform;
            chair.SetParent(booth, false);
            chair.localPosition = new Vector3(0f, 0f, ChairZ);
            Material leather = materials.CreateLit("ArmchairLeather", new Color(0.42f, 0.11f, 0.07f), 0f, 0.55f);
            float backOffset = BackZ - ChairZ;

            Shapes.Box(chair, "ChairBase", new Vector3(0f, 0.14f, 0f), new Vector3(ChairWidth - 0.1f, 0.28f, SeatDepth - 0.05f), materials.DarkMetal);
            Shapes.Box(chair, "SeatCushion", new Vector3(0f, SeatHeight - 0.08f, 0.02f), new Vector3(ChairWidth, 0.16f, SeatDepth), leather);
            Shapes.Box(chair, "Backrest", new Vector3(0f, 0.82f, backOffset), new Vector3(ChairWidth, 0.95f, 0.16f), leather);
            Shapes.Box(chair, "HeadCushion", new Vector3(0f, 1.24f, backOffset + 0.04f), new Vector3(ChairWidth - 0.2f, 0.2f, 0.14f), leather);
            foreach (int sign in new[] { -1, 1 })
            {
                Shapes.Box(chair, "Armrest", new Vector3(sign * (ChairWidth * 0.5f + 0.06f), 0.56f, 0f), new Vector3(0.14f, 0.42f, SeatDepth + 0.04f), leather);
            }
            return chair;
        }

        static void AddGlass(Transform booth, FloorMaterials materials, string name, Vector3 centre, Vector3 size)
        {
            Transform wall = Shapes.Box(booth, name, centre, size, materials.Glass);
            Shapes.DisableShadows(wall);
        }
    }
}
