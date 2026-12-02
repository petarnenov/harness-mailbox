using System.Linq;
using Factory.Choreography;
using Factory.Data;
using Factory.Floor;
using NUnit.Framework;
using UnityEngine;

namespace Factory.Tests.Choreography
{
    /// <summary>Scope, scene key, theme, clock, replay selection and refresh behaviour of the director.</summary>
    public sealed class DirectorLifecycleTests
    {
        DirectorHarness harness;

        [SetUp]
        public void CreateDirector()
        {
            harness = new DirectorHarness();
        }

        [TearDown]
        public void DestroyDirector()
        {
            harness.Dispose();
        }

        static string Sample(string extraEvents = null)
        {
            string events = TestData.ValidEvents + (extraEvents == null ? string.Empty : "," + extraEvents);
            return TestData.PayloadJson(TestData.ValidLanes, TestData.ValidBoxes, events);
        }

        [Test]
        public void FirstLoadShowsEveryBoxAtItsCurrentStationAndQueuesNoStep()
        {
            harness.Adopt(Sample());

            Assert.IsFalse(harness.PlayerBusy, "nothing animates on the first load");
            Assert.AreEqual(6, harness.FinishedSteps);
            Assert.AreEqual(0f, Vector3.Distance(harness.SpotFor(0, 1, 0), harness.Box("t1").WorldPosition), 1e-3f);
            Assert.AreEqual(0f, Vector3.Distance(harness.SpotFor(1, 0, 0), harness.Box("t3").WorldPosition), 1e-3f);
            Assert.IsTrue(harness.Box("t1").Visible);
            Assert.IsFalse(harness.Box("t2").Visible, "a task that has left is not on the floor");
        }

        [Test]
        public void TheFloorHasOneLanePerSessionWithItsOwnCast()
        {
            harness.Adopt(Sample());

            Assert.AreEqual(2, harness.Floor.Lanes.Count);
            Assert.AreEqual(2, harness.Root.GetComponentsInChildren<Transform>(true).Count(item => item.name == "Robot_ProductOwner"));
            Assert.AreEqual(1, harness.Root.GetComponentsInChildren<Transform>(true).Count(item => item.name == "Robot_OfficeOwner"), "one shared office owner");
            Assert.AreEqual(2, harness.Root.GetComponentsInChildren<Transform>(true).Count(item => item.name == "Robot_Inspector") / 2, "two inspectors per lane");
        }

        [Test]
        public void AnIdenticalRefreshKeepsTheSceneUntouched()
        {
            harness.Adopt(Sample());
            object scene = harness.Scene;

            harness.Adopt(Sample());

            Assert.AreSame(scene, harness.Scene);
        }

        [Test]
        public void ARefreshAnimatesOnlyTheEventsRecordedSinceThePreviousLoad()
        {
            harness.Adopt(Sample());
            string moved = TestData.EventJson("e7", "t1", "move", "review");

            harness.Adopt(Sample(moved));

            Assert.AreEqual(6, harness.FinishedSteps, "the six known events are not replayed");
            Assert.IsTrue(harness.PlayerBusy, "the new event is queued");
            Assert.IsTrue(harness.PumpUntil(() => harness.FinishedSteps == 7, 4f));
            Assert.IsTrue(harness.Playback.IsPlayed("e7"));
            Assert.AreEqual(0f, Vector3.Distance(harness.SpotFor(0, 2, 0), harness.Box("t1").WorldPosition), 1e-3f);
        }

        [Test]
        public void AFailedGoodAnswerWithNoLanesLeavesAnEmptyFloor()
        {
            harness.Adopt(TestData.PayloadJson(string.Empty, string.Empty, string.Empty));

            Assert.IsNull(harness.Scene);
            Assert.IsNull(harness.Find("Floor"));
        }

        [Test]
        public void ALaneThatLeftThePayloadDisappearsWithItsBoxes()
        {
            harness.Adopt(Sample());
            string oneLane = TestData.PayloadJson(TestData.LaneJson("s1", "alpha", "Ada"), TestData.BoxJson("t1", "s1"), TestData.EventJson("e1", "t1", "enter", "investigating"));

            harness.Adopt(oneLane);

            Assert.AreEqual(1, harness.Floor.Lanes.Count);
            Assert.IsNull(harness.Find("Box_t3"));
        }

        [Test]
        public void AModeSwitchShowsTheCurrentStateOfTheNewMode()
        {
            harness.Adopt(Sample());
            object scene = harness.Scene;
            string live = TestData.PayloadJson(TestData.ValidLanes, TestData.ValidBoxes, TestData.EventJson("e1", "t1", "enter", "investigating"), "live");

            harness.Adopt(live);

            Assert.AreNotSame(scene, harness.Scene);
            Assert.IsFalse(harness.PlayerBusy, "a mode switch queues no step");
            Assert.AreEqual(0f, Vector3.Distance(harness.SpotFor(0, 0, 0), harness.Box("t1").WorldPosition), 1e-3f);
        }

        [Test]
        public void ALimitedScopeShowsOnlyItsTasksAndTheLanesTheyBelongTo()
        {
            harness.Adopt(Sample());
            harness.Bridge.SetScope(TestData.Q("{'limited':true,'taskIds':['t3'],'key':'only-t3'}"));

            DirectorHarness.Invoke(harness.Director, "OnScopeChanged", harness.Bridge.Scope);

            Assert.AreEqual(1, harness.Floor.Lanes.Count);
            Assert.AreEqual("s2", harness.Floor.Lanes[0].Id);
            Assert.IsNull(harness.Find("Box_t1"));
            Assert.IsNotNull(harness.Find("Box_t3"));
            Assert.IsFalse(harness.PlayerBusy, "a scope change shows the current state without animation");
        }

        [Test]
        public void AnUnchangedScopeDoesNotRebuildTheScene()
        {
            harness.Adopt(Sample());
            harness.Bridge.SetScope(TestData.Q("{'limited':true,'taskIds':['t3'],'key':'only-t3'}"));
            DirectorHarness.Invoke(harness.Director, "OnScopeChanged", harness.Bridge.Scope);
            object scene = harness.Scene;

            DirectorHarness.Invoke(harness.Director, "OnScopeChanged", harness.Bridge.Scope);

            Assert.AreSame(scene, harness.Scene);
        }

        [Test]
        public void ARefreshInALimitedScopeAnimatesOnlyTheEventsOfTheTasksInScope()
        {
            harness.Bridge.SetScope(TestData.Q("{'limited':true,'taskIds':['t1'],'key':'only-t1'}"));
            harness.Adopt(Sample());
            string inScope = TestData.EventJson("e7", "t1", "move", "review");
            string outOfScope = TestData.EventJson("e8", "t3", "move", "review");

            harness.Adopt(Sample(inScope + "," + outOfScope));

            Assert.IsTrue(harness.PumpUntil(() => !harness.PlayerBusy, 4f));
            Assert.IsTrue(harness.Playback.IsPlayed("e7"));
            Assert.IsTrue(harness.Playback.IsPlayed("e8"), "events of hidden tasks count as played without animation");
            Assert.IsNull(harness.Find("Box_t3"));
        }

        [Test]
        public void ASwitchToAScopeThatExcludesTheReplayedTaskReturnsToTheCurrentState()
        {
            harness.Adopt(Sample());
            harness.Replay("t1");
            Assert.IsTrue(harness.Playback.Replaying);
            harness.Bridge.SetScope(TestData.Q("{'limited':true,'taskIds':['t3'],'key':'only-t3'}"));

            DirectorHarness.Invoke(harness.Director, "OnScopeChanged", harness.Bridge.Scope);

            Assert.IsFalse(harness.Playback.Replaying);
            Assert.IsNotNull(harness.Find("Box_t3"));
        }

        [Test]
        public void AScopeChangeThatKeepsTheReplayedTaskLetsTheReplayGoOn()
        {
            harness.Adopt(Sample());
            harness.Replay("t1");
            object scene = harness.Scene;
            harness.Bridge.SetScope(TestData.Q("{'limited':true,'taskIds':['t1','t3'],'key':'t1-t3'}"));

            DirectorHarness.Invoke(harness.Director, "OnScopeChanged", harness.Bridge.Scope);

            Assert.IsTrue(harness.Playback.Replaying);
            Assert.AreSame(scene, harness.Scene);
        }

        [Test]
        public void AReplayOfATaskThatIsNotOnTheFloorReturnsToTheCurrentState()
        {
            harness.Adopt(Sample());

            harness.Replay("nobody");

            Assert.IsFalse(harness.Playback.Replaying);
            Assert.IsFalse(harness.PlayerBusy);
        }

        [Test]
        public void ChoosingTheCurrentStateAgainStopsTheReplayWithoutAnimation()
        {
            harness.Adopt(Sample());
            harness.Replay("t1");
            Assert.IsTrue(harness.PlayerBusy);

            harness.Replay(string.Empty);

            Assert.IsFalse(harness.Playback.Replaying);
            Assert.IsFalse(harness.PlayerBusy);
            Assert.AreEqual(2, harness.Floor.Lanes.Count);
        }

        [Test]
        public void AReplayStartsFromTheFirstEventEvenWhenEveryEventWasAlreadyPlayed()
        {
            harness.Adopt(Sample());
            Assert.AreEqual(6, harness.Playback.PlayedIds.Count);

            harness.Replay("t2");

            Assert.AreEqual(0, harness.FinishedSteps);
            Assert.IsTrue(harness.PlayerBusy);
            Assert.AreEqual(1, harness.Floor.Lanes.Count, "a replay shows only the chosen task's lane");
            Assert.IsNull(harness.Find("Box_t1"));
        }

        [Test]
        public void ReplayOnlyPlaysTheEventsOfTheChosenTask()
        {
            harness.Adopt(Sample());
            harness.Replay("t2");

            Assert.IsTrue(harness.PumpUntil(() => !harness.PlayerBusy, 8f));

            CollectionAssert.AreEquivalent(new[] { "e3", "e6" }, harness.Playback.PlayedIds);
        }

        [Test]
        public void ReplayBeforeAnyDataArrivedIsIgnored()
        {
            Assert.DoesNotThrow(() => harness.Replay("t1"));
            Assert.IsNull(harness.Scene);
        }

        [Test]
        public void TheThemeButtonRecolorsTheSceneWithoutRebuildingIt()
        {
            harness.Adopt(Sample());
            object scene = harness.Scene;
            Light key = harness.Find("KeyLight").GetComponent<Light>();
            float lightIntensity = key.intensity;

            DirectorHarness.Invoke(harness.Director, "OnThemeChanged", "dark");

            Assert.AreSame(scene, harness.Scene);
            Assert.AreEqual(FloorTheme.Dark, harness.Floor.Theme);
            Assert.Less(key.intensity, lightIntensity);
        }

        [Test]
        public void ANewSceneIsBuiltInTheCurrentTheme()
        {
            harness.Bridge.SetTheme("dark");

            harness.Adopt(Sample());

            Assert.AreEqual(FloorTheme.Dark, harness.Floor.Theme);
        }

        [Test]
        public void PauseStopsTheBeltsAndPlayResumesThemAtThePlaybackSpeed()
        {
            harness.Adopt(Sample());
            BeltScroller[] belts = harness.Root.GetComponentsInChildren<BeltScroller>(true);

            harness.Bridge.Pause("1");
            harness.ApplyClock();
            Assert.IsTrue(belts.All(belt => belt.TimeScale == 0f), "paused");

            harness.Bridge.Pause("0");
            harness.Bridge.SetSpeed("2");
            harness.ApplyClock();
            Assert.AreEqual(2, belts.Length);
            Assert.IsTrue(belts.All(belt => belt.TimeScale == 2f), "playing at double speed");
        }

        [Test]
        public void AHiddenFactoryPausesEveryClock()
        {
            harness.Adopt(Sample());
            harness.Bridge.SetSpeed("4");

            harness.SetShown(false);
            harness.ApplyClock();

            Assert.IsTrue(harness.Root.GetComponentsInChildren<BeltScroller>(true).All(belt => belt.TimeScale == 0f));
        }

        [Test]
        public void ThePausedClockFreezesTheStepsAndTheRunningClockMovesThem()
        {
            harness.Adopt(Sample());
            harness.Replay("t1");

            harness.Tick(0f);
            Assert.AreEqual(0, harness.FinishedSteps);
            harness.Tick(StepTiming.StepLength + 0.1f);

            Assert.AreEqual(1, harness.FinishedSteps);
        }

        [Test]
        public void UpdateWithoutASceneOrWithOneDoesNotThrow()
        {
            Assert.DoesNotThrow(() => DirectorHarness.Invoke(harness.Director, "Update"));

            harness.Adopt(Sample());

            Assert.DoesNotThrow(() => DirectorHarness.Invoke(harness.Director, "Update"));
        }

        [Test]
        public void ANewSceneReplacesTheOldOneAndFreesIt()
        {
            harness.Adopt(Sample());
            Transform firstFloor = harness.Find("Floor");

            harness.Replay("t1");

            Assert.IsTrue(firstFloor == null, "the previous floor is destroyed");
            Assert.AreEqual(1, harness.Root.GetComponentsInChildren<Transform>(true).Count(item => item.name == "Floor"));
        }
    }
}
