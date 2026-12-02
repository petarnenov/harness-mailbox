using System.Collections.Generic;
using Factory.Choreography;
using Factory.Floor;
using NUnit.Framework;
using UnityEngine;

namespace Factory.Tests.Choreography
{
    public sealed class RouteTests
    {
        const int LaneCount = 3;
        const int SamplesPerSegment = 24;
        FloorFixture fixture;
        WalkGrid walks;

        [SetUp]
        public void BuildFloor()
        {
            fixture = new FloorFixture(LaneCount, FloorTheme.Light, new Vector3(12f, 0f, -4f));
            walks = WalkGrid.Build(fixture.Floor);
        }

        [TearDown]
        public void DestroyFloor()
        {
            fixture.Dispose();
        }

        bool InsideAnyBelt(Vector3 world)
        {
            Vector3 local = world - fixture.Root.position;
            for (int lane = 0; lane < LaneCount; lane++)
            {
                bool alongBelt = local.x > 0f && local.x < FloorMetrics.BeltLength;
                bool acrossBelt = Mathf.Abs(local.z - FloorMetrics.LaneZ(lane)) < FloorMetrics.BeltWidth * 0.5f;
                if (alongBelt && acrossBelt)
                {
                    return true;
                }
            }
            return false;
        }

        void AssertWalkAvoidsTheBelts(IReadOnlyList<Vector3> route, string what)
        {
            for (int index = 1; index < route.Count; index++)
            {
                for (int sample = 0; sample <= SamplesPerSegment; sample++)
                {
                    Vector3 onSegment = Vector3.Lerp(route[index - 1], route[index], sample / (float)SamplesPerSegment);
                    Assert.IsFalse(InsideAnyBelt(onSegment), what + " runs over a belt at " + onSegment);
                }
            }
        }

        [Test]
        public void PathStaysInAislesNotThroughBelt()
        {
            for (int lane = 0; lane < LaneCount; lane++)
            {
                LaneAnchors anchors = fixture.Floor.Lanes[lane];
                for (int from = 0; from < FloorMetrics.StationCount; from++)
                {
                    Vector3 stationStart = anchors.GetStationAnchor(from).Position;
                    for (int to = 0; to < FloorMetrics.StationCount; to++)
                    {
                        Vector3 target = ChoreoRoutes.StationPost(fixture.Floor, lane, to);
                        AssertWalkAvoidsTheBelts(ChoreoRoutes.Walk(walks, stationStart, target, null), "lane " + lane + " move " + from + "->" + to);
                    }

                    Vector3 gateStand = anchors.InGate.Stand.Position;
                    AssertWalkAvoidsTheBelts(ChoreoRoutes.Walk(walks, gateStand, stationStart, null), "lane " + lane + " entry to " + from);
                    Vector3 doorStand = anchors.OutDoor.Stand.Position;
                    AssertWalkAvoidsTheBelts(ChoreoRoutes.Walk(walks, stationStart, doorStand, null), "lane " + lane + " exit from " + from);
                }
            }
        }

        [Test]
        public void ACrossingBetweenAislesIsOnlyPossibleBeyondABeltEnd()
        {
            LaneAnchors lane = fixture.Floor.Lanes[1];
            Vector3 northStation = lane.GetStationAnchor(1).Position;
            Vector3 southSide = fixture.Floor.GetCrossingPoints(1, BeltEnd.Start)[0];

            Assert.IsTrue(InsideAnyBelt(Vector3.Lerp(northStation, new Vector3(northStation.x, 0f, southSide.z), 0.5f)),
                "a straight line from the north aisle to the south aisle goes through the belt");
            AssertWalkAvoidsTheBelts(ChoreoRoutes.Walk(walks, northStation, new Vector3(northStation.x, 0f, southSide.z), null), "the walk to the south aisle");
        }

        [Test]
        public void AStationPostIsWhereItsCrewStands()
        {
            Assert.AreEqual(fixture.Floor.Lanes[1].GetStationAnchor(2).Position, ChoreoRoutes.StationPost(fixture.Floor, 1, 2));
        }

        [Test]
        public void BackWalksTheSameRouteInReverseAndEndsAtTheDestination()
        {
            var route = new[] { new Vector3(1f, 0f, 0f), new Vector3(2f, 0f, 0f), new Vector3(3f, 0f, 0f) };
            Vector3 destination = new Vector3(9f, 0f, 9f);

            Vector3[] back = ChoreoRoutes.Back(route, destination);

            Assert.AreEqual(new[] { route[2], route[1], route[0], destination }, back);
        }

        [Test]
        public void BackOfAnEmptyRouteIsJustTheDestination()
        {
            Assert.AreEqual(new[] { Vector3.one }, ChoreoRoutes.Back(new Vector3[0], Vector3.one));
        }
    }
}
