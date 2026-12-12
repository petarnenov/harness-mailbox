using Factory.Choreography;
using Factory.Data;
using Factory.Robots;
using NUnit.Framework;
using UnityEngine;

namespace Factory.Tests.Choreography
{
    public sealed class StatusLoopTests
    {
        [TestCase("working", LoopKind.Work)]
        [TestCase("waiting", LoopKind.Waiting)]
        [TestCase("blocked", LoopKind.Blocked)]
        [TestCase("idle", LoopKind.None)]
        [TestCase(null, LoopKind.None)]
        [TestCase("sleeping", LoopKind.None)]
        public void WorkingWaitingBlockedIdle(string activity, LoopKind expected)
        {
            Assert.AreEqual(expected, StatusLoops.Select(activity, false));
        }

        [TestCase("working", LoopKind.Work)]
        [TestCase("waiting", LoopKind.Waiting)]
        [TestCase("blocked", LoopKind.Blocked)]
        [TestCase("idle", LoopKind.None)]
        [TestCase(null, LoopKind.None)]
        public void LaneStatusSelectsTheLoopForItsBox(string status, LoopKind expected)
        {
            FactoryLane lane = TestData.Lane("s1", status);

            Assert.AreEqual(expected, StatusLoops.Select(lane, TestData.Box("t1", "s1", false, true), false));
        }

        [Test]
        public void ABlockedLaneShowsThePadlockOnlyOnTheBoxTheReportNames()
        {
            FactoryLane blocked = TestData.Lane("s1", "blocked");

            Assert.AreEqual(LoopKind.Blocked, StatusLoops.Select(blocked, TestData.Box("t1", "s1", false, true), false));
            Assert.AreEqual(LoopKind.None, StatusLoops.Select(blocked, TestData.Box("t2", "s1", false, false), false));
        }

        [TestCase("working", LoopKind.Work)]
        [TestCase("waiting", LoopKind.Waiting)]
        [TestCase("idle", LoopKind.None)]
        [TestCase(null, LoopKind.None)]
        public void TheReportedBlockedMarkOnlyDecidesThePadlock(string status, LoopKind expected)
        {
            FactoryLane lane = TestData.Lane("s1", status);

            Assert.AreEqual(expected, StatusLoops.Select(lane, TestData.Box("t1", "s1", false, false), false));
            Assert.AreEqual(expected, StatusLoops.Select(lane, TestData.Box("t1", "s1", false, true), false));
        }

        [Test]
        public void BlockResolvedSuppressesPadlock()
        {
            Assert.AreEqual(LoopKind.Blocked, StatusLoops.Select("blocked", false));
            Assert.AreEqual(LoopKind.None, StatusLoops.Select("blocked", true));

            FactoryLane blocked = TestData.Lane("s1", "blocked");
            Assert.AreEqual(LoopKind.Blocked, StatusLoops.Select(blocked, TestData.Box("t1", "s1", false, true), false));
            Assert.AreEqual(LoopKind.None, StatusLoops.Select(blocked, TestData.Box("t1", "s1", true, true), false));
            Assert.AreEqual(LoopKind.None, StatusLoops.Select(blocked, TestData.Box("t1", "s1", true, false), false));
        }

        [Test]
        public void ResolvingABlockOnlyAffectsThePadlock()
        {
            Assert.AreEqual(LoopKind.Work, StatusLoops.Select("working", true));
            Assert.AreEqual(LoopKind.Waiting, StatusLoops.Select("waiting", true));
        }

        [Test]
        public void ReplayAlwaysShowsTheWorkLoopWhateverTheLaneReports()
        {
            FactoryBox resolved = TestData.Box("t1", "s1", true);

            Assert.AreEqual(LoopKind.Work, StatusLoops.Select(TestData.Lane("s1", "blocked"), resolved, true));
            Assert.AreEqual(LoopKind.Work, StatusLoops.Select(TestData.Lane("s1", "idle"), TestData.Box("t1", "s1"), true));
            Assert.AreEqual(LoopKind.Work, StatusLoops.Select(TestData.Lane("s1"), TestData.Box("t1", "s1"), true));
            Assert.AreEqual(LoopKind.Work, StatusLoops.Select(TestData.Lane("s1", "blocked"), TestData.Box("t1", "s1", false, false), true));
        }

        [TestCase(0, WorkGlyph.Magnifier)]
        [TestCase(1, WorkGlyph.Code)]
        [TestCase(2, WorkGlyph.Document)]
        [TestCase(3, WorkGlyph.Checklist)]
        [TestCase(9, WorkGlyph.Document)]
        public void EachStationShowsItsOwnWorkGlyph(int station, WorkGlyph expected)
        {
            Assert.AreEqual(expected, StatusLoops.GlyphFor(station));
        }

        [TestCase(-4, RobotStation.Investigating)]
        [TestCase(1, RobotStation.Implementation)]
        [TestCase(2, RobotStation.Review)]
        [TestCase(3, RobotStation.Verification)]
        [TestCase(8, RobotStation.Verification)]
        public void WorkStationClampsToTheFourStations(int station, RobotStation expected)
        {
            Assert.AreEqual(expected, StatusLoops.WorkStation(station));
        }

        [Test]
        public void TheWorkGlyphTravelsOutAndBackBetweenTheRobotAndTheBox()
        {
            Assert.AreEqual(0f, StatusLoops.GlyphTravel(0f), 1e-5f);
            Assert.AreEqual(1f, StatusLoops.GlyphTravel(StatusLoops.GlyphTravelSeconds), 1e-5f);
            Assert.AreEqual(0f, StatusLoops.GlyphTravel(2f * StatusLoops.GlyphTravelSeconds), 1e-5f);
        }

        [Test]
        public void TheWaitingEnvelopePulsesAroundItsRestSize()
        {
            Assert.AreEqual(1f, StatusLoops.PulseScale(0f), 1e-5f);
            Assert.AreEqual(1.12f, StatusLoops.PulseScale(StatusLoops.PulseSeconds * 0.25f), 1e-4f);
            Assert.AreEqual(0.88f, StatusLoops.PulseScale(StatusLoops.PulseSeconds * 0.75f), 1e-4f);
        }

        [Test]
        public void GlyphPositionsFollowTheirLoop()
        {
            Vector3 post = new Vector3(0f, 1.25f, 5f);
            Vector3 spot = new Vector3(3f, 1f, 0f);

            Assert.AreEqual(post, StatusLoops.GlyphPosition(LoopKind.Work, 0f, post, spot));
            Vector3 atBox = StatusLoops.GlyphPosition(LoopKind.Work, StatusLoops.GlyphTravelSeconds, post, spot);
            Assert.AreEqual(0f, Vector3.Distance(spot + Vector3.up * StatusLoops.GlyphHeight, atBox), 1e-4f);
            Assert.AreEqual(spot + Vector3.up * StatusLoops.EnvelopeHeight, StatusLoops.GlyphPosition(LoopKind.Waiting, 0f, post, spot));
            Assert.AreEqual(spot + Vector3.up * StatusLoops.PadlockHeight, StatusLoops.GlyphPosition(LoopKind.Blocked, 3f, post, spot));
            Assert.AreEqual(spot, StatusLoops.GlyphPosition(LoopKind.None, 1f, post, spot));
        }
    }
}
