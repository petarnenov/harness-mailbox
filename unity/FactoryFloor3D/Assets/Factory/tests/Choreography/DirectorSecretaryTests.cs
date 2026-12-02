using System.Linq;
using Factory.Choreography;
using Factory.Robots;
using NUnit.Framework;
using UnityEngine;

namespace Factory.Tests.Choreography
{
    /// <summary>Now and then the owner's human secretary comes from far away with machine oil for its joints and gets kicked outside the office.</summary>
    public sealed class DirectorSecretaryTests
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
        RobotActor Secretary => harness.Scene.Cast.Secretary;
        SecretaryVisit Visit => harness.Scene.Visit;

        static string Payload(string extraEvent = null)
        {
            string lanes = TestData.LaneJson("s1", "alpha", "Ada", TestData.StatusJson("working"), "[]", "false");
            string events = TestData.EventJson("e1", "t1", "enter", "investigating") + "," + TestData.EventJson("e2", "t1", "move", "implementation");
            if (extraEvent != null)
            {
                events += "," + extraEvent;
            }
            return TestData.PayloadJson(lanes, TestData.BoxJson("t1", "s1"), events);
        }

        void StartScene(float firstVisitDraw)
        {
            harness = new DirectorHarness();
            harness.Bridge.SetSpeed("4");
            harness.Director.VisitSchedule = new SecretarySchedule(() => firstVisitDraw);
            harness.Adopt(Payload());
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
        public void TheSecretaryIsAHumanWithoutRobotParts()
        {
            harness = new DirectorHarness();
            harness.Adopt(Payload());
            string[] parts = Secretary.Root.GetComponentsInChildren<Transform>(true).Select(part => part.name).ToArray();

            Assert.AreEqual("Person_Secretary", Secretary.Root.name);
            CollectionAssert.IsSubsetOf(new[] { "Face", "Hair", "Blouse", "Skirt", "EyeL", "EyeR", "Mouth" }, parts);
            CollectionAssert.IsEmpty(parts.Intersect(new[] { "Visor", "AntennaRod", "BackPack", "EarL", "EarR" }), "no robot parts");
            Assert.AreEqual(1, harness.Root.GetComponentsInChildren<Transform>(true).Count(part => part.name == "Person_Secretary"), "one secretary for the whole floor");
        }

        [Test]
        public void SheIsAwayUntilHerVisitIsDue()
        {
            StartScene(0f);

            Frames(1f);

            Assert.IsFalse(Visit.Present);
            Assert.IsFalse(Visit.Busy);
            Assert.AreEqual(SecretarySchedule.MinSeconds - 1f, harness.Director.VisitSchedule.SecondsLeft, 0.01f);
        }

        [Test]
        public void TheSecretaryBringsOilAndGetsKickedOutside()
        {
            StartScene(0f);
            harness.Director.VisitSchedule.Advance(SecretarySchedule.MinSeconds);
            OfficeDoor door = harness.Scene.Door;
            float widestOpen = 0f;

            Frames(FrameSeconds);
            Assert.IsTrue(Visit.Busy, "she comes in when her visit is due");
            Assert.IsTrue(Visit.Present);
            Assert.AreSame(Secretary.RightGrip, Visit.Can.parent, "with the can of oil in her hand");

            Assert.IsTrue(FramesUntil(() =>
            {
                widestOpen = Mathf.Max(widestOpen, door.Openness);
                return Visit.Can.parent == Boss.RightGrip;
            }, 30f), "she hands the can to the boss");
            Assert.AreEqual(1f, widestOpen, 1e-4f, "the door opened for her");
            Assert.Less(Vector3.Distance(harness.Floor.Office.Visitor.Position, Secretary.Root.position), 0.15f, "beside the armchair");

            Assert.IsTrue(FramesUntil(() => Boss.PoseKey == SecretaryVisit.OilKey, 5f), "the boss oils its joints");
            Assert.IsTrue(FramesUntil(() => Visit.Can.parent == Secretary.RightGrip, 10f), "and gives the can back");
            Assert.IsTrue(FramesUntil(() => Boss.PoseKey == BossPatrol.KickKey, 15f), "the boss follows her out and kicks");
            Assert.IsTrue(FramesUntil(() => Secretary.PoseKey == BossPatrol.KickedKey, 5f), "her in the bottom");
            Assert.IsTrue(FramesUntil(() => !Visit.Present, 30f), "she walks away");
            Assert.Less(Vector3.Distance(harness.Floor.Office.SecretaryStart.Position, Secretary.Root.position), 0.15f, "back at the far end");
            Assert.IsTrue(FramesUntil(() => !Visit.Busy, 5f));
            Assert.IsFalse(Visit.Busy);
            Assert.AreEqual(FactoryCast.SeatedKey, Boss.PoseKey, "the boss sits back down");
            Assert.AreEqual(0f, Vector3.Distance(Boss.Home, Boss.Root.position), 1e-4f);
            Assert.IsTrue(FramesUntil(() => door.Openness == 0f, 2f), "the door closes behind her");
        }

        [Test]
        public void AStepThatStartsDuringTheVisitCallsItOffForGood()
        {
            harness = new DirectorHarness();
            harness.Adopt(Payload());
            harness.Replay("t1");
            Assert.IsTrue(harness.PumpUntil(() => harness.PlayerBusy, 1f), "the first step plays");
            SecretaryVisit visit = Visit;
            visit.Start();
            Assert.IsTrue(visit.Present);

            Assert.IsTrue(harness.PumpUntil(() => harness.FinishedSteps == 1, 6f));
            Assert.IsTrue(harness.PumpUntil(() => !visit.Busy, 1f), "the next step calls her off");

            Assert.AreSame(visit, Visit, "in the same scene");
            Assert.IsFalse(visit.Present);
            Assert.AreEqual(0f, Vector3.Distance(Boss.Home, Boss.Root.position), 1e-4f);
            Assert.IsTrue(harness.PumpUntil(() => harness.FinishedSteps == 2 && !harness.PlayerBusy, 10f));
            harness.Pump(30f);
            Assert.IsFalse(visit.Present, "the called-off visit's remaining moments do nothing");
            Assert.AreNotEqual(SecretaryVisit.OilKey, Boss.PoseKey);
            Assert.AreNotEqual(BossPatrol.KickKey, Boss.PoseKey);
            Assert.AreEqual(FactoryCast.SeatedKey, Boss.PoseKey);
        }

        [Test]
        public void NoVisitWhileReplaying()
        {
            StartScene(0f);
            harness.Director.VisitSchedule.Advance(SecretarySchedule.MinSeconds);
            harness.Replay("t1");

            Frames(1f);

            Assert.IsTrue(harness.Scene.Replaying);
            Assert.IsFalse(Visit.Busy);
        }

        [Test]
        public void NoVisitWhileHiddenOrPaused()
        {
            StartScene(0f);
            harness.Director.VisitSchedule.Advance(SecretarySchedule.MinSeconds);
            harness.Bridge.Pause("1");
            harness.ApplyClock();
            Frames(1f);
            Assert.IsFalse(Visit.Busy, "paused");

            harness.Bridge.Pause("0");
            harness.SetShown(false);
            Frames(1f);

            Assert.IsFalse(Visit.Busy, "hidden");
        }

        [Test]
        public void NoVisitWhileTheBossIsOnATour()
        {
            harness = new DirectorHarness();
            harness.Bridge.SetSpeed("4");
            harness.Director.VisitSchedule = new SecretarySchedule(() => 0f);
            string lanes = TestData.LaneJson("s1", "alpha", "Ada", TestData.StatusJson("working"), "['i-1']", "true");
            string events = TestData.EventJson("e1", "t1", "enter", "investigating") + "," + TestData.EventJson("e2", "t1", "move", "implementation");
            harness.Adopt(TestData.PayloadJson(lanes, TestData.BoxJson("t1", "s1"), events));
            Frames(FrameSeconds);
            Assert.IsTrue(harness.Scene.Boss.Busy, "the tour starts first");

            harness.Director.VisitSchedule.Advance(SecretarySchedule.MinSeconds);
            Frames(1f);

            Assert.IsFalse(Visit.Busy, "she waits for the boss to come back");
            Assert.IsTrue(FramesUntil(() => Visit.Busy, 60f), "and comes once it is back");
        }

        [Test]
        public void NoVisitWhileAStepPlays()
        {
            harness = new DirectorHarness();
            harness.Director.VisitSchedule = new SecretarySchedule(() => 0f);
            harness.Adopt(Payload());
            harness.Adopt(Payload(TestData.EventJson("e3", "t1", "move", "review")));
            harness.Director.VisitSchedule.Advance(SecretarySchedule.MinSeconds);

            Frames(FrameSeconds);

            Assert.IsTrue(harness.PlayerBusy);
            Assert.IsFalse(Visit.Busy);
        }

        [Test]
        public void NoKickTourStartsDuringAVisit()
        {
            harness = new DirectorHarness();
            harness.Bridge.SetSpeed("4");
            harness.Director.VisitSchedule = new SecretarySchedule(() => 0f);
            harness.Director.VisitSchedule.Advance(SecretarySchedule.MinSeconds);
            string lanes = TestData.LaneJson("s1", "alpha", "Ada", TestData.StatusJson("working"), "['i-1']", "true");
            string events = TestData.EventJson("e1", "t1", "enter", "investigating") + "," + TestData.EventJson("e2", "t1", "move", "implementation");
            harness.Adopt(TestData.PayloadJson(lanes, TestData.BoxJson("t1", "s1"), events));
            harness.Scene.Visit.Start();

            Frames(FrameSeconds);

            Assert.IsTrue(Visit.Busy);
            Assert.IsFalse(harness.Scene.Boss.Busy, "the boss stays for its oil");
            Assert.IsTrue(FramesUntil(() => !Visit.Busy, 60f));
            Assert.IsTrue(FramesUntil(() => harness.Scene.Boss.Busy, 2f), "the tour comes after the visit");
        }

        [Test]
        public void AVisitDoesNotStartWhileOneIsRunning()
        {
            StartScene(0f);
            Visit.Start();
            Frames(FrameSeconds);
            Vector3 where = Secretary.Root.position;

            Visit.Start();
            Frames(FrameSeconds);

            Assert.IsTrue(Visit.Busy);
            Assert.Less(Vector3.Distance(where, Secretary.Root.position), 0.5f, "she carries on, not back to her start");
            Visit.Cancel();
            Visit.Cancel();
            Assert.IsFalse(Visit.Busy);
        }

        [Test]
        public void SheWalksInFromTheFarPoint()
        {
            StartScene(0f);

            Assert.Less(Vector3.Distance(harness.Floor.Office.SecretaryStart.Position, Secretary.Home), 1e-4f, "her start is the far point");
            Assert.IsTrue(harness.Scene.Walks.IsFree(Secretary.Home, Secretary), "and she can stand there");
            Visit.Start();
            Frames(FrameSeconds);
            Assert.Greater(Vector3.Distance(harness.Floor.Office.Doorway, Secretary.Root.position), 20f, "she appears far from the office");

            Assert.IsTrue(FramesUntil(() => Vector3.Distance(harness.Floor.Office.Visitor.Position, Secretary.Root.position) < 0.15f, 30f), "and walks all the way to the owner's side");
        }

        [Test]
        public void TheKickHappensOutsideTheOfficeWhereTheWorkersSeeIt()
        {
            StartScene(0f);
            Vector3 spot = harness.Floor.Office.KickSpot.Position;
            Assert.IsTrue(harness.Scene.Walks.IsFree(spot, Secretary), "the kick spot is free");
            Visit.Start();

            Assert.IsTrue(FramesUntil(() => Secretary.PoseKey == BossPatrol.KickedKey, 60f), "she gets kicked");

            Assert.Less(Vector3.Distance(spot, Secretary.Root.position), 0.15f, "at the kick spot");
            Assert.Greater(Secretary.Root.position.x, harness.Floor.Office.Doorway.x, "outside the booth");
            Assert.Greater(Boss.Root.position.x, harness.Floor.Office.Doorway.x, "the owner came out too");
            Assert.AreEqual(BossPatrol.KickSpotDistance, spot.x - Boss.Root.position.x, 0.2f, "right behind her");
            Assert.AreEqual(spot.z, Boss.Root.position.z, 0.2f);
        }

        [Test]
        public void TheOwnerWalksBackToItsChairAfterTheKick()
        {
            StartScene(0f);
            Visit.Start();
            Assert.IsTrue(FramesUntil(() => Secretary.PoseKey == BossPatrol.KickedKey, 60f));

            Assert.IsTrue(FramesUntil(() => Boss.PoseKey == BossPatrol.RubKey, 10f), "it sits down rubbing its hands");
            Assert.AreEqual(0f, Vector3.Distance(Boss.Home, Boss.Root.position), 1e-4f, "in its armchair");
            Assert.IsTrue(Visit.Present, "while she is still on her way");
            Assert.IsTrue(FramesUntil(() => Boss.PoseKey == FactoryCast.SeatedKey, 10f), "then sits back as usual");
        }

        [Test]
        public void TheDoorOpensForTheOwnerGoingOutAndClosesWhenItIsBack()
        {
            StartScene(0f);
            OfficeDoor door = harness.Scene.Door;
            Visit.Start();
            Assert.IsTrue(FramesUntil(() => Boss.PoseKey == BossPatrol.KickKey, 60f));

            Assert.AreEqual(1f, door.Openness, 1e-4f, "open while the owner is outside");
            Assert.IsTrue(FramesUntil(() => Boss.PoseKey == BossPatrol.RubKey, 10f));
            Assert.IsTrue(FramesUntil(() => door.Openness == 0f, 5f), "closed once it is back and she is gone from the door");
        }

        [Test]
        public void ACancelWhileTheOwnerIsOutsideSnapsItBackToItsChair()
        {
            StartScene(0f);
            Visit.Start();
            Assert.IsTrue(FramesUntil(() => Boss.IsMoving && Boss.Root.position.x > harness.Floor.Office.Doorway.x, 60f), "the owner is out");

            Visit.Cancel();

            Assert.IsFalse(Visit.Present);
            Assert.IsFalse(Visit.Busy);
            Assert.AreEqual(0f, Vector3.Distance(Boss.Home, Boss.Root.position), 1e-4f);
            Assert.AreEqual(FactoryCast.SeatedKey, Boss.PoseKey);
            bool stirred = false;
            FramesUntil(() =>
            {
                stirred |= Boss.IsMoving || Boss.PoseKey == BossPatrol.KickKey || Boss.PoseKey == BossPatrol.RubKey || Visit.Present;
                return false;
            }, 30f);
            Assert.IsFalse(stirred, "the called-off visit's remaining moments do nothing");
        }
    }
}
