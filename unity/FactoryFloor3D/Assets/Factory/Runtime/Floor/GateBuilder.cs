using UnityEngine;

namespace Factory.Floor
{
    /// <summary>G1 and G2 checkpoints, the IN gate and the OUT door.</summary>
    internal static class GateBuilder
    {
        const float PostOffsetZ = 0.78f;
        const float ArmHeight = 1.55f;
        const float LabelCharacterSize = 0.05f;

        public static GateAnchors BuildCheckpoint(LaneContext lane, int slot, string name)
        {
            FloorMaterials materials = lane.Materials;
            float x = FloorMetrics.SlotX(slot);
            Transform parent = new GameObject(name).transform;
            parent.SetParent(lane.Root, false);

            foreach (int sign in new[] { -1, 1 })
            {
                Shapes.Box(parent, "Post", new Vector3(x, 0.75f, sign * PostOffsetZ), new Vector3(0.14f, 1.5f, 0.14f), materials.Hazard);
            }
            Transform arm = Shapes.Box(parent, "Arm", new Vector3(x, ArmHeight, 0f), new Vector3(0.1f, 0.1f, 2f * PostOffsetZ), materials.Hazard);

            Material lampMaterial = materials.CreateEmissive(name + "Lamp", ColorFromHex(0x300808), ColorFromHex(0xff1a0d), 0f);
            Transform lamp = Shapes.Sphere(parent, "RedLamp", new Vector3(x, 1.62f, PostOffsetZ), 0.18f, lampMaterial);
            Light redLight = CreateRedLight(lamp);

            Labels.Create(parent, name + "Label", name, new Vector3(x, 1.95f, 0f), LabelCharacterSize, Color.white);

            var anchors = new GateAnchors
            {
                Position = lane.Point(x, FloorMetrics.BeltTopHeight, 0f),
                Inspector = lane.Anchor(x, FloorMetrics.AisleOffset(AisleSide.North), 180f),
                Arm = arm,
                RedLight = redLight,
                RedLamp = lamp.GetComponent<Renderer>()
            };
            anchors.BindLamp(lampMaterial);
            return anchors;
        }

        public static PortalAnchors BuildInGate(LaneContext lane)
        {
            FloorMaterials materials = lane.Materials;
            float x = FloorMetrics.InGateX;
            Transform parent = new GameObject("InGate").transform;
            parent.SetParent(lane.Root, false);

            BuildFrame(parent, materials, x, 1.4f);
            Transform curtain = Shapes.Box(parent, "Curtain", new Vector3(x, 1.15f, 0f), new Vector3(0.03f, 0.5f, 1.2f), materials.Rubber);
            Labels.Create(parent, "InLabel", "IN", new Vector3(x, 1.65f, -0.1f), LabelCharacterSize, Color.white);

            return new PortalAnchors
            {
                Position = lane.Point(x, FloorMetrics.BeltTopHeight, 0f),
                Stand = lane.Anchor(-FloorMetrics.EndCrossingOffset + 0.2f, 0f, 90f),
                Panel = curtain
            };
        }

        public static PortalAnchors BuildOutDoor(LaneContext lane)
        {
            FloorMaterials materials = lane.Materials;
            float x = FloorMetrics.OutDoorX;
            Transform parent = new GameObject("OutDoor").transform;
            parent.SetParent(lane.Root, false);

            BuildFrame(parent, materials, x, 1.7f);
            Transform leaf = Shapes.Box(parent, "DoorLeaf", new Vector3(x, 1.15f, 0f), new Vector3(0.05f, 0.7f, 1.3f), materials.Steel);
            Labels.Create(parent, "OutLabel", "OUT", new Vector3(x, 1.95f, -0.1f), LabelCharacterSize, Color.white);

            return new PortalAnchors
            {
                Position = lane.Point(x, FloorMetrics.BeltTopHeight, 0f),
                Stand = lane.Anchor(FloorMetrics.BeltLength + FloorMetrics.EndCrossingOffset - 0.2f, 0f, -90f),
                Panel = leaf
            };
        }

        static void BuildFrame(Transform parent, FloorMaterials materials, float x, float height)
        {
            const float frameOffsetZ = 0.75f;
            foreach (int sign in new[] { -1, 1 })
            {
                Shapes.Box(parent, "FramePost", new Vector3(x, height * 0.5f, sign * frameOffsetZ), new Vector3(0.14f, height, 0.14f), materials.DarkMetal);
            }
            Shapes.Box(parent, "FrameBeam", new Vector3(x, height + 0.07f, 0f), new Vector3(0.14f, 0.14f, 2f * frameOffsetZ + 0.14f), materials.DarkMetal);
        }

        static Light CreateRedLight(Transform lamp)
        {
            var holder = new GameObject("RedLight");
            holder.transform.SetParent(lamp, false);
            var light = holder.AddComponent<Light>();
            light.type = LightType.Point;
            light.color = new Color(1f, 0.1f, 0.05f);
            light.range = 3f;
            light.intensity = 1.5f;
            light.shadows = LightShadows.None;
            light.enabled = false;
            return light;
        }

        static Color ColorFromHex(int hex)
        {
            return FloorMaterials.Rgb(hex);
        }
    }
}
