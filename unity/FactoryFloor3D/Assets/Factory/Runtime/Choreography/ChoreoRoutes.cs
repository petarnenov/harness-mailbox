using System.Collections.Generic;
using Factory.Floor;
using UnityEngine;

namespace Factory.Choreography
{
    /// <summary>Walking routes that go around every object and every other robot's post.</summary>
    public static class ChoreoRoutes
    {
        /// <summary>From where the walker stands to the free spot nearest to the target, around objects and other robots.</summary>
        public static Vector3[] Walk(WalkGrid walks, Vector3 from, Vector3 to, object walker)
        {
            return walks.FindPath(from, to, walker);
        }

        /// <summary>Where a station's crew stands in the north aisle; a visitor ends beside the crew, never on it.</summary>
        public static Vector3 StationPost(FloorLayoutResult floor, int laneIndex, int station)
        {
            return floor.Lanes[laneIndex].GetStationAnchor(station).Position;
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
    }
}
