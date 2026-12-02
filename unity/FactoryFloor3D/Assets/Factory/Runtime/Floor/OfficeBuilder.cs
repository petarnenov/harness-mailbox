using UnityEngine;

namespace Factory.Floor
{
    /// <summary>Names of office parts that other code looks for.</summary>
    public static class OfficeParts
    {
        public const string Armchair = "Armchair";
        public const string DoorLeaf = "OfficeDoorLeaf";
    }

    /// <summary>
    /// The OFFICE booth west of the first lane: glass walls, a sliding double glass door in the east wall facing the lanes,
    /// a desk with the money box and the owner's big armchair facing the door. Booth-local +X points at the door.
    /// </summary>
    internal static class OfficeBuilder
    {
        const float CentreX = -6.6f;
        /// <summary>Lane-local Z of the booth centre: on the first lane's north-aisle line, so the door opens onto it.</summary>
        const float CentreZ = FloorMetrics.BeltWidth * 0.5f + FloorMetrics.AisleWidth * 0.5f;
        const float SizeX = 3.4f;
        const float SizeZ = 2.83f;
        const float WallHeight = 2.2f;
        const float WallThickness = 0.04f;
        const float DoorWidth = 1.4f;
        const float LeafGap = 0.06f;
        /// <summary>Booth-local X where the owner's feet rest in front of the armchair.</summary>
        const float FeetX = -0.5f;
        const float ChairToFeet = 0.38f;
        const float ChairWidth = 0.9f;
        const float SeatHeight = 0.44f;
        const float SeatDepth = 0.6f;
        const float DeskHeight = 0.75f;
        const float DeskDepth = 0.6f;
        const float DeskWidth = 0.9f;
        const float DeskX = FeetX + 0.4f + DeskDepth * 0.5f;
        /// <summary>Where a visitor stands beside the owner, to its right, facing it.</summary>
        const float VisitorZ = -0.8f;
        const float EntranceDistance = 0.6f;
        /// <summary>Lane-local X of the secretary's start: inside the hall, short of the road that spans RoadX ± 2.</summary>
        const float SecretaryStartX = FloorMetrics.RoadX - 3f;
        const float KickSpotDistance = 2f;

        public static OfficeAnchors Build(LaneContext lane)
        {
            FloorMaterials materials = lane.Materials;
            Transform booth = new GameObject("Office").transform;
            booth.SetParent(lane.Root, false);
            booth.localPosition = new Vector3(CentreX, 0f, CentreZ);

            BuildShell(booth, materials);
            Transform[] leaves = BuildDoor(booth, materials);
            Vector3 moneyBox = BuildDesk(booth, materials, lane);
            Transform armchair = BuildArmchair(booth, materials);
            TextMesh sign = Labels.Create(booth, "OfficeLabel", "OFFICE", new Vector3(SizeX * 0.5f + 0.05f, 2.0f, 0f), 0.05f, Color.white);
            sign.transform.localRotation = Quaternion.Euler(0f, -90f, 0f);

            float doorX = CentreX + SizeX * 0.5f;
            return new OfficeAnchors
            {
                Booth = booth,
                Entrance = lane.Anchor(doorX + EntranceDistance, CentreZ, -90f),
                Desk = lane.Anchor(CentreX + FeetX, CentreZ, 90f),
                Visitor = lane.Anchor(CentreX + FeetX, CentreZ + VisitorZ, 0f),
                SecretaryStart = lane.Anchor(SecretaryStartX, CentreZ, -90f),
                KickSpot = lane.Anchor(doorX + KickSpotDistance, CentreZ, 90f),
                Doorway = lane.Point(doorX, 0f, CentreZ),
                DoorLeaves = leaves,
                DoorOpenOffsets = new[] { new Vector3(0f, 0f, DoorWidth * 0.5f), new Vector3(0f, 0f, -DoorWidth * 0.5f) },
                Armchair = armchair,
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
            AddGlass(booth, materials, "SouthWall", new Vector3(0f, WallHeight * 0.5f, -SizeZ * 0.5f), new Vector3(SizeX, WallHeight, WallThickness));
            AddGlass(booth, materials, "WestWall", new Vector3(-SizeX * 0.5f, WallHeight * 0.5f, 0f), new Vector3(WallThickness, WallHeight, SizeZ));

            float segmentWidth = (SizeZ - DoorWidth) * 0.5f;
            float segmentZ = DoorWidth * 0.5f + segmentWidth * 0.5f;
            foreach (int sign in new[] { -1, 1 })
            {
                AddGlass(booth, materials, "EastWall", new Vector3(SizeX * 0.5f, WallHeight * 0.5f, sign * segmentZ), new Vector3(WallThickness, WallHeight, segmentWidth));
            }
        }

        /// <summary>Two glass leaves just outside the door gap; each slides along the outside of its wall segment to open.</summary>
        static Transform[] BuildDoor(Transform booth, FloorMaterials materials)
        {
            var leaves = new Transform[2];
            float leafWidth = DoorWidth * 0.5f;
            float x = SizeX * 0.5f + LeafGap;
            for (int index = 0; index < leaves.Length; index++)
            {
                float sign = index == 0 ? 1f : -1f;
                Transform leaf = new GameObject(OfficeParts.DoorLeaf).transform;
                leaf.SetParent(booth, false);
                leaf.localPosition = new Vector3(x, 0f, sign * leafWidth * 0.5f);
                AddGlass(leaf, materials, "LeafGlass", new Vector3(0f, WallHeight * 0.5f, 0f), new Vector3(WallThickness, WallHeight - 0.1f, leafWidth - 0.02f));
                Shapes.Box(leaf, "LeafFrame", new Vector3(0f, WallHeight - 0.05f, 0f), new Vector3(0.05f, 0.05f, leafWidth), materials.DarkMetal);
                Shapes.Box(leaf, "Handle", new Vector3(0.04f, 1.0f, -sign * (leafWidth * 0.5f - 0.08f)), new Vector3(0.03f, 0.3f, 0.03f), materials.DarkMetal);
                leaves[index] = leaf;
            }
            return leaves;
        }

        static Vector3 BuildDesk(Transform booth, FloorMaterials materials, LaneContext lane)
        {
            Shapes.Box(booth, "DeskTop", new Vector3(DeskX, DeskHeight - 0.025f, 0f), new Vector3(DeskDepth, 0.05f, DeskWidth), materials.Wood);
            foreach (int sign in new[] { -1, 1 })
            {
                Shapes.Box(booth, "DeskPanel", new Vector3(DeskX, (DeskHeight - 0.05f) * 0.5f, sign * (DeskWidth * 0.5f - 0.03f)), new Vector3(DeskDepth - 0.05f, DeskHeight - 0.05f, 0.05f), materials.DarkMetal);
            }

            var boxLocal = new Vector3(DeskX, DeskHeight + 0.11f, 0.2f);
            Shapes.Box(booth, "MoneyBox", boxLocal, new Vector3(0.25f, 0.22f, 0.35f), materials.MoneyGreen);
            Shapes.Box(booth, "MoneyBoxLid", boxLocal + new Vector3(0f, 0.12f, 0f), new Vector3(0.27f, 0.03f, 0.37f), materials.DarkMetal);
            TextMesh dollar = Labels.Create(booth, "MoneySign", "$", boxLocal + new Vector3(-0.14f, 0f, 0f), 0.03f, Color.white);
            dollar.transform.localRotation = Quaternion.Euler(0f, 90f, 0f);

            return lane.Point(CentreX + boxLocal.x, boxLocal.y, CentreZ + boxLocal.z);
        }

        /// <summary>The armchair behind the owner's feet, its front facing the desk and the door.</summary>
        static Transform BuildArmchair(Transform booth, FloorMaterials materials)
        {
            Transform chair = new GameObject(OfficeParts.Armchair).transform;
            chair.SetParent(booth, false);
            chair.localPosition = new Vector3(FeetX - ChairToFeet, 0f, 0f);
            chair.localRotation = Quaternion.Euler(0f, 90f, 0f);
            Material leather = materials.CreateLit("ArmchairLeather", new Color(0.42f, 0.11f, 0.07f), 0f, 0.55f);
            float backOffset = -SeatDepth * 0.5f - 0.08f;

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

        static void AddGlass(Transform parent, FloorMaterials materials, string name, Vector3 centre, Vector3 size)
        {
            Transform wall = Shapes.Box(parent, name, centre, size, materials.Glass);
            Shapes.DisableShadows(wall);
        }
    }
}
