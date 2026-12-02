using System;
using UnityEngine;

namespace Factory.Floor
{
    /// <summary>
    /// Fixed geometry of one lane. Lane i runs along +X at z = i * LanePitch.
    /// All positions are in the local space of the floor root.
    /// </summary>
    public static class FloorMetrics
    {
        public const int SlotCount = 6;
        public const int StationCount = 4;
        public const int G1Slot = 1;
        public const int G2Slot = 4;

        public const float SlotSpacing = 2.5f;
        public const float BeltLength = SlotCount * SlotSpacing;
        public const float BeltWidth = 1.2f;
        public const float AisleWidth = 1.5f;
        public const float BeltTopHeight = 0.8f;
        public const float LanePitch = 6f;

        public const float InGateX = -0.1f;
        public const float OutDoorX = BeltLength + 0.1f;
        public const float EndCrossingOffset = 1.2f;
        public const float RoadX = BeltLength + 5f;

        public static int StationSlot(int stationIndex)
        {
            switch (stationIndex)
            {
                case 0: return 0;
                case 1: return 2;
                case 2: return 3;
                case 3: return 5;
                default: throw new ArgumentOutOfRangeException(nameof(stationIndex));
            }
        }

        public static int ClampSlot(int slot)
        {
            return Mathf.Clamp(slot, 0, SlotCount - 1);
        }

        public static float SlotX(int slot)
        {
            return (slot + 0.5f) * SlotSpacing;
        }

        public static float LaneZ(int laneIndex)
        {
            return laneIndex * LanePitch;
        }

        /// <summary>Offset of the aisle centre line from the belt axis.</summary>
        public static float AisleOffset(AisleSide side)
        {
            return (int)side * (BeltWidth * 0.5f + AisleWidth * 0.5f);
        }

        public static float AisleZ(int laneIndex, AisleSide side)
        {
            return LaneZ(laneIndex) + AisleOffset(side);
        }

        public static Vector3 SlotPosition(int laneIndex, int slot)
        {
            return new Vector3(SlotX(slot), BeltTopHeight, LaneZ(laneIndex));
        }

        public static Vector3 StationPosition(int laneIndex, int stationIndex)
        {
            return new Vector3(SlotX(StationSlot(stationIndex)), 0f, AisleZ(laneIndex, AisleSide.North));
        }

        public static float CrossingX(BeltEnd end)
        {
            return end == BeltEnd.Start ? -EndCrossingOffset : BeltLength + EndCrossingOffset;
        }
    }
}
