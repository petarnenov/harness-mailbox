using System.Collections.Generic;
using UnityEngine;

namespace Factory.Floor
{
    /// <summary>
    /// Pure waypoint routes (floor-root local space) that keep robots in the aisles.
    /// The belt is only crossed at its two ends, beyond the IN gate and the OUT door.
    /// </summary>
    public static class AisleRoutes
    {
        /// <summary>One waypoint per slot from fromSlot to toSlot (inclusive) on the aisle centre line.</summary>
        public static Vector3[] Along(int laneIndex, int fromSlot, int toSlot, AisleSide side)
        {
            int from = FloorMetrics.ClampSlot(fromSlot);
            int to = FloorMetrics.ClampSlot(toSlot);
            int direction = to >= from ? 1 : -1;
            var route = new Vector3[Mathf.Abs(to - from) + 1];
            float z = FloorMetrics.AisleZ(laneIndex, side);
            for (int i = 0; i < route.Length; i++)
            {
                route[i] = new Vector3(FloorMetrics.SlotX(from + i * direction), 0f, z);
            }
            return route;
        }

        /// <summary>Route between two sides: along the aisle, over the nearer belt end, along the other aisle.</summary>
        public static Vector3[] Across(int laneIndex, int fromSlot, AisleSide fromSide, int toSlot, AisleSide toSide)
        {
            if (fromSide == toSide)
            {
                return Along(laneIndex, fromSlot, toSlot, fromSide);
            }

            BeltEnd end = NearerEnd(fromSlot, toSlot);
            int endSlot = end == BeltEnd.Start ? 0 : FloorMetrics.SlotCount - 1;
            float crossingX = FloorMetrics.CrossingX(end);

            var route = new List<Vector3>(Along(laneIndex, fromSlot, endSlot, fromSide));
            route.Add(new Vector3(crossingX, 0f, FloorMetrics.AisleZ(laneIndex, fromSide)));
            route.Add(new Vector3(crossingX, 0f, FloorMetrics.AisleZ(laneIndex, toSide)));
            route.AddRange(Along(laneIndex, endSlot, toSlot, toSide));
            return route.ToArray();
        }

        public static BeltEnd NearerEnd(int fromSlot, int toSlot)
        {
            int from = FloorMetrics.ClampSlot(fromSlot);
            int to = FloorMetrics.ClampSlot(toSlot);
            int viaStart = from + to;
            int viaEnd = 2 * (FloorMetrics.SlotCount - 1) - from - to;
            return viaStart <= viaEnd ? BeltEnd.Start : BeltEnd.End;
        }

        /// <summary>The two points where a belt end may be crossed: south aisle first, north aisle second.</summary>
        public static Vector3[] CrossingPoints(int laneIndex, BeltEnd end)
        {
            float x = FloorMetrics.CrossingX(end);
            return new[]
            {
                new Vector3(x, 0f, FloorMetrics.AisleZ(laneIndex, AisleSide.South)),
                new Vector3(x, 0f, FloorMetrics.AisleZ(laneIndex, AisleSide.North))
            };
        }
    }
}
