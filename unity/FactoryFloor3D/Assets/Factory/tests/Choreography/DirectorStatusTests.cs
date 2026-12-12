using Factory.Choreography;
using Factory.Floor;
using NUnit.Framework;
using UnityEngine;

namespace Factory.Tests.Choreography
{
    /// <summary>Port of the lane status loop tests: working, waiting and blocked symbols, the resolved padlock and the replay override.</summary>
    public sealed class DirectorStatusTests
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

        static string PayloadWith(string laneStatus, string boxExtra = null)
        {
            string status = laneStatus == null ? null : TestData.StatusJson(laneStatus);
            string lanes = TestData.LaneJson("s1", "alpha", "Ada", status);
            string events = TestData.EventJson("e1", "t1", "enter", "investigating") + "," + TestData.EventJson("e2", "t1", "move", "implementation");
            return TestData.PayloadJson(lanes, TestData.BoxJson("t1", "s1", boxExtra), events);
        }

        [TestCase("working", null, "Glyph_Work")]
        [TestCase("waiting", null, "Glyph_Waiting")]
        [TestCase("blocked", null, null)]
        [TestCase("blocked", "'reported_blocked':false", null)]
        [TestCase("blocked", "'reported_blocked':'true'", null)]
        [TestCase("blocked", "'reported_blocked':true", "Glyph_Blocked")]
        [TestCase("blocked", "'reported_blocked':true,'block_resolved':true", null)]
        [TestCase("blocked", "'reported_blocked':true,'block_resolved':'true'", "Glyph_Blocked")]
        [TestCase("blocked", "'block_resolved':true", null)]
        [TestCase("working", "'reported_blocked':true", "Glyph_Work")]
        [TestCase("working", "'block_resolved':true", "Glyph_Work")]
        [TestCase("idle", null, null)]
        [TestCase(null, null, null)]
        public void EachBoxStaysAtItsStationAndShowsTheReportedLaneStatus(string laneStatus, string boxExtra, string expectedGlyph)
        {
            harness = new DirectorHarness();

            harness.Adopt(PayloadWith(laneStatus, boxExtra));

            Assert.IsTrue(harness.Box("t1").Visible);
            string[] glyphs = { "Glyph_Work", "Glyph_Waiting", "Glyph_Blocked" };
            foreach (string glyph in glyphs)
            {
                Assert.AreEqual(glyph == expectedGlyph, harness.Find(glyph) != null, glyph);
            }
        }

        static string TwoLanePayload(string firstStatus, string secondStatus)
        {
            string lanes = TestData.LaneJson("s1", "alpha", "Ada", TestData.StatusJson(firstStatus)) + "," + TestData.LaneJson("s2", "beta", "Bob", TestData.StatusJson(secondStatus));
            return TestData.PayloadJson(lanes, TestData.BoxJson("t1", "s1"), string.Empty);
        }

        static Color SignColourOf(DirectorHarness director, int laneIndex)
        {
            return director.Floor.Lanes[laneIndex].Root.Find("LaneSign").Find("SignBoard").GetComponent<Renderer>().sharedMaterial.GetColor("_BaseColor");
        }

        [Test]
        public void ABusyLaneSignIsRedWhileAnIdleLaneSignIsGreen()
        {
            harness = new DirectorHarness();

            harness.Adopt(TwoLanePayload("working", "idle"));

            Assert.IsTrue(harness.Floor.Lanes[0].Busy);
            Assert.IsFalse(harness.Floor.Lanes[1].Busy);
            Assert.AreEqual(FloorMaterials.Rgb(0xc62828).r, SignColourOf(harness, 0).r, 1e-3f);
            Assert.AreEqual(LaneAnchors.FreeSignColor.g, SignColourOf(harness, 1).g, 1e-3f);
            Assert.AreEqual(LaneAnchors.FreeSignColor.r, SignColourOf(harness, 1).r, 1e-3f);
        }

        [Test]
        public void ALaneSignFollowsRefreshesThatChangeTheBusyState()
        {
            harness = new DirectorHarness();
            harness.Adopt(TwoLanePayload("idle", "idle"));
            Assert.IsFalse(harness.Floor.Lanes[0].Busy);

            harness.Adopt(TwoLanePayload("working", "idle"));
            Assert.IsTrue(harness.Floor.Lanes[0].Busy, "turns busy");
            Assert.AreEqual(FloorMaterials.Rgb(0xc62828).r, SignColourOf(harness, 0).r, 1e-3f);

            harness.Adopt(TwoLanePayload("idle", "idle"));
            Assert.IsFalse(harness.Floor.Lanes[0].Busy, "turns free again");
            Assert.AreEqual(LaneAnchors.FreeSignColor.r, SignColourOf(harness, 0).r, 1e-3f);
        }

        [Test]
        public void ThePadlockHangsOverTheBoxAndFacesTheCamera()
        {
            harness = new DirectorHarness();
            harness.Adopt(PayloadWith("blocked", "'reported_blocked':true"));

            harness.Pump(0.1f);

            Transform padlock = harness.Find("Glyph_Blocked");
            Vector3 spot = harness.SpotFor(0, 1, 0);
            Assert.AreEqual(0f, Vector3.Distance(spot + Vector3.up * StatusLoops.PadlockHeight, padlock.position), 1e-3f);
            Assert.AreEqual(0f, Quaternion.Angle(Quaternion.identity, padlock.rotation), 1e-3f);
        }

        [Test]
        public void TheWorkingGlyphTravelsBetweenTheRobotAndTheBox()
        {
            harness = new DirectorHarness();
            harness.Adopt(PayloadWith("working"));
            Transform glyph = harness.Find("Glyph_Work");
            Vector3 spot = harness.SpotFor(0, 1, 0);

            harness.Pump(StatusLoops.GlyphTravelSeconds);
            Vector3 atBox = glyph.position;
            harness.Pump(StatusLoops.GlyphTravelSeconds);

            Assert.AreEqual(0f, Vector3.Distance(spot + Vector3.up * StatusLoops.GlyphHeight, atBox), 0.15f);
            Assert.Greater(Vector3.Distance(atBox, glyph.position), 0.5f, "it returns to the robot");
        }

        [Test]
        public void TheWaitingEnvelopeBreathesInSize()
        {
            harness = new DirectorHarness();
            harness.Adopt(PayloadWith("waiting"));
            Transform envelope = harness.Find("Glyph_Waiting");

            harness.Pump(StatusLoops.PulseSeconds * 0.25f);
            float large = envelope.localScale.x;
            harness.Pump(StatusLoops.PulseSeconds * 0.5f);

            Assert.Greater(large, 1.05f);
            Assert.Less(envelope.localScale.x, 0.95f);
        }

        [Test]
        public void AReplayShowsTheWorkAnimationWhateverTheLaneReports()
        {
            harness = new DirectorHarness();
            harness.Adopt(PayloadWith("blocked", "'reported_blocked':true"));
            harness.Replay("t1");

            Assert.IsTrue(harness.PumpUntil(() => harness.FinishedSteps == 2, 6f));

            Assert.IsNotNull(harness.Find("Glyph_Work"));
            Assert.IsNull(harness.Find("Glyph_Blocked"));
        }

        [Test]
        public void ARefreshThatReportsABlockResolvedClearsOnlyThatPadlock()
        {
            harness = new DirectorHarness();
            harness.Adopt(PayloadWith("blocked", "'reported_blocked':true"));
            Assert.IsNotNull(harness.Find("Glyph_Blocked"));

            harness.Adopt(PayloadWith("blocked", "'reported_blocked':true,'block_resolved':true"));

            Assert.IsNull(harness.Find("Glyph_Blocked"));
        }

        [Test]
        public void ARefreshMovingTheReportedBlockedMarkToAnotherBoxMovesThePadlockOfAStillBlockedLane()
        {
            string Payload(string firstExtra, string secondExtra)
            {
                string lanes = TestData.LaneJson("s1", "alpha", "Ada", TestData.StatusJson("blocked"));
                string boxes = TestData.BoxJson("t1", "s1", firstExtra) + "," + TestData.BoxJson("t2", "s1", secondExtra);
                string events = TestData.EventJson("e1", "t1", "enter", "investigating") + "," + TestData.EventJson("e2", "t2", "enter", "investigating")
                    + "," + TestData.EventJson("e3", "t2", "move", "implementation");
                return TestData.PayloadJson(lanes, boxes, events);
            }
            harness = new DirectorHarness();
            harness.Adopt(Payload("'reported_blocked':true", null));
            harness.Pump(0.1f);
            Vector3 overT1 = harness.SpotFor(0, 0, 0) + Vector3.up * StatusLoops.PadlockHeight;
            Assert.AreEqual(0f, Vector3.Distance(overT1, harness.Find("Glyph_Blocked").position), 1e-3f, "the padlock hangs over t1");

            harness.Adopt(Payload(null, "'reported_blocked':true"));
            harness.Pump(0.1f);
            Vector3 overT2 = harness.SpotFor(0, 1, 0) + Vector3.up * StatusLoops.PadlockHeight;

            Assert.AreEqual(0f, Vector3.Distance(overT2, harness.Find("Glyph_Blocked").position), 1e-3f, "the padlock moved over t2");
        }

        [Test]
        public void AnEquivalentRefreshKeepsTheSameLoopAndAChangedReportReplacesIt()
        {
            harness = new DirectorHarness();
            harness.Adopt(PayloadWith("waiting"));
            Transform before = harness.Find("Glyph_Waiting");

            harness.Adopt(PayloadWith("waiting"));
            Assert.AreSame(before, harness.Find("Glyph_Waiting"), "the same scene keeps its loop");

            harness.Adopt(PayloadWith("blocked", "'reported_blocked':true"));
            Assert.IsNull(harness.Find("Glyph_Waiting"));
            Assert.IsNotNull(harness.Find("Glyph_Blocked"));
        }

        [Test]
        public void ARobotAtAWorkingStationHoldsItsWorkPose()
        {
            harness = new DirectorHarness();
            harness.Adopt(PayloadWith("working"));
            Transform writer = harness.Find("Robot_Writer");
            var motor = writer.GetComponent<Factory.Robots.RobotMotor>();
            var idleTester = harness.Find("Robot_Reviewer").GetComponent<Factory.Robots.RobotMotor>();

            motor.Tick(1f);
            idleTester.Tick(1f);

            float working = Quaternion.Angle(Quaternion.identity, motor.Rig.Current.Get(Factory.Robots.RobotJoint.ShoulderR));
            float resting = Quaternion.Angle(Quaternion.identity, idleTester.Rig.Current.Get(Factory.Robots.RobotJoint.ShoulderR));
            Assert.Greater(working, resting + 15f);
        }
    }
}
