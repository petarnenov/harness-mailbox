using System;
using System.Collections.Generic;
using Factory.Floor;
using UnityEngine;

namespace Factory.Tests
{
    /// <summary>A built floor under its own root, destroyed with <see cref="Dispose"/>.</summary>
    internal sealed class FloorFixture : IDisposable
    {
        public readonly GameObject RootObject;
        public readonly FloorLayoutResult Floor;

        public FloorFixture(int laneCount, FloorTheme theme = FloorTheme.Light, Vector3 rootPosition = default(Vector3))
        {
            RootObject = new GameObject("TestFloorRoot");
            RootObject.transform.position = rootPosition;
            var lanes = new List<LaneSpec>();
            for (int index = 0; index < laneCount; index++)
            {
                lanes.Add(new LaneSpec("s" + (index + 1), "Lane " + (index + 1)));
            }
            Floor = FloorBuilder.Build(new FloorLayout(lanes, theme), RootObject.transform);
        }

        public Transform Root
        {
            get { return RootObject.transform; }
        }

        public void Dispose()
        {
            Floor.Dispose();
            UnityEngine.Object.DestroyImmediate(RootObject);
        }
    }
}
