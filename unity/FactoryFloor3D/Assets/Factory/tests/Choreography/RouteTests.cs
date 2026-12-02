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

        [SetUp]
        public void BuildFloor()
        {
            fixture = new FloorFixture(LaneCount, FloorTheme.Light, new Vector3(12f, 0f, -4f));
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

        void AssertWalkAvoidsTheBelts(Vector3 start, IReadOnlyList<Vector3> route, string what)
        {
            Vector3 previous = start;
            foreach (Vector3 point in route)
            {
                for (int sample = 0; sample <= SamplesPerSegment; sample++)
                {
                    Vector3 onSegment = Vector3.Lerp(previous, point, sample / (float)SamplesPerSegment);
                    Assert.IsFalse(InsideAnyBelt(onSegment), what + " runs over a belt at " + onSegment);
                }
                previous = point;
            }
        }

        void AssertSideStepsHappenBeyondTheBeltEnds(Vector3 start, IReadOnlyList<Vector3> route, string what)
        {
            Vector3 previous = start;
            foreach (Vector3 point in route)
            {
                bool crossesAisles = Mathf.Abs(point.z - previous.z) > 0.2f;
                if (crossesAisles)
                {
                    float fromX = previous.x - fixture.Root.position.x;
                    float toX = point.x - fixture.Root.position.x;
                    bool beforeStart = fromX < 0f && toX < 0f;
                    bool beyondEnd = fromX > FloorMetrics.BeltLength && toX > FloorMetrics.BeltLength;
                    Assert.IsTrue(beforeStart || beyondEnd, what + " changes aisle in the middle of the belt");
                }
                previous = point;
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
                        Vector3[] aisle = ChoreoRoutes.Aisle(fixture.Floor, lane, from, to);
                        string name = "lane " + lane + " aisle " + from + "->" + to;
                        AssertWalkAvoidsTheBelts(stationStart, aisle, name);
                        AssertSideStepsHappenBeyondTheBeltEnds(stationStart, aisle, name);
                        foreach (Vector3 point in aisle)
                        {
                            Assert.AreEqual(fixture.Root.position.z + FloorMetrics.AisleZ(lane, AisleSide.North), point.z, 1e-4f, name + " stays in the north aisle");
                        }
                    }

                    Vector3[] entry = ChoreoRoutes.Entry(fixture.Floor, lane, from);
                    Vector3 gateStand = anchors.InGate.Stand.Position;
                    AssertWalkAvoidsTheBelts(gateStand, entry, "lane " + lane + " entry to " + from);
                    AssertSideStepsHappenBeyondTheBeltEnds(gateStand, entry, "lane " + lane + " entry to " + from);

                    Vector3 doorStand = anchors.OutDoor.Stand.Position;
                    Vector3[] exit = ChoreoRoutes.Exit(fixture.Floor, lane, from, doorStand);
                    AssertWalkAvoidsTheBelts(stationStart, exit, "lane " + lane + " exit from " + from);
                    AssertSideStepsHappenBeyondTheBeltEnds(stationStart, exit, "lane " + lane + " exit from " + from);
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
            Vector3[] around = fixture.Floor.GetCrossingRoute(1, 2, AisleSide.North, 3, AisleSide.South);
            AssertWalkAvoidsTheBelts(northStation, around, "the crossing route");
        }

        [Test]
        public void EntryStartsAtTheNorthCrossingBeforeTheGateAndEndsAtTheStationSlot()
        {
            Vector3[] entry = ChoreoRoutes.Entry(fixture.Floor, 0, 2);
            Vector3 crossing = fixture.Floor.GetCrossingPoints(0, BeltEnd.Start)[1];

            Assert.AreEqual(0f, Vector3.Distance(crossing, entry[0]), 1e-4f);
            Assert.AreEqual(fixture.Root.position.x + FloorMetrics.SlotX(FloorMetrics.StationSlot(2)), entry[entry.Length - 1].x, 1e-4f);
            Assert.AreEqual(1 + FloorMetrics.StationSlot(2) + 1, entry.Length);
        }

        [Test]
        public void ExitEndsAtTheDoorStandAfterTheNorthCrossingBeyondTheBeltEnd()
        {
            Vector3 doorStand = fixture.Floor.Lanes[0].OutDoor.Stand.Position;

            Vector3[] exit = ChoreoRoutes.Exit(fixture.Floor, 0, 1, doorStand);

            Assert.AreEqual(0f, Vector3.Distance(doorStand, exit[exit.Length - 1]), 1e-4f);
            Assert.AreEqual(0f, Vector3.Distance(fixture.Floor.GetCrossingPoints(0, BeltEnd.End)[1], exit[exit.Length - 2]), 1e-4f);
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
