using System.Collections.Generic;
using System.Linq;
using Factory.Choreography;
using Factory.Floor;
using Factory.Robots;
using NUnit.Framework;
using UnityEngine;

namespace Factory.Tests.Choreography
{
    /// <summary>Every walk on a three-lane floor keeps clear of every object and of every other robot's post.</summary>
    public sealed class RouteClearanceTests
    {
        const int LaneCount = 3;
        DirectorHarness harness;
        List<Bounds> objects;

        [SetUp]
        public void BuildScene()
        {
            harness = new DirectorHarness();
            string lanes = string.Join(",", Enumerable.Range(1, LaneCount).Select(index => TestData.LaneJson("s" + index, "p" + index)));
            harness.Adopt(TestData.PayloadJson(lanes, TestData.BoxJson("t1", "s1"), string.Empty));
            objects = Clearance.StandingObjects(harness.Floor.Container.transform);
        }

        [TearDown]
        public void DestroyScene()
        {
            harness.Dispose();
        }

        FactoryScene Scene => harness.Scene;

        IEnumerable<Vector3> PostsBut(RobotActor walker)
        {
            return Scene.Cast.Posted().Where(robot => robot != walker).Select(robot => robot.Home);
        }

        void AssertClear(IReadOnlyList<Vector3> walk, RobotActor walker, string what)
        {
            Clearance.AssertWalkIsClear(walk, objects, PostsBut(walker), what);
            Clearance.AssertWalkIsClear(ChoreoRoutes.Back(walk, walker.Home), objects, PostsBut(walker), what + " (back)");
        }

        [Test]
        public void EveryStepWalkKeepsClearOfObjectsAndOtherRobots()
        {
            for (int lane = 0; lane < LaneCount; lane++)
            {
                LaneCast cast = Scene.Cast.Lanes[lane];
                for (int station = 0; station < FloorMetrics.StationCount; station++)
                {
                    Vector3 post = ChoreoRoutes.StationPost(Scene.Floor, lane, station);
                    RobotActor owner = cast.ProductOwner;
                    AssertClear(ChoreoRoutes.Walk(Scene.Walks, owner.Home, post, owner), owner, "lane " + lane + " entry to " + station);

                    RobotActor lead = cast.Lead(station);
                    for (int target = 0; target < FloorMetrics.StationCount; target++)
                    {
                        if (target == station)
                        {
                            continue;
                        }
                        Vector3 targetPost = ChoreoRoutes.StationPost(Scene.Floor, lane, target);
                        AssertClear(ChoreoRoutes.Walk(Scene.Walks, lead.Home, targetPost, lead), lead, "lane " + lane + " move " + station + "->" + target);
                    }

                    Vector3 door = cast.Anchors.OutDoor.Stand.Position;
                    Vector3[] exit = ChoreoRoutes.Walk(Scene.Walks, lead.Home, door, lead);
                    Assert.Less(Vector3.Distance(door, exit[exit.Length - 1]), 0.15f, "the exit reaches the OUT door");
                    AssertClear(exit, lead, "lane " + lane + " exit from " + station);
                }
            }
        }

        [Test]
        public void EveryBossTourKeepsClearOfObjectsAndOtherRobots()
        {
            RobotActor boss = Scene.Cast.OfficeOwner;
            foreach (LaneCast lane in Scene.Cast.Lanes)
            {
                for (int station = 0; station < FloorMetrics.StationCount; station++)
                {
                    List<Vector3[]> legs = Scene.Boss.PlanTour(new[] { lane.Lead(station) });
                    foreach (Vector3[] leg in legs)
                    {
                        Clearance.AssertWalkIsClear(leg, objects, PostsBut(boss), "tour to lane " + lane.Index + " station " + station);
                    }
                }
            }
            var everyLane = Scene.Cast.Lanes.Select(lane => lane.Lead(3)).ToList();
            foreach (Vector3[] leg in Scene.Boss.PlanTour(everyLane))
            {
                Clearance.AssertWalkIsClear(leg, objects, PostsBut(boss), "tour over every lane");
            }
        }

        [Test]
        public void TheSecretarysWalksKeepClearOfObjectsAndRobots()
        {
            RobotActor secretary = Scene.Cast.Secretary;
            Vector3[] pathIn = Scene.Visit.PathIn();
            Vector3[] toKickSpot = Scene.Visit.PathToKickSpot(pathIn[pathIn.Length - 1]);
            Vector3[] pathOut = Scene.Visit.PathOut(Scene.Visit.Landing);

            Clearance.AssertWalkIsClear(pathIn, objects, PostsBut(secretary), "her walk in");
            Clearance.AssertWalkIsClear(toKickSpot, objects, PostsBut(secretary), "her walk out to the kick spot");
            Clearance.AssertWalkIsClear(pathOut, objects, PostsBut(secretary), "her walk away");
            Assert.Less(Vector3.Distance(Scene.Floor.Office.Visitor.Position, pathIn[pathIn.Length - 1]), 0.15f, "she reaches the owner's side");
            Assert.Less(Vector3.Distance(Scene.Floor.Office.KickSpot.Position, toKickSpot[toKickSpot.Length - 1]), 0.15f, "she reaches the kick spot");
            Assert.Less(Vector3.Distance(secretary.Home, pathOut[pathOut.Length - 1]), 0.15f, "she gets back to the far end");
        }

        [Test]
        public void TheFlightAndTheFallKeepClear()
        {
            RobotActor secretary = Scene.Cast.Secretary;
            OfficeAnchors office = Scene.Floor.Office;
            Vector3 forward = office.KickSpot.Rotation * Vector3.forward;
            Vector3 bodyEnd = Scene.Visit.Landing + forward * 0.8f;

            Assert.IsTrue(Scene.Walks.IsFree(Scene.Visit.Landing, secretary), "she lands on free floor");
            Clearance.AssertWalkIsClear(new[] { office.KickSpot.Position, bodyEnd }, objects, PostsBut(secretary), "her flight and her body lying");
        }

        [Test]
        public void TheOwnersWalkOutAndBackKeepsClearOfObjectsAndRobots()
        {
            RobotActor boss = Scene.Cast.OfficeOwner;
            Vector3[] walkOut = Scene.Visit.OwnerPathOut();
            Vector3[] walkBack = Scene.Visit.OwnerPathBack(walkOut[walkOut.Length - 1]);

            Clearance.AssertWalkIsClear(walkOut, objects, PostsBut(boss), "the owner's walk out");
            Clearance.AssertWalkIsClear(walkBack, objects, PostsBut(boss), "the owner's walk back");
            Assert.Less(Vector3.Distance(Scene.Visit.OwnerKickStand, walkOut[walkOut.Length - 1]), 0.15f, "it reaches the spot behind her");
            Assert.Less(Vector3.Distance(boss.Home, walkBack[walkBack.Length - 1]), 1e-4f, "and its armchair");
        }
    }
}
