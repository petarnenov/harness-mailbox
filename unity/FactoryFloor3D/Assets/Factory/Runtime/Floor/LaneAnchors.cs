using UnityEngine;

namespace Factory.Floor
{
    /// <summary>A checkpoint (G1 or G2): the barrier arm, the red light and where the inspector stands.</summary>
    public sealed class GateAnchors
    {
        Material lampMaterial;

        /// <summary>World position of the checkpoint on the belt.</summary>
        public Vector3 Position { get; internal set; }
        /// <summary>Beside the belt in the north aisle, facing the belt.</summary>
        public FloorAnchor Inspector { get; internal set; }
        /// <summary>The barrier bar across the belt; raise or lower it to animate.</summary>
        public Transform Arm { get; internal set; }
        public Light RedLight { get; internal set; }
        public Renderer RedLamp { get; internal set; }

        internal void BindLamp(Material material)
        {
            lampMaterial = material;
        }

        public void SetAlarm(bool on)
        {
            if (RedLight != null)
            {
                RedLight.enabled = on;
            }
            if (lampMaterial == null)
            {
                return;
            }
            if (on)
            {
                FloorMaterials.SetEmission(lampMaterial, new Color(1f, 0.1f, 0.05f) * 3f);
            }
            else
            {
                FloorMaterials.ClearEmission(lampMaterial);
            }
        }
    }

    /// <summary>The IN gate or the OUT door at a belt end.</summary>
    public sealed class PortalAnchors
    {
        /// <summary>World position on the belt axis at the portal.</summary>
        public Vector3 Position { get; internal set; }
        /// <summary>On the belt axis just outside the portal, facing it.</summary>
        public FloorAnchor Stand { get; internal set; }
        /// <summary>The curtain (IN) or door leaf (OUT) to animate.</summary>
        public Transform Panel { get; internal set; }
    }

    /// <summary>The lane's car: away (hidden) until a box is ready to leave, then it comes along the road to the OUT door.</summary>
    public sealed class CarAnchors
    {
        public Transform Car { get; internal set; }
        /// <summary>Where the car stops beside the OUT door to take a box, facing +Z along the road.</summary>
        public FloorAnchor Parked { get; internal set; }
        /// <summary>Where the car comes from: the road's south end, beyond the floor.</summary>
        public FloorAnchor Arrive { get; internal set; }
        /// <summary>Where the car drives off to and disappears: the road's north end, short of the north wall.</summary>
        public FloorAnchor Depart { get; internal set; }
    }

    public sealed class OfficeAnchors
    {
        public Transform Booth { get; internal set; }
        /// <summary>Outside the booth door, facing in.</summary>
        public FloorAnchor Entrance { get; internal set; }
        /// <summary>Behind the desk inside the booth, facing it.</summary>
        public FloorAnchor Desk { get; internal set; }
        /// <summary>The big armchair behind the desk that the office owner sits in.</summary>
        public Transform Armchair { get; internal set; }
        /// <summary>Beside the seated owner, facing it: where a visitor stands.</summary>
        public FloorAnchor Visitor { get; internal set; }
        /// <summary>Far away at the east end of the office aisle, just before the road: where the secretary comes from.</summary>
        public FloorAnchor SecretaryStart { get; internal set; }
        /// <summary>On the aisle in front of the office, facing away from it: where the secretary is kicked for all to see.</summary>
        public FloorAnchor KickSpot { get; internal set; }
        /// <summary>World centre of the door gap, at floor level.</summary>
        public Vector3 Doorway { get; internal set; }
        /// <summary>The sliding door leaves, closed in the gap.</summary>
        public Transform[] DoorLeaves { get; internal set; }
        /// <summary>Per leaf, the local offset from closed to fully open.</summary>
        public Vector3[] DoorOpenOffsets { get; internal set; }
        public Vector3 MoneyBox { get; internal set; }
    }

    public sealed class LaneAnchors
    {
        internal static readonly Color FreeSignColor = FloorMaterials.Rgb(0x2e7d32);
        static readonly Color BusySignColor = FloorMaterials.Rgb(0xc62828);

        Material signMaterial;

        internal LaneAnchors(int index, string id, string label)
        {
            Index = index;
            Id = id;
            Label = label;
        }

        public int Index { get; }
        public string Id { get; }
        public string Label { get; }
        public Transform Root { get; internal set; }
        public BeltScroller Scroller { get; internal set; }
        public TextMesh LabelText { get; internal set; }

        /// <summary>World positions of the 6 slots on top of the belt.</summary>
        public Vector3[] SlotPositions { get; internal set; }
        /// <summary>Where the robot of station 0..3 stands (north aisle, at slots 0, 2, 3, 5).</summary>
        public FloorAnchor[] StationAnchors { get; internal set; }
        public GateAnchors G1 { get; internal set; }
        public GateAnchors G2 { get; internal set; }
        public PortalAnchors InGate { get; internal set; }
        public PortalAnchors OutDoor { get; internal set; }
        public CarAnchors Car { get; internal set; }
        /// <summary>Whether the lane's name sign shows its worker as busy (red); a fresh floor's signs are free (green).</summary>
        public bool Busy { get; private set; }

        internal void BindSign(Material material)
        {
            signMaterial = material;
        }

        /// <summary>Colours the name sign board red while the worker is busy and green while it is free.</summary>
        public void SetBusy(bool busy)
        {
            Busy = busy;
            if (signMaterial != null && signMaterial.HasProperty("_BaseColor"))
            {
                signMaterial.SetColor("_BaseColor", busy ? BusySignColor : FreeSignColor);
            }
        }

        public Vector3 GetSlotPosition(int slot)
        {
            return SlotPositions[FloorMetrics.ClampSlot(slot)];
        }

        public FloorAnchor GetStationAnchor(int stationIndex)
        {
            return StationAnchors[stationIndex];
        }
    }
}
