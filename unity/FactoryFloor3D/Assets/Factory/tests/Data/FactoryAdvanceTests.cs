using System.Collections.Generic;
using System.Linq;
using Factory.Core;
using Factory.Data;
using NUnit.Framework;

namespace Factory.Tests.Data
{
    /// <summary>Port of the box-state rules of tests/js/factory.test.mjs (enter, move, refuse, exit, stale events, slots, checkpoints).</summary>
    public sealed class FactoryAdvanceTests
    {
        static readonly FactoryBox[] Boxes =
        {
            TestData.Box("t1", "s1"), TestData.Box("t2", "s1"), TestData.Box("t3", "s1"), TestData.Box("t4", "s2")
        };

        static FactoryBoxState StateOf(List<FactoryBoxState> state, string taskId)
        {
            return FactoryAdvance.Find(state, taskId);
        }

        static void AssertAt(FactoryBoxState box, int? station, int? slot)
        {
            Assert.AreEqual(station, box.Station, box.TaskId + " station");
            Assert.AreEqual(slot, box.Slot, box.TaskId + " slot");
        }

        [Test]
        public void InitialStateHasEveryBoxOffTheBelts()
        {
            List<FactoryBoxState> state = FactoryAdvance.InitialState(Boxes);

            Assert.AreEqual(4, state.Count);
            Assert.IsTrue(state.All(box => !box.Station.HasValue && !box.Slot.HasValue && !box.Gone));
            Assert.AreEqual("s2", StateOf(state, "t4").LaneId);
            Assert.AreEqual(0, FactoryAdvance.OnFloor(state));
        }

        [Test]
        public void EnterPutsTheBoxAtItsStationInSlotZero()
        {
            List<FactoryBoxState> state = TestData.StateAfter(Boxes, TestData.Step("t1", "enter", "review"));

            AssertAt(StateOf(state, "t1"), 2, 0);
            Assert.AreEqual(1, FactoryAdvance.OnFloor(state));
        }

        [Test]
        public void MoveShiftsTheBoxToTheNamedStation()
        {
            List<FactoryBoxState> state = TestData.StateAfter(Boxes,
                TestData.Step("t1", "enter", "investigating"), TestData.Step("t1", "move", "verification"));

            AssertAt(StateOf(state, "t1"), 3, 0);
        }

        [Test]
        public void RefuseLeavesTheBoxWhereItIs()
        {
            List<FactoryBoxState> state = TestData.StateAfter(Boxes,
                TestData.Step("t1", "enter", "implementation"), TestData.Step("t1", "refuse", "implementation", "g1"));

            AssertAt(StateOf(state, "t1"), 1, 0);
            Assert.IsFalse(StateOf(state, "t1").Gone);
        }

        [Test]
        public void ExitTakesTheBoxOffTheBeltsAsGone()
        {
            List<FactoryBoxState> state = TestData.StateAfter(Boxes,
                TestData.Step("t2", "enter", "investigating"), TestData.Step("t2", "exit", "verification"));

            FactoryBoxState box = StateOf(state, "t2");
            AssertAt(box, null, null);
            Assert.IsTrue(box.Gone);
            Assert.AreEqual("s1", box.LaneId);
            Assert.AreEqual(0, FactoryAdvance.OnFloor(state));
        }

        [Test]
        public void BoxesAtOneStationGetDifferentSlots()
        {
            List<FactoryBoxState> state = TestData.StateAfter(Boxes,
                TestData.Step("t1", "enter", "investigating"), TestData.Step("t2", "enter", "investigating"), TestData.Step("t3", "enter", "investigating"));

            Assert.AreEqual(new int?[] { 0, 1, 2 }, new[] { StateOf(state, "t1"), StateOf(state, "t2"), StateOf(state, "t3") }.Select(box => box.Slot).ToArray());
        }

        [Test]
        public void ABoxKeepsItsSlotUntilItLeavesAndTheLowestFreeSlotIsReused()
        {
            FactoryStep[] steps =
            {
                TestData.Step("t1", "enter", "investigating"), TestData.Step("t2", "enter", "investigating"),
                TestData.Step("t1", "move", "implementation"), TestData.Step("t3", "enter", "investigating")
            };

            List<FactoryBoxState> afterTwo = FactoryAdvance.StateAfter(Boxes, steps, 2);
            List<FactoryBoxState> afterThree = FactoryAdvance.StateAfter(Boxes, steps, 3);
            List<FactoryBoxState> afterFour = FactoryAdvance.StateAfter(Boxes, steps, 4);

            AssertAt(StateOf(afterTwo, "t1"), 0, 0);
            AssertAt(StateOf(afterTwo, "t2"), 0, 1);
            AssertAt(StateOf(afterTwo, "t3"), null, null);
            AssertAt(StateOf(afterThree, "t1"), 1, 0);
            AssertAt(StateOf(afterThree, "t2"), 0, 1);
            AssertAt(StateOf(afterFour, "t3"), 0, 0);
            Assert.AreEqual(2, FactoryAdvance.FreeSlot(afterTwo, "s1", 0));
            Assert.AreEqual(0, FactoryAdvance.FreeSlot(afterTwo, "s1", 3));
        }

        [Test]
        public void SlotsAreCountedPerLane()
        {
            List<FactoryBoxState> state = TestData.StateAfter(Boxes,
                TestData.Step("t1", "enter", "investigating"), TestData.Step("t4", "enter", "investigating"));

            AssertAt(StateOf(state, "t4"), 0, 0);
            Assert.AreEqual(1, FactoryAdvance.FreeSlot(state, "s1", 0));
        }

        [Test]
        public void MissingOrNegativeCountMeansNoStepsAndAnOverlongCountMeansAll()
        {
            FactoryStep[] steps = { TestData.Step("t1", "enter", "review"), TestData.Step("t1", "exit", "verification") };

            List<FactoryBoxState> negative = FactoryAdvance.StateAfter(Boxes, steps, -3);
            List<FactoryBoxState> all = FactoryAdvance.StateAfter(Boxes, steps, 99);

            Assert.IsTrue(negative.All(box => !box.Station.HasValue && !box.Gone));
            Assert.IsTrue(StateOf(all, "t1").Gone);
        }

        [TestCase("enter", false, true)]
        [TestCase("move", true, false)]
        [TestCase("refuse", true, false)]
        [TestCase("exit", true, false)]
        public void StepAppliesOnlyToABoxInTheMatchingPlace(string kind, bool needsBoxOnBelt, bool needsBoxOffBelt)
        {
            List<FactoryBoxState> offBelt = FactoryAdvance.InitialState(Boxes);
            List<FactoryBoxState> onBelt = TestData.StateAfter(Boxes, TestData.Step("t1", "enter", "investigating"));
            FactoryStep step = TestData.Step("t1", kind, "review", kind == "refuse" ? "g1" : null);

            Assert.AreEqual(needsBoxOffBelt, FactoryAdvance.StepApplies(offBelt, step));
            Assert.AreEqual(needsBoxOnBelt, FactoryAdvance.StepApplies(onBelt, step));
        }

        [Test]
        public void StepForAnUnknownTaskNeverApplies()
        {
            Assert.IsFalse(FactoryAdvance.StepApplies(FactoryAdvance.InitialState(Boxes), TestData.Step("nobody", "enter", "review")));
        }

        [TestCase("enter")]
        [TestCase("move")]
        [TestCase("refuse")]
        [TestCase("exit")]
        public void AGoneBoxAcceptsNoFurtherStep(string kind)
        {
            List<FactoryBoxState> state = TestData.StateAfter(Boxes,
                TestData.Step("t1", "enter", "investigating"), TestData.Step("t1", "exit", "verification"));

            Assert.IsFalse(FactoryAdvance.StepApplies(state, TestData.Step("t1", kind, "review", "g1")));
        }

        [Test]
        public void StaleEventsAreDroppedFromTheConsistentSteps()
        {
            var candidates = new List<FactoryStep>
            {
                TestData.Step("t1", "move", "review"),
                TestData.Step("t1", "enter", "investigating"),
                TestData.Step("t1", "enter", "review"),
                TestData.Step("t1", "refuse", "investigating", "g2"),
                TestData.Step("t1", "exit", "verification"),
                TestData.Step("t1", "move", "review"),
                TestData.Step("nobody", "enter", "review")
            };

            List<FactoryStep> kept = FactoryAdvance.ConsistentSteps(candidates, Boxes);

            Assert.AreEqual(new[] { "enter", "refuse", "exit" }, kept.Select(step => step.Kind).ToArray());
        }

        [TestCase("investigating", 0)]
        [TestCase("implementation", 1)]
        [TestCase("review", 2)]
        [TestCase("verification", 3)]
        [TestCase("attic", -1)]
        [TestCase("", -1)]
        [TestCase(null, -1)]
        public void StationIndexFollowsTheFixedStationOrder(string stage, int expected)
        {
            Assert.AreEqual(expected, FactoryAdvance.StationIndex(stage));
        }

        [Test]
        public void FindReturnsNullForAnUnknownTask()
        {
            Assert.IsNull(FactoryAdvance.Find(FactoryAdvance.InitialState(Boxes), "nobody"));
        }

        [TestCase("g1", 0, "g1")]
        [TestCase("g1", 1, "g1")]
        [TestCase("g1", 2, "g1")]
        [TestCase("g1", 3, "g1")]
        [TestCase("g2", 0, "g2")]
        [TestCase("g2", 1, "g2")]
        [TestCase("g2", 2, "g2")]
        [TestCase("g2", 3, "g2")]
        [TestCase("report", 0, "g1")]
        [TestCase("report", 1, "g1")]
        [TestCase("report", 2, "g2")]
        [TestCase("report", 3, "g2")]
        public void RefusalCheckpointNamesTheGateAndSplitsAReportAfterImplementation(string gate, int station, string expected)
        {
            Assert.AreEqual(expected, FactoryAdvance.RefusalCheckpoint(gate, station));
        }

        [Test]
        public void ReplayForcesWorkingWhateverTheLaneReports()
        {
            Assert.AreEqual("working", FactoryAdvance.LaneActivity(TestData.Lane("s1", "blocked"), true));
            Assert.AreEqual("working", FactoryAdvance.LaneActivity(TestData.Lane("s1"), true));
        }

        [TestCase("working", "working")]
        [TestCase("waiting", "waiting")]
        [TestCase("blocked", "blocked")]
        [TestCase("idle", null)]
        [TestCase(null, null)]
        public void LaneActivityIsTheReportedStatusExceptIdleAndUnknown(string status, string expected)
        {
            Assert.AreEqual(expected, FactoryAdvance.LaneActivity(TestData.Lane("s1", status), false));
        }

        [TestCase("working", false, true)]
        [TestCase("waiting", false, true)]
        [TestCase("blocked", false, true)]
        [TestCase("idle", false, false)]
        [TestCase(null, false, false)]
        [TestCase("bogus", false, false)]
        [TestCase("idle", true, true)]
        [TestCase(null, true, true)]
        public void ALaneIsBusyWhenWorkingWaitingBlockedOrReplaying(string status, bool replaying, bool expected)
        {
            FactoryLane lane = TestData.Plan(TestData.PayloadJson(
                TestData.LaneJson("s1", "alpha", "Ada", status == null ? null : TestData.StatusJson(status)), string.Empty, string.Empty)).Lanes[0];

            Assert.AreEqual(expected, FactoryAdvance.LaneBusy(lane, replaying));
        }

        [Test]
        public void ResolvedBlockIsShownOnlyOutsideAReplay()
        {
            FactoryBox resolved = TestData.Box("t1", "s1", true);
            FactoryBox open = TestData.Box("t2", "s1");

            Assert.IsTrue(FactoryAdvance.ShowsBlockResolved(resolved, false));
            Assert.IsFalse(FactoryAdvance.ShowsBlockResolved(resolved, true));
            Assert.IsFalse(FactoryAdvance.ShowsBlockResolved(open, false));
        }
    }
}
