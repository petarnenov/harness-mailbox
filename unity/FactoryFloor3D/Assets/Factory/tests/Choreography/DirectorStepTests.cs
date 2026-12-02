using System.Collections.Generic;
using System.Linq;
using Factory.Choreography;
using Factory.Data;
using Factory.Floor;
using NUnit.Framework;
using UnityEngine;

namespace Factory.Tests.Choreography
{
    /// <summary>Port of the enter, move, refuse and exit step tests of tests/js/factory.test.mjs onto the 3D floor, played through the director.</summary>
    public sealed class DirectorStepTests
    {
        DirectorHarness harness;

        [TearDown]
        public void DestroyDirector()
        {
            if (harness != null)
            {
                harness.Dispose();
                harness = null;
            }
        }

        static string Payload(params string[] events)
        {
            string lanes = TestData.LaneJson("s1", "alpha", "Ada") + "," + TestData.LaneJson("s2", "beta");
            string boxes = TestData.BoxJson("t1", "s1") + "," + TestData.BoxJson("t2", "s1") + "," + TestData.BoxJson("t3", "s2");
            return TestData.PayloadJson(lanes, boxes, string.Join(",", events));
        }

        static string[] ClimbTo(string stage)
        {
            if (stage == "investigating")
            {
                return new[] { TestData.EventJson("e1", "t1", "enter", "investigating") };
            }
            return new[] { TestData.EventJson("e1", "t1", "enter", "investigating"), TestData.EventJson("e2", "t1", "move", stage) };
        }

        void Replay(string payload, string taskId)
        {
            harness = new DirectorHarness();
            harness.Adopt(payload);
            harness.Replay(taskId);
        }

        Vector3 RestingSpot(int station, int slot)
        {
            return BoxSpots.At(harness.Floor.GetSlotPosition(0, FloorMetrics.StationSlot(station)), harness.Floor.Root.right, slot);
        }

        [Test]
        public void EnterStepBringsTheBoxWithTheProductOwnerToItsFirstStation()
        {
            Replay(Payload(ClimbTo("investigating")), "t1");
            Assert.IsFalse(harness.Box("t1").Visible, "a replayed task starts with no box on the belt");

            harness.Pump(0.1f);
            Transform ownerAnchor = harness.CarryAnchorOf("Robot_ProductOwner");
            Assert.IsTrue(harness.Box("t1").Visible);
            Assert.AreSame(ownerAnchor, harness.Find("Box_t1").parent, "the product owner carries the box");

            Assert.IsTrue(harness.PumpUntil(() => harness.FinishedSteps == 1, 3f));
            Assert.AreNotSame(ownerAnchor, harness.Find("Box_t1").parent, "the box is set down");
            Assert.AreEqual(0f, Vector3.Distance(RestingSpot(0, 0), harness.Box("t1").WorldPosition), 1e-3f);
            Assert.AreEqual(0f, Vector3.Distance(harness.Floor.Lanes[0].InGate.Stand.Position, harness.Find("Robot_ProductOwner").position), 1e-3f, "the owner is back at the gate");
        }

        [Test]
        public void MoveStepRidesTheConveyorToTheNamedStation()
        {
            Replay(Payload(ClimbTo("implementation")), "t1");
            Assert.IsTrue(harness.PumpUntil(() => harness.FinishedSteps == 1, 3f));

            harness.Pump(0.3f);
            float midway = harness.Box("t1").WorldPosition.x;
            Assert.Greater(midway, RestingSpot(0, 0).x + 0.05f);
            Assert.Less(midway, RestingSpot(1, 0).x - 0.05f);

            Assert.IsTrue(harness.PumpUntil(() => harness.FinishedSteps == 2, 3f));
            Assert.AreEqual(0f, Vector3.Distance(RestingSpot(1, 0), harness.Box("t1").WorldPosition), 1e-3f);
            Assert.AreEqual(0f, Vector3.Distance(harness.Floor.Lanes[0].GetStationAnchor(0).Position, harness.Find("Robot_Worker").position), 1e-3f, "the worker is back at its post");
        }

        [TestCase("g1", "investigating", true)]
        [TestCase("g1", "verification", true)]
        [TestCase("g2", "investigating", false)]
        [TestCase("g2", "verification", false)]
        [TestCase("report", "investigating", true)]
        [TestCase("report", "implementation", true)]
        [TestCase("report", "review", false)]
        [TestCase("report", "verification", false)]
        public void RefuseStepRidesToTheCheckpointOfItsGateAndBackToTheRobotItCameFrom(string gate, string stage, bool atFirstCheckpoint)
        {
            string[] events = ClimbTo(stage).Concat(new[] { TestData.EventJson("e3", "t1", "refuse", stage, gate) }).ToArray();
            Replay(Payload(events), "t1");
            int climbSteps = events.Length - 1;
            Assert.IsTrue(harness.PumpUntil(() => harness.FinishedSteps == climbSteps, 6f));
            int station = FactoryAdvance.StationIndex(stage);
            Vector3 resting = RestingSpot(station, 0);
            LaneAnchors lane = harness.Floor.Lanes[0];
            Vector3 gateSpot = BoxSpots.At((atFirstCheckpoint ? lane.G1 : lane.G2).Position, harness.Floor.Root.right, 0);

            bool firstAlarmSeen = false;
            bool secondAlarmSeen = false;
            bool markerSeen = false;
            float closestToGate = float.MaxValue;
            Assert.IsTrue(harness.PumpUntil(() =>
            {
                firstAlarmSeen |= lane.G1.RedLight.enabled;
                secondAlarmSeen |= lane.G2.RedLight.enabled;
                markerSeen |= harness.Find("RefuseMarker").gameObject.activeSelf;
                closestToGate = Mathf.Min(closestToGate, Vector3.Distance(gateSpot, harness.Box("t1").WorldPosition));
                return harness.FinishedSteps == events.Length;
            }, 3f));

            Assert.AreEqual(atFirstCheckpoint, firstAlarmSeen, "G1 alarm");
            Assert.AreEqual(!atFirstCheckpoint, secondAlarmSeen, "G2 alarm");
            Assert.IsTrue(markerSeen, "the red cross flashes over the refused box");
            Assert.Less(closestToGate, 0.05f, "the box reaches the checkpoint");
            Assert.IsFalse(lane.G1.RedLight.enabled || lane.G2.RedLight.enabled, "the alarm is off again");
            Assert.IsFalse(harness.Find("RefuseMarker").gameObject.activeSelf);
            Assert.AreEqual(0f, Vector3.Distance(resting, harness.Box("t1").WorldPosition), 1e-3f, "the box is back at its own slot");
            Assert.IsTrue(harness.Box("t1").Visible, "a refused box stays on the belt");
        }

        [Test]
        public void RefuseMakesTheOwnerRageAndTakesRedMoneyOutOfTheMoneyBox()
        {
            Replay(Payload(ClimbTo("investigating").Concat(new[] { TestData.EventJson("e2", "t1", "refuse", "investigating", "g1") }).ToArray()), "t1");
            Assert.IsTrue(harness.PumpUntil(() => harness.FinishedSteps == 1, 3f));
            Transform money = harness.Find("RedMoney");

            bool notesFlew = false;
            Assert.IsTrue(harness.PumpUntil(() =>
            {
                notesFlew |= Enumerable.Range(0, money.childCount).Any(index => money.GetChild(index).gameObject.activeSelf);
                return harness.FinishedSteps == 2;
            }, 3f));

            Assert.IsTrue(notesFlew);
            Assert.IsFalse(Enumerable.Range(0, money.childCount).Any(index => money.GetChild(index).gameObject.activeSelf), "all notes have landed");
        }

        [Test]
        public void ExitStepCarriesTheBoxToTheCarTheCarLeavesAndTheBoxIsRemoved()
        {
            Replay(Payload(ClimbTo("investigating").Concat(new[] { TestData.EventJson("e2", "t1", "exit", "verification") }).ToArray()), "t1");
            Assert.IsTrue(harness.PumpUntil(() => harness.FinishedSteps == 1, 3f));
            CarAnchors car = harness.Floor.Lanes[0].Car;
            Transform box = harness.Find("Box_t1");
            Transform greenMoney = harness.Find("GreenMoney");

            bool boxOnCar = false;
            bool notesFlew = false;
            float farthestCar = 0f;
            Assert.IsTrue(harness.PumpUntil(() =>
            {
                boxOnCar |= box.parent == car.Car;
                notesFlew |= Enumerable.Range(0, greenMoney.childCount).Any(index => greenMoney.GetChild(index).gameObject.activeSelf);
                farthestCar = Mathf.Max(farthestCar, Vector3.Distance(car.Parked.Position, car.Car.position));
                return harness.FinishedSteps == 2;
            }, 3f));

            Assert.IsTrue(boxOnCar, "the box rides on the car");
            Assert.IsTrue(notesFlew, "the owner collects money");
            Assert.Greater(farthestCar, 1f, "the car drives away");
            Assert.IsFalse(harness.Box("t1").Visible, "the box is removed after the exit");
            Assert.AreEqual(0f, Vector3.Distance(harness.Floor.Lanes[0].GetStationAnchor(0).Position, harness.Find("Robot_Worker").position), 1e-3f);
        }

        [Test]
        public void TheCarIsAwayUntilABoxIsReadyToLeave()
        {
            Replay(Payload(ClimbTo("investigating").Concat(new[] { TestData.EventJson("e2", "t1", "exit", "verification") }).ToArray()), "t1");
            CarAnchors car = harness.Floor.Lanes[0].Car;
            Transform box = harness.Find("Box_t1");
            bool awayDuringEntry = true;
            Assert.IsTrue(harness.PumpUntil(() =>
            {
                awayDuringEntry &= !car.Car.gameObject.activeSelf;
                return harness.FinishedSteps == 1;
            }, 3f));

            Vector3? firstSeen = null;
            bool parkedForTheHandoff = false;
            Assert.IsTrue(harness.PumpUntil(() =>
            {
                if (car.Car.gameObject.activeSelf && firstSeen == null)
                {
                    firstSeen = car.Car.position;
                }
                parkedForTheHandoff |= box.parent == car.Car && Vector3.Distance(car.Parked.Position, car.Car.position) < 0.05f;
                return harness.FinishedSteps == 2;
            }, 3f));

            Assert.IsTrue(awayDuringEntry, "no car while nothing is ready to leave");
            Assert.IsTrue(firstSeen.HasValue, "the car comes for the exit");
            Assert.Less(firstSeen.Value.z, car.Parked.Position.z - 5f, "from the south end of the road");
            Assert.IsTrue(parkedForTheHandoff, "it stands beside the OUT door when the box is handed over");
            Assert.IsFalse(car.Car.gameObject.activeSelf, "and is gone after it drove off");
            Assert.AreEqual(0f, Vector3.Distance(car.Depart.Position, car.Car.position), 1e-3f);
        }

        [Test]
        public void EveryStepFinishesAndIsRecordedAsPlayed()
        {
            Replay(Payload(ClimbTo("review")), "t1");

            Assert.IsTrue(harness.PumpUntil(() => harness.FinishedSteps == 2, 6f));

            CollectionAssert.AreEquivalent(new[] { "e1", "e2" }, harness.Playback.PlayedIds);
            Assert.IsFalse(harness.PlayerBusy);
        }

        [Test]
        public void ANewEventAppendedDuringAReplayKeepsTheSceneAndPlaysTheRest()
        {
            string first = Payload(ClimbTo("implementation"));
            string longer = Payload(ClimbTo("implementation").Concat(new[] { TestData.EventJson("e3", "t1", "exit", "verification") }).ToArray());
            Replay(first, "t1");
            object sceneBefore = harness.Scene;

            harness.Adopt(longer);

            Assert.AreSame(sceneBefore, harness.Scene, "the running replay is not rebuilt");
            Assert.IsTrue(harness.PumpUntil(() => harness.FinishedSteps == 3, 8f));
            Assert.IsFalse(harness.Box("t1").Visible, "the appended exit played");
        }

        [Test]
        public void ARefreshAfterTheReplayFinishedRebuildsAndAnimatesOnlyTheNewEvent()
        {
            Replay(Payload(ClimbTo("implementation")), "t1");
            Assert.IsTrue(harness.PumpUntil(() => harness.FinishedSteps == 2, 6f));
            object sceneBefore = harness.Scene;

            harness.Adopt(Payload(ClimbTo("implementation").Concat(new[] { TestData.EventJson("e3", "t1", "exit", "verification") }).ToArray()));

            Assert.AreNotSame(sceneBefore, harness.Scene);
            Assert.AreEqual(2, harness.FinishedSteps, "the played events are not played again");
            Assert.IsTrue(harness.Box("t1").Visible, "the box is already at its station before the new event");
            Assert.AreEqual(0f, Vector3.Distance(RestingSpot(1, 0), harness.Box("t1").WorldPosition), 1e-3f);
            Assert.IsTrue(harness.PumpUntil(() => harness.FinishedSteps == 3, 6f));
            Assert.IsFalse(harness.Box("t1").Visible);
        }
    }
}
