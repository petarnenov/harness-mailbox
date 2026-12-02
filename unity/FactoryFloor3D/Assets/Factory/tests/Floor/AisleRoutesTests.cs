using Factory.Floor;
using NUnit.Framework;
using UnityEngine;

namespace Factory.Tests.Floor
{
    public sealed class AisleRoutesTests
    {
        [Test]
        public void AlongListsOneWaypointPerSlotOnTheAisleCentreLine()
        {
            Vector3[] route = AisleRoutes.Along(1, 0, 3, AisleSide.North);

            Assert.AreEqual(4, route.Length);
            for (int index = 0; index < route.Length; index++)
            {
                Assert.AreEqual(FloorMetrics.SlotX(index), route[index].x, 1e-5f);
                Assert.AreEqual(FloorMetrics.AisleZ(1, AisleSide.North), route[index].z, 1e-5f);
                Assert.AreEqual(0f, route[index].y);
            }
        }

        [Test]
        public void AlongRunsBackwardsWhenTheTargetIsBehind()
        {
            Vector3[] route = AisleRoutes.Along(0, 4, 2, AisleSide.South);

            Assert.AreEqual(new[] { FloorMetrics.SlotX(4), FloorMetrics.SlotX(3), FloorMetrics.SlotX(2) }, new[] { route[0].x, route[1].x, route[2].x });
        }

        [Test]
        public void AlongClampsSlotsToTheBelt()
        {
            Vector3[] route = AisleRoutes.Along(0, -5, 99, AisleSide.North);

            Assert.AreEqual(FloorMetrics.SlotCount, route.Length);
        }

        [Test]
        public void AlongOfOneSlotIsASinglePoint()
        {
            Assert.AreEqual(1, AisleRoutes.Along(0, 2, 2, AisleSide.North).Length);
        }

        [Test]
        public void AcrossOnTheSameSideNeverLeavesThatAisle()
        {
            Vector3[] route = AisleRoutes.Across(0, 0, AisleSide.North, 4, AisleSide.North);

            Assert.AreEqual(5, route.Length);
            foreach (Vector3 point in route)
            {
                Assert.AreEqual(FloorMetrics.AisleZ(0, AisleSide.North), point.z, 1e-5f);
            }
        }

        [Test]
        public void AcrossBetweenSidesCrossesOnlyBeyondTheNearerBeltEnd()
        {
            Vector3[] route = AisleRoutes.Across(0, 1, AisleSide.South, 2, AisleSide.North);

            int crossings = 0;
            for (int index = 1; index < route.Length; index++)
            {
                if (Mathf.Abs(route[index].z - route[index - 1].z) < 0.01f)
                {
                    continue;
                }
                crossings++;
                Assert.Less(route[index].x, 0f, "the belt is crossed outside its start");
                Assert.AreEqual(route[index - 1].x, route[index].x, 1e-5f, "the crossing is straight across");
            }
            Assert.AreEqual(1, crossings);
            Assert.AreEqual(FloorMetrics.AisleZ(0, AisleSide.South), route[0].z, 1e-5f);
            Assert.AreEqual(FloorMetrics.AisleZ(0, AisleSide.North), route[route.Length - 1].z, 1e-5f);
        }

        [TestCase(0, 1, BeltEnd.Start)]
        [TestCase(1, 2, BeltEnd.Start)]
        [TestCase(5, 4, BeltEnd.End)]
        [TestCase(4, 3, BeltEnd.End)]
        [TestCase(0, 5, BeltEnd.Start)]
        public void NearerEndPicksTheShorterDetourAndTiesGoToTheStart(int from, int to, BeltEnd expected)
        {
            Assert.AreEqual(expected, AisleRoutes.NearerEnd(from, to));
        }

        [Test]
        public void CrossingPointsListSouthThenNorthAtTheSameX()
        {
            Vector3[] start = AisleRoutes.CrossingPoints(2, BeltEnd.Start);
            Vector3[] end = AisleRoutes.CrossingPoints(2, BeltEnd.End);

            Assert.AreEqual(FloorMetrics.AisleZ(2, AisleSide.South), start[0].z, 1e-5f);
            Assert.AreEqual(FloorMetrics.AisleZ(2, AisleSide.North), start[1].z, 1e-5f);
            Assert.AreEqual(start[0].x, start[1].x);
            Assert.AreEqual(FloorMetrics.CrossingX(BeltEnd.End), end[0].x, 1e-5f);
        }
    }
}
