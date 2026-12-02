using Factory.Choreography;
using Factory.Floor;
using Factory.Robots;
using NUnit.Framework;
using UnityEngine;

namespace Factory.Tests.Choreography
{
    /// <summary>The office owner sits in its armchair and, once a minute, kicks the worker of every unresponsive lane.</summary>
    public sealed class DirectorBossKickTests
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
        RobotActor Victim => harness.Scene.Cast.Lanes[0].Lead(1);

        static string Payload(string unresponsive, string incidents = "['i-1']", string extraEvent = null)
        {
            string lanes = TestData.LaneJson("s1", "alpha", "Ada", TestData.StatusJson("working"), incidents, unresponsive);
            string events = TestData.EventJson("e1", "t1", "enter", "investigating") + "," + TestData.EventJson("e2", "t1", "move", "implementation");
            if (extraEvent != null)
            {
                events += "," + extraEvent;
            }
            return TestData.PayloadJson(lanes, TestData.BoxJson("t1", "s1"), events);
        }

        void Frames(float seconds)
        {
            for (float played = 0f; played < seconds - 1e-4f; played += FrameSeconds)
            {
                DirectorHarness.Invoke(harness.Director, "Tick", FrameSeconds);
            }
        }

        bool FramesUntil(System.Func<bool> condition, float budgetSeconds)
        {
            for (float played = 0f; played < budgetSeconds; played += FrameSeconds)
            {
                DirectorHarness.Invoke(harness.Director, "Tick", FrameSeconds);
                if (condition())
                {
                    return true;
                }
            }
            return false;
        }

        [Test]
        public void TheBossSitsInItsArmchairAtTheDesk()
        {
            harness = new DirectorHarness();

            harness.Adopt(Payload("false"));

            Assert.AreEqual(FactoryCast.SeatedKey, Boss.PoseKey);
            Assert.AreEqual(0f, Vector3.Distance(harness.Floor.Office.Desk.Position, Boss.Root.position), 1e-4f);
            Assert.IsNotNull(harness.Floor.Office.Armchair);
        }

        [Test]
        public void WithSeveralLanesTheOneBossUsesTheOneOffice()
        {
            harness = new DirectorHarness();
            harness.Bridge.SetSpeed("4");
            string lanes = TestData.LaneJson("s1", "alpha", "Ada", TestData.StatusJson("working"), "[]", "false")
                + "," + TestData.LaneJson("s2", "beta", "Bob", TestData.StatusJson("working"), "['i-2']", "true");
            string events = TestData.EventJson("e1", "t1", "enter", "investigating") + "," + TestData.EventJson("e2", "t1", "move", "implementation");
            harness.Adopt(TestData.PayloadJson(lanes, TestData.BoxJson("t1", "s2"), events));
            OfficeAnchors office = harness.Floor.Office;
            RobotActor secondLaneWorker = harness.Scene.Cast.Lanes[1].Lead(1);

            Assert.AreEqual(2, harness.Floor.Lanes.Count);
            Assert.AreEqual(0f, Vector3.Distance(office.Desk.Position, Boss.Home), 1e-4f, "the boss sits in the one office");
            Assert.AreEqual(office.MoneyBox, harness.Scene.MoneyBox, "the money box is the one office's");

            RobotMotor bossMotor = Boss.Root.GetComponent<RobotMotor>();
            float closestToDoorway = float.MaxValue;
            float widestOpen = 0f;
            bool kicked = FramesUntil(() =>
            {
                bossMotor.Tick(FrameSeconds);
                closestToDoorway = Mathf.Min(closestToDoorway, Vector3.Distance(Boss.Root.position, office.Doorway));
                widestOpen = Mathf.Max(widestOpen, harness.Scene.Door.Openness);
                return secondLaneWorker.PoseKey == BossPatrol.KickedKey;
            }, 60f);

            Assert.IsTrue(kicked, "the worker of the second lane is kicked");
            Assert.Less(closestToDoorway, 0.5f, "the tour leaves through the one office's door");
            Assert.AreEqual(1f, widestOpen, 1e-4f, "the door slides open for the boss");
        }

        [Test]
        public void AnUnresponsiveWorkerIsKickedFromBehindAndTheBossReturnsToRubItsHandsSeated()
        {
            harness = new DirectorHarness();
            harness.Bridge.SetSpeed("4");
            harness.Adopt(Payload("true"));

            Frames(FrameSeconds);
            Assert.IsTrue(harness.Scene.Boss.Busy, "the tour starts at once");
            Frames(FrameSeconds);
            Assert.AreEqual(BossPatrol.StandingKey, Boss.PoseKey, "the boss gets up from the armchair");

            Assert.IsTrue(FramesUntil(() => Boss.IsMoving, 5f), "the boss walks out of the office");
            Assert.IsTrue(FramesUntil(() => Boss.PoseKey == BossPatrol.KickKey, 60f), "the boss kicks");
            Assert.IsTrue(FramesUntil(() => Victim.PoseKey == BossPatrol.KickedKey, 5f), "the worker of the box's station is kicked");
            Assert.IsTrue(FramesUntil(() => Boss.PoseKey == BossPatrol.RubKey, 60f), "back at the desk it rubs its hands");
            Assert.AreEqual(0f, Vector3.Distance(Boss.Home, Boss.Root.position), 1e-4f);
            Assert.IsFalse(Victim.InBriefPose, "the kicked worker has recovered");

            Assert.IsTrue(FramesUntil(() => !harness.Scene.Boss.Busy, 20f));
            Assert.AreEqual(FactoryCast.SeatedKey, Boss.PoseKey, "and sits back in the armchair");
        }

        [Test]
        public void TheKickSpotIsBehindTheWorkerOnTheAisleSide()
        {
            harness = new DirectorHarness();
            harness.Adopt(Payload("false"));

            Vector3 spot = BossPatrol.BehindOf(Victim);

            Vector3 forward = Victim.HomeRotation * Vector3.forward;
            Assert.AreEqual(BossPatrol.KickSpotDistance, Vector3.Distance(Victim.Home, spot), 1e-4f);
            Assert.Less(Vector3.Dot(spot - Victim.Home, forward), 0f);
        }

        [Test]
        public void TheNextKickComesOnlyAfterAMinute()
        {
            harness = new DirectorHarness();
            harness.Bridge.SetSpeed("4");
            harness.Adopt(Payload("true"));
            Frames(FrameSeconds);
            float sinceFirstTour = FrameSeconds;
            bool firstTourEnded = false;
            while (sinceFirstTour < 2f * BossKickSchedule.IntervalSeconds && !(firstTourEnded && harness.Scene.Boss.Busy))
            {
                Frames(FrameSeconds);
                sinceFirstTour += FrameSeconds;
                firstTourEnded |= !harness.Scene.Boss.Busy;
            }

            Assert.IsTrue(firstTourEnded, "the first tour ended well within the minute");
            Assert.IsTrue(harness.Scene.Boss.Busy, "a second tour");
            Assert.AreEqual(BossKickSchedule.IntervalSeconds, sinceFirstTour, 0.2f);
        }

        [TestCase("false", "['i-1']")]
        [TestCase(null, "['i-1']")]
        [TestCase("false", "[]")]
        public void AResponsiveLaneOrAnOlderPayloadWithoutTheFieldIsNeverKicked(string unresponsive, string incidents)
        {
            harness = new DirectorHarness();
            harness.Adopt(Payload(unresponsive, incidents));

            Frames(3f);

            Assert.IsFalse(harness.Scene.Boss.Busy);
            Assert.AreEqual(FactoryCast.SeatedKey, Boss.PoseKey);
        }

        [Test]
        public void NoTourWhileReplaying()
        {
            harness = new DirectorHarness();
            harness.Adopt(Payload("true"));
            harness.Replay("t1");

            Frames(1f);

            Assert.IsTrue(harness.Scene.Replaying);
            Assert.IsFalse(harness.Scene.Boss.Busy);
        }

        [Test]
        public void NoTourWhileHiddenOrPaused()
        {
            harness = new DirectorHarness();
            harness.Adopt(Payload("true"));
            harness.Bridge.Pause("1");
            harness.ApplyClock();
            Frames(1f);
            Assert.IsFalse(harness.Scene.Boss.Busy, "paused");

            harness.Bridge.Pause("0");
            harness.SetShown(false);
            Frames(1f);

            Assert.IsFalse(harness.Scene.Boss.Busy, "hidden");
        }

        [Test]
        public void AStepStartingDuringATourCallsItOffAndSeatsTheBoss()
        {
            harness = new DirectorHarness();
            harness.Bridge.SetSpeed("4");
            harness.Adopt(Payload("true"));
            Frames(FrameSeconds);
            Assert.IsTrue(FramesUntil(() => Victim.PoseKey == BossPatrol.KickedKey, 60f));

            harness.Adopt(Payload("true", extraEvent: TestData.EventJson("e3", "t1", "move", "review")));
            Frames(FrameSeconds);

            Assert.IsTrue(harness.PlayerBusy, "the new step plays");
            Assert.IsFalse(harness.Scene.Boss.Busy);
            Assert.AreEqual(FactoryCast.SeatedKey, Boss.PoseKey);
            Assert.AreEqual(0f, Vector3.Distance(Boss.Home, Boss.Root.position), 1e-4f);
            Assert.IsFalse(Victim.InBriefPose);

            Frames(1f);
            Assert.IsFalse(harness.Scene.Boss.Busy, "no tour while the step plays");
        }

        [TestCase("refuse", "rage")]
        [TestCase("exit", "cheer")]
        public void TheBossStandsUpForRageOrCheerAndSitsBackDown(string kind, string standingPose)
        {
            harness = new DirectorHarness();
            string gate = kind == "refuse" ? "g1" : null;
            string stage = kind == "refuse" ? "investigating" : "verification";
            harness.Adopt(Payload("false", extraEvent: TestData.EventJson("e3", "t1", kind, stage, gate)));
            harness.Replay("t1");

            Assert.IsTrue(harness.PumpUntil(() => Boss.PoseKey == standingPose, 10f), "the boss gets up to " + standingPose);
            Assert.IsTrue(harness.PumpUntil(() => harness.FinishedSteps == 3 && !harness.PlayerBusy, 10f));

            Assert.AreEqual(FactoryCast.SeatedKey, Boss.PoseKey, "and sits back in the armchair");
        }

        [Test]
        public void ACancelWithoutATourAndAnEmptyTourDoNothing()
        {
            harness = new DirectorHarness();
            harness.Adopt(Payload("false"));

            harness.Scene.Boss.Cancel();
            harness.Scene.Boss.Start(new int[0]);

            Assert.IsFalse(harness.Scene.Boss.Busy);
            Assert.AreEqual(FactoryCast.SeatedKey, Boss.PoseKey);
        }
    }
}
