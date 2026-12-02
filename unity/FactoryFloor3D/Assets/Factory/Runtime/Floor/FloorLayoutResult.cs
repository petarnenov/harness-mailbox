using System;
using System.Collections.Generic;
using UnityEngine;

namespace Factory.Floor
{
    /// <summary>The built floor: anchors for robots, route queries and ownership of generated resources.</summary>
    public sealed class FloorLayoutResult : IDisposable
    {
        readonly FloorMaterials materials;
        readonly List<LaneAnchors> lanes = new List<LaneAnchors>();

        internal FloorLayoutResult(Transform root, GameObject container, FloorMaterials materials, FloorTheme theme)
        {
            Root = root;
            Container = container;
            this.materials = materials;
            Theme = theme;
        }

        public Transform Root { get; }
        /// <summary>Parent of everything the builder created; destroyed by Dispose.</summary>
        public GameObject Container { get; }
        public FloorTheme Theme { get; private set; }
        /// <summary>World bounds of floor, walls and road.</summary>
        public Bounds Bounds { get; internal set; }
        /// <summary>World bounds of belts, aisles and stations only: no road, car or walls. The camera frames this.</summary>
        public Bounds WorkBounds { get; internal set; }
        public IReadOnlyList<LaneAnchors> Lanes => lanes;
        /// <summary>The one office of the floor, beside the first lane; null when the floor has no lanes.</summary>
        public OfficeAnchors Office { get; internal set; }

        internal void AddLane(LaneAnchors lane)
        {
            lanes.Add(lane);
        }

        public Vector3 GetSlotPosition(int laneIndex, int slot)
        {
            return Lanes[laneIndex].GetSlotPosition(slot);
        }

        /// <summary>World waypoints along one aisle, one per slot from fromSlot to toSlot. Never crosses the belt.</summary>
        public Vector3[] GetAisleRoute(int laneIndex, int fromSlot, int toSlot, AisleSide side)
        {
            RequireLane(laneIndex);
            return ToWorld(AisleRoutes.Along(laneIndex, fromSlot, toSlot, side));
        }

        /// <summary>World waypoints between aisles; the belt is crossed only beyond the IN gate or the OUT door.</summary>
        public Vector3[] GetCrossingRoute(int laneIndex, int fromSlot, AisleSide fromSide, int toSlot, AisleSide toSide)
        {
            RequireLane(laneIndex);
            return ToWorld(AisleRoutes.Across(laneIndex, fromSlot, fromSide, toSlot, toSide));
        }

        /// <summary>World points where the given belt end may be crossed: south aisle first, north aisle second.</summary>
        public Vector3[] GetCrossingPoints(int laneIndex, BeltEnd end)
        {
            RequireLane(laneIndex);
            return ToWorld(AisleRoutes.CrossingPoints(laneIndex, end));
        }

        public void ApplyTheme(FloorTheme theme)
        {
            Theme = theme;
            materials.ApplyTheme(theme);
        }

        public void Dispose()
        {
            Destroyer.Dispose(Container);
            materials.Dispose();
        }

        void RequireLane(int laneIndex)
        {
            if (laneIndex < 0 || laneIndex >= lanes.Count)
            {
                throw new ArgumentOutOfRangeException(nameof(laneIndex));
            }
        }

        Vector3[] ToWorld(Vector3[] localPoints)
        {
            var world = new Vector3[localPoints.Length];
            for (int i = 0; i < localPoints.Length; i++)
            {
                world[i] = Root.TransformPoint(localPoints[i]);
            }
            return world;
        }
    }
}
