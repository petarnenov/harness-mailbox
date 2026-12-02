using System.Collections.Generic;
using Factory.Choreography;
using Factory.Robots;
using System.Linq;
using NUnit.Framework;

namespace Factory.Tests.Choreography
{
    /// <summary>The page's buttons call the secretary and send the boss to kick a worker at once, calling off an automatic tour or visit; a button scene or a step makes them wait.</summary>
    public sealed class DirectorButtonTests
    {
        const float FrameSeconds = 0.05f;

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

        RobotActor Boss => harness.Scene.Cast.OfficeOwner;
        SecretaryVisit Visit => harness.Scene.Visit;

        static string Lane(string id, string unresponsive)
        {
            string incidents = unresponsive == "true" ? "['i-" + id + "']" : "[]";
            return TestData.LaneJson(id, "alpha", "Ada", TestData.StatusJson("working"), incidents, unresponsive);
        }

        static string Payload(string lanes, string extraEvent = null)
        {
            string events = TestData.EventJson("e1", "t1", "enter", "investigating") + "," + TestData.EventJson("e2", "t1", "move", "implementation");
            if (extraEvent != null)
            {
                events += "," + extraEvent;
            }
            return TestData.PayloadJson(lanes, TestData.BoxJson("t1", "s1"), events);
        }

        static string TwoCalmLanes => Lane("s1", "false") + "," + Lane("s2", "false");

        void Start(string payload)
        {
            harness = new DirectorHarness();
            harness.Bridge.SetSpeed("4");
            DirectorHarness.Invoke(harness.Director, "Subscribe");
            harness.Adopt(payload);
        }

        void Frames(float seconds)
        {
            for (float played = 0f; played < seconds - 1e-4f; played += FrameSeconds)
            {
                Frame();
            }
        }

        void Frame()
        {
            DirectorHarness.Invoke(harness.Director, "Tick", FrameSeconds);
            foreach (RobotActor robot in harness.Scene.Cast.All())
            {
                robot.Root.GetComponent<RobotMotor>().Tick(FrameSeconds);
            }
        }

        bool FramesUntil(System.Func<bool> condition, float budgetSeconds)
        {
            for (float played = 0f; played < budgetSeconds; played += FrameSeconds)
            {
                Frame();
                if (condition())
                {
                    return true;
                }
            }
            return false;
        }

        [Test]
        public void CallingTheSecretaryStartsHerVisitAtOnce()
        {
            Start(Payload(TwoCalmLanes));

            harness.Bridge.CallSecretary(string.Empty);
            Frame();

            Assert.IsTrue(Visit.Busy, "she comes at once");
            Assert.IsTrue(Visit.Present);
            Assert.IsTrue(FramesUntil(() => Boss.PoseKey == SecretaryVisit.OilKey, 30f), "brings the oil");
            Assert.IsTrue(FramesUntil(() => harness.Scene.Cast.Secretary.PoseKey == SecretaryVisit.FlyingKey, 15f), "and gets kicked on her way out");
            Assert.IsTrue(FramesUntil(() => !Visit.Busy, 30f));
        }

        [Test]
        public void KickAWorkerSendsTheBossToARandomDrawnLanesWorkerAndKicksIt()
        {
            Start(Payload(TwoCalmLanes));
            var counts = new List<int>();
            harness.Director.PickLane = count =>
            {
                counts.Add(count);
                return 1;
            };
            RobotActor secondLaneWorker = harness.Scene.Cast.Lanes[1].Lead(0);

            harness.Bridge.KickWorker(string.Empty);
            Frame();

            Assert.IsTrue(harness.Scene.Boss.Busy, "the boss gets up at once");
            CollectionAssert.AreEqual(new[] { 2 }, counts, "picked among both drawn lanes");
            Assert.IsTrue(FramesUntil(() => Boss.IsMoving, 5f), "and walks out");
            Assert.IsTrue(FramesUntil(() => secondLaneWorker.PoseKey == BossPatrol.KickedKey, 60f), "the picked lane's worker is kicked");
            Assert.AreNotEqual(BossPatrol.KickedKey, harness.Scene.Cast.Lanes[0].Lead(1).PoseKey);
            Assert.IsTrue(FramesUntil(() => !harness.Scene.Boss.Busy, 60f), "the boss goes back to its chair");
            Assert.AreEqual(FactoryCast.SeatedKey, Boss.PoseKey);
        }

        [Test]
        public void KickAWorkerPrefersAnUnresponsiveLane()
        {
            Start(Payload(Lane("s1", "true") + "," + Lane("s2", "false")));
            harness.Director.PickLane = count => count - 1;
            RobotActor unresponsiveWorker = harness.Scene.Cast.Lanes[0].Lead(1);
            RobotActor calmWorker = harness.Scene.Cast.Lanes[1].Lead(0);
            Frame();
            Assert.IsTrue(FramesUntil(() => !harness.Scene.Boss.Busy, 60f), "the automatic tour is over");

            harness.Bridge.KickWorker(string.Empty);
            bool calmKicked = false;
            bool unresponsiveKicked = FramesUntil(() =>
            {
                calmKicked |= calmWorker.PoseKey == BossPatrol.KickedKey;
                return unresponsiveWorker.PoseKey == BossPatrol.KickedKey;
            }, 60f);

            Assert.IsTrue(unresponsiveKicked, "the unresponsive worker gets the kick");
            Assert.IsFalse(calmKicked);
        }

        static string ThreeUnresponsiveLanes => Lane("s1", "true") + "," + Lane("s2", "true") + "," + Lane("s3", "true");

        [Test]
        public void CallSecretaryActsAtOnceDuringAnAutomaticTour()
        {
            Start(Payload(ThreeUnresponsiveLanes));
            Frame();
            Assert.IsTrue(FramesUntil(() => Boss.IsMoving, 5f), "the automatic tour is under way");

            harness.Bridge.CallSecretary(string.Empty);
            Frame();

            Assert.IsTrue(Visit.Busy, "she comes in the click's frame");
            Assert.IsTrue(Visit.Present);
            Assert.IsFalse(harness.Scene.Boss.Busy, "the automatic tour is called off");
            Assert.Less(UnityEngine.Vector3.Distance(Boss.Home, Boss.Root.position), 1e-3f, "the owner is back in its chair");
        }

        [Test]
        public void KickAWorkerActsAtOnceDuringAnAutomaticTour()
        {
            Start(Payload(ThreeUnresponsiveLanes));
            var counts = new List<int>();
            harness.Director.PickLane = count =>
            {
                counts.Add(count);
                return 2;
            };
            Frame();
            Assert.IsTrue(FramesUntil(() => Boss.IsMoving, 5f), "the automatic tour is under way");

            harness.Bridge.KickWorker(string.Empty);
            Frame();

            CollectionAssert.AreEqual(new[] { 3 }, counts, "the worker is picked in the click's frame among the unresponsive lanes");
            Assert.IsTrue(harness.Scene.Boss.Busy);
            Assert.Less(UnityEngine.Vector3.Distance(Boss.Home, Boss.Root.position), 1e-3f, "the automatic tour is called off: the owner starts again from its chair");
            RobotActor picked = harness.Scene.Cast.Lanes[2].Lead(0);
            RobotActor[] others = { harness.Scene.Cast.Lanes[0].Lead(0), harness.Scene.Cast.Lanes[1].Lead(0) };
            bool otherKicked = false;
            bool pickedKicked = false;
            bool tourEnded = FramesUntil(() =>
            {
                otherKicked |= others.Any(robot => robot.PoseKey == BossPatrol.KickedKey);
                pickedKicked |= picked.PoseKey == BossPatrol.KickedKey;
                return !harness.Scene.Boss.Busy;
            }, 60f);
            Assert.IsTrue(tourEnded);
            Assert.IsTrue(pickedKicked, "the button's worker is kicked");
            Assert.IsFalse(otherKicked, "only the button's worker is kicked on this tour");
        }

        [Test]
        public void LanesWhoseAutomaticKickWasCalledOffWaitForTheirNextInterval()
        {
            Start(Payload(ThreeUnresponsiveLanes));
            harness.Director.PickLane = count => 0;
            float elapsed = 0f;
            System.Func<System.Func<bool>, bool> timedUntil = condition =>
            {
                for (float budget = 0f; budget < 2f * BossKickSchedule.IntervalSeconds; budget += FrameSeconds)
                {
                    Frame();
                    elapsed += FrameSeconds;
                    if (condition())
                    {
                        return true;
                    }
                }
                return false;
            };
            Assert.IsTrue(timedUntil(() => Boss.IsMoving), "the automatic tour starts");
            float automaticStart = elapsed - FrameSeconds;

            harness.Bridge.KickWorker(string.Empty);
            Assert.IsTrue(timedUntil(() => !harness.Scene.Boss.Busy), "the button's tour ends");
            Assert.Less(elapsed, BossKickSchedule.IntervalSeconds - 5f);

            Assert.IsTrue(timedUntil(() => harness.Scene.Boss.Busy), "the called-off lanes come up again");
            Assert.AreEqual(automaticStart + BossKickSchedule.IntervalSeconds, elapsed, 1f, "a minute after the first automatic tour, not right after the button's");
        }

        [Test]
        public void KickAWorkerCallsOffARandomVisitAtOnce()
        {
            Start(Payload(TwoCalmLanes));
            harness.Director.VisitSchedule = new SecretarySchedule(() => 0f);
            harness.Director.VisitSchedule.Advance(SecretarySchedule.MaxSeconds);
            harness.Director.PickLane = count => 0;
            Frame();
            Assert.IsTrue(Visit.Busy, "a random visit runs");

            harness.Bridge.KickWorker(string.Empty);
            Frame();

            Assert.IsFalse(Visit.Present, "she is sent away");
            Assert.IsTrue(harness.Scene.Boss.Busy, "the kick starts at once");
        }

        [Test]
        public void AClickDuringAButtonSceneWaitsForIt()
        {
            Start(Payload(TwoCalmLanes));
            harness.Director.PickLane = count => 0;

            harness.Bridge.CallSecretary(string.Empty);
            Frame();
            harness.Bridge.KickWorker(string.Empty);
            harness.Bridge.KickWorker(string.Empty);
            Frames(1f);

            Assert.IsTrue(Visit.Busy, "the button's visit is not interrupted");
            Assert.IsFalse(harness.Scene.Boss.Busy, "the kick waits for the visit");
            Assert.IsTrue(FramesUntil(() => harness.Scene.Boss.Busy, 60f), "and starts once she is gone");
            Assert.IsTrue(FramesUntil(() => !harness.Scene.Boss.Busy, 60f));
            Frames(2f);
            Assert.IsFalse(harness.Scene.Boss.Busy, "two clicks while busy make one tour");
        }

        [Test]
        public void BothButtonsPendingPlayTheKickThenTheVisit()
        {
            Start(Payload(TwoCalmLanes));
            harness.Director.PickLane = count => 0;
            harness.Bridge.Pause("1");
            harness.Bridge.CallSecretary(string.Empty);
            harness.Bridge.KickWorker(string.Empty);

            harness.Bridge.Pause("0");
            Frame();
            Assert.IsTrue(harness.Scene.Boss.Busy, "the kick first");
            Assert.IsFalse(Visit.Busy);
            Assert.IsTrue(FramesUntil(() => Visit.Busy, 60f), "then the visit");
            Assert.IsFalse(harness.Scene.Boss.Busy, "after the kick tour has ended");
        }

        [Test]
        public void APendingKickKeepsTheAutomaticTourAwayAfterAStep()
        {
            string lanes = Lane("s1", "true") + "," + Lane("s2", "false");
            Start(Payload(lanes));
            harness.Director.VisitSchedule = new SecretarySchedule(() => 1f);
            var counts = new List<int>();
            harness.Director.PickLane = count =>
            {
                counts.Add(count);
                return 0;
            };
            harness.Adopt(Payload(lanes, TestData.EventJson("e3", "t1", "move", "review")));
            Assert.IsTrue(harness.PlayerBusy);

            harness.Bridge.KickWorker(string.Empty);
            Frame();
            Assert.IsFalse(harness.Scene.Boss.Busy, "the step goes first");

            Assert.IsTrue(FramesUntil(() => harness.Scene.Boss.Busy, 30f), "the tour starts after the step");
            CollectionAssert.AreEqual(new[] { 1 }, counts, "it is the button's one-lane tour, not the automatic one");
        }

        [Test]
        public void AClickWaitsForTheStepThatPlays()
        {
            Start(Payload(TwoCalmLanes));
            harness.Director.VisitSchedule = new SecretarySchedule(() => 1f);
            harness.Adopt(Payload(TwoCalmLanes, TestData.EventJson("e3", "t1", "move", "review")));
            Assert.IsTrue(harness.PlayerBusy);

            harness.Bridge.CallSecretary(string.Empty);
            Frame();

            Assert.IsFalse(Visit.Busy, "not during the step");
            Assert.IsTrue(FramesUntil(() => Visit.Busy, 30f), "right after it");
        }

        [Test]
        public void RequestsWaitWhilePausedOrHiddenAndPlayWhenTheViewRunsAgain()
        {
            Start(Payload(TwoCalmLanes));
            harness.Bridge.Pause("1");
            harness.Bridge.CallSecretary(string.Empty);
            Frames(1f);
            Assert.IsFalse(Visit.Busy, "paused");

            harness.Bridge.Pause("0");
            harness.SetShown(false);
            Frames(1f);
            Assert.IsFalse(Visit.Busy, "hidden");

            harness.SetShown(true);
            Frame();
            Assert.IsTrue(Visit.Busy, "shown and running again");
        }

        [Test]
        public void AReplayDropsTheWaitingRequests()
        {
            Start(Payload(TwoCalmLanes));
            harness.Bridge.Pause("1");
            harness.Bridge.CallSecretary(string.Empty);
            harness.Bridge.KickWorker(string.Empty);

            harness.Replay("t1");
            harness.Bridge.Pause("0");
            Frame();
            Assert.IsTrue(harness.Scene.Replaying);
            Assert.IsFalse(Visit.Busy);
            Assert.IsFalse(harness.Scene.Boss.Busy);

            harness.Replay(string.Empty);
            Frames(1f);
            Assert.IsFalse(Visit.Busy, "nothing comes back in the current state");
            Assert.IsFalse(harness.Scene.Boss.Busy);
        }

        [Test]
        public void ButtonsAreIgnoredWithoutAScene()
        {
            Start(TestData.PayloadJson("", "", ""));
            Assert.IsNull(harness.Scene, "an empty floor draws nothing");
            harness.Bridge.CallSecretary(string.Empty);
            harness.Bridge.KickWorker(string.Empty);
            Assert.DoesNotThrow(() => DirectorHarness.Invoke(harness.Director, "Tick", FrameSeconds));

            harness.Adopt(TestData.PayloadJson("", "", ""));
            harness.Adopt(Payload(TwoCalmLanes));
            Frames(1f);

            Assert.IsFalse(Visit.Busy, "the requests made without a scene are gone");
            Assert.IsFalse(harness.Scene.Boss.Busy);
        }

        [Test]
        public void AButtonKickDoesNotMoveTheMinuteBetweenAutomaticKicks()
        {
            Start(Payload(Lane("s1", "true")));
            float elapsed = 0f;
            System.Func<System.Func<bool>, bool> timedUntil = condition =>
            {
                for (float budget = 0f; budget < 2f * BossKickSchedule.IntervalSeconds; budget += FrameSeconds)
                {
                    Frame();
                    elapsed += FrameSeconds;
                    if (condition())
                    {
                        return true;
                    }
                }
                return false;
            };

            Assert.IsTrue(timedUntil(() => harness.Scene.Boss.Busy), "the automatic tour");
            elapsed = 0f;
            Assert.IsTrue(timedUntil(() => !harness.Scene.Boss.Busy));
            harness.Bridge.KickWorker(string.Empty);
            Assert.IsTrue(timedUntil(() => harness.Scene.Boss.Busy), "the button's tour");
            Assert.IsTrue(timedUntil(() => !harness.Scene.Boss.Busy));
            Assert.IsTrue(timedUntil(() => harness.Scene.Boss.Busy), "the next automatic tour");

            Assert.AreEqual(BossKickSchedule.IntervalSeconds, elapsed, 0.3f, "still a minute after the first");
        }

        [Test]
        public void AButtonDoesNotMoveTheAutomaticSchedules()
        {
            Start(Payload(TwoCalmLanes));
            harness.Director.VisitSchedule = new SecretarySchedule(() => 1f);
            float before = harness.Director.VisitSchedule.SecondsLeft;

            harness.Bridge.CallSecretary(string.Empty);
            Frames(1f);

            Assert.IsTrue(Visit.Busy);
            Assert.AreEqual(before - 1f, harness.Director.VisitSchedule.SecondsLeft, 0.01f, "the random visit keeps its own countdown");
        }
    }
}
