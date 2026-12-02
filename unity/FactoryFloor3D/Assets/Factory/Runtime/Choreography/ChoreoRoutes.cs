using System.Collections.Generic;
using Factory.Floor;
using UnityEngine;

namespace Factory.Choreography
{
    /// <summary>Walking routes that stay in the aisles and cross the belt only beyond the IN gate or the OUT door.</summary>
    public static class ChoreoRoutes
    {
        /// <summary>North-aisle route between two station slots.</summary>
        public static Vector3[] Aisle(FloorLayoutResult floor, int laneIndex, int fromStation, int toStation)
        {
            return floor.GetAisleRoute(laneIndex, FloorMetrics.StationSlot(fromStation), FloorMetrics.StationSlot(toStation), AisleSide.North);
        }

        /// <summary>From the IN gate to a station: around the belt start into the north aisle, then along it.</summary>
        public static Vector3[] Entry(FloorLayoutResult floor, int laneIndex, int station)
        {
            Vector3 crossing = floor.GetCrossingPoints(laneIndex, BeltEnd.Start)[1];
            Vector3[] aisle = floor.GetAisleRoute(laneIndex, 0, FloorMetrics.StationSlot(station), AisleSide.North);
            return Join(new[] { crossing }, aisle);
        }

        /// <summary>From a station to the OUT door: along the north aisle, around the belt end, to the door stand.</summary>
        public static Vector3[] Exit(FloorLayoutResult floor, int laneIndex, int station, Vector3 doorStand)
        {
            Vector3 crossing = floor.GetCrossingPoints(laneIndex, BeltEnd.End)[1];
            Vector3[] aisle = floor.GetAisleRoute(laneIndex, FloorMetrics.StationSlot(station), FloorMetrics.SlotCount - 1, AisleSide.North);
            return Join(aisle, new[] { crossing, doorStand });
        }

        /// <summary>The same route walked backwards and ending exactly at the destination.</summary>
        public static Vector3[] Back(IReadOnlyList<Vector3> route, Vector3 destination)
        {
            var back = new List<Vector3>(route.Count + 1);
            for (int index = route.Count - 1; index >= 0; index--)
            {
                back.Add(route[index]);
            }
            back.Add(destination);
            return back.ToArray();
        }

        static Vector3[] Join(Vector3[] first, Vector3[] second)
        {
            var joined = new Vector3[first.Length + second.Length];
            first.CopyTo(joined, 0);
            second.CopyTo(joined, first.Length);
            return joined;
        }
    }
}
