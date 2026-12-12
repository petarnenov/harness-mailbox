using System;
using UnityEngine;

namespace Factory.Floor
{
    /// <summary>Builds the 3D factory floor: one conveyor lane per layout lane plus the shared environment and office.</summary>
    public static class FloorBuilder
    {
        const int MaxLabelLength = 24;
        const float LabelBoardCentreX = -3.0f;
        const float LabelBoardWidth = 2.4f;
        const float LabelHeight = 1.6f;
        const float LabelCharacterSize = 0.045f;

        public static FloorLayoutResult Build(FloorLayout layout, Transform root)
        {
            if (layout == null)
            {
                throw new ArgumentNullException(nameof(layout));
            }
            if (root == null)
            {
                throw new ArgumentNullException(nameof(root));
            }

            var container = new GameObject("Floor");
            container.transform.SetParent(root, false);
            var materials = new FloorMaterials(layout.Theme);
            var result = new FloorLayoutResult(root, container, materials, layout.Theme);
            var space = new AnchorSpace(root);

            Bounds local = EnvironmentBuilder.LocalBounds(layout.Lanes.Count);
            EnvironmentBuilder.Build(container.transform, materials, local);
            LaneContext firstLane = null;
            for (int index = 0; index < layout.Lanes.Count; index++)
            {
                var lane = new LaneContext(CreateLaneRoot(container.transform, index), space, materials, index);
                result.AddLane(BuildLane(lane, layout.Lanes[index], local));
                firstLane = firstLane ?? lane;
            }
            result.Office = BuildOffice(firstLane);
            result.Bounds = ToWorldBounds(root, local);
            result.WorkBounds = ToWorldBounds(root, EnvironmentBuilder.LocalWorkBounds(layout.Lanes.Count));
            return result;
        }

        static Transform CreateLaneRoot(Transform container, int index)
        {
            Transform laneRoot = new GameObject("Lane_" + index).transform;
            laneRoot.SetParent(container, false);
            laneRoot.localPosition = new Vector3(0f, 0f, FloorMetrics.LaneZ(index));
            return laneRoot;
        }

        static LaneAnchors BuildLane(LaneContext lane, LaneSpec spec, Bounds floorLocal)
        {
            var anchors = new LaneAnchors(lane.Index, spec.Id, spec.Label)
            {
                Root = lane.Root,
                Scroller = BeltBuilder.Build(lane),
                SlotPositions = SlotPositions(lane),
                StationAnchors = StationBuilder.Build(lane),
                G1 = GateBuilder.BuildCheckpoint(lane, FloorMetrics.G1Slot, "G1"),
                G2 = GateBuilder.BuildCheckpoint(lane, FloorMetrics.G2Slot, "G2"),
                InGate = GateBuilder.BuildInGate(lane),
                OutDoor = GateBuilder.BuildOutDoor(lane),
                Car = CarBuilder.Build(lane, floorLocal),
                LabelText = BuildLabel(lane, spec, out Material signMaterial)
            };
            anchors.BindSign(signMaterial);
            BeltBuilder.BuildAisleLines(lane);
            return anchors;
        }

        /// <summary>The floor has one office, beside the first lane; a floor without lanes has none.</summary>
        static OfficeAnchors BuildOffice(LaneContext firstLane)
        {
            return firstLane == null ? null : OfficeBuilder.Build(firstLane);
        }

        static Vector3[] SlotPositions(LaneContext lane)
        {
            var positions = new Vector3[FloorMetrics.SlotCount];
            for (int slot = 0; slot < positions.Length; slot++)
            {
                positions[slot] = lane.Point(FloorMetrics.SlotX(slot), FloorMetrics.BeltTopHeight, 0f);
            }
            return positions;
        }

        static TextMesh BuildLabel(LaneContext lane, LaneSpec spec, out Material signMaterial)
        {
            FloorMaterials materials = lane.Materials;
            Transform sign = new GameObject("LaneSign").transform;
            sign.SetParent(lane.Root, false);

            foreach (int side in new[] { -1, 1 })
            {
                Shapes.Box(sign, "SignPost", new Vector3(LabelBoardCentreX + side * (LabelBoardWidth * 0.5f - 0.1f), LabelHeight * 0.5f, 0.05f), new Vector3(0.06f, LabelHeight, 0.06f), materials.DarkMetal);
            }
            signMaterial = materials.CreateLit("LaneSign", LaneAnchors.FreeSignColor, 0f, 0.35f);
            Shapes.Box(sign, "SignBoard", new Vector3(LabelBoardCentreX, LabelHeight, 0.02f), new Vector3(LabelBoardWidth, 0.5f, 0.04f), signMaterial);
            return Labels.Create(sign, "LaneLabel", Labels.Trim(spec.Label, MaxLabelLength), new Vector3(LabelBoardCentreX, LabelHeight, -0.01f), LabelCharacterSize, Color.white);
        }

        static Bounds ToWorldBounds(Transform root, Bounds local)
        {
            var world = new Bounds(root.TransformPoint(local.min), Vector3.zero);
            foreach (int x in new[] { 0, 1 })
            {
                foreach (int y in new[] { 0, 1 })
                {
                    foreach (int z in new[] { 0, 1 })
                    {
                        Vector3 corner = new Vector3(x == 0 ? local.min.x : local.max.x, y == 0 ? local.min.y : local.max.y, z == 0 ? local.min.z : local.max.z);
                        world.Encapsulate(root.TransformPoint(corner));
                    }
                }
            }
            return world;
        }
    }
}
