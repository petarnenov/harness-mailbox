using System.Linq;
using Factory.Data;
using NUnit.Framework;

namespace Factory.Tests.Data
{
    public sealed class FactoryPlaybackTests
    {
        static FactoryPlan Plan(string lanes, string boxes = "", string events = "")
        {
            return TestData.Plan(TestData.PayloadJson(lanes, boxes, events));
        }

        [Test]
        public void SplitSeparatesPlayedIdsFromFreshOnesInPayloadOrder()
        {
            FactoryPlan plan = TestData.SamplePlan();
            var playback = new FactoryPlayback();
            playback.MarkPlayed("e5");
            playback.MarkPlayed("e1");

            FactorySplit split = playback.Split(plan);

            Assert.AreEqual(new[] { "e1", "e5" }, split.Played.Select(step => step.Id).ToArray());
            Assert.AreEqual(new[] { "e2", "e3", "e4", "e6" }, split.Fresh.Select(step => step.Id).ToArray());
        }

        [Test]
        public void ShowCurrentStateCountsEveryKnownEventAsPlayedAndLeavesReplay()
        {
            var playback = new FactoryPlayback();
            playback.StartReplay("t1");

            playback.ShowCurrentState(TestData.SamplePlan());

            Assert.IsFalse(playback.Replaying);
            Assert.AreEqual(string.Empty, playback.ReplayId);
            CollectionAssert.AreEquivalent(TestData.ValidEventIds, playback.PlayedIds);
            Assert.AreEqual(0, playback.Split(TestData.SamplePlan()).Fresh.Count);
        }

        [Test]
        public void StartReplayForgetsPlayedIdsAndRemembersTheTask()
        {
            var playback = new FactoryPlayback();
            playback.MarkPlayed("e1");

            playback.StartReplay("t2");

            Assert.IsTrue(playback.Replaying);
            Assert.AreEqual("t2", playback.ReplayId);
            Assert.AreEqual(0, playback.PlayedIds.Count);
            Assert.IsFalse(playback.IsPlayed("e1"));
        }

        [Test]
        public void StartReplayWithoutATaskIsNotAReplay()
        {
            var playback = new FactoryPlayback();

            playback.StartReplay(null);

            Assert.IsFalse(playback.Replaying);
        }

        [Test]
        public void EventsOfTasksHiddenByTheScopeCountAsPlayed()
        {
            FactoryPlan full = TestData.SamplePlan();
            FactoryScope.TryParse(TestData.Q("{'limited':true,'taskIds':['t1']}"), out FactoryScope scope);
            var playback = new FactoryPlayback();

            playback.MarkHiddenPlayed(full, scope);

            CollectionAssert.AreEquivalent(new[] { "e3", "e4", "e5", "e6" }, playback.PlayedIds);
        }

        [Test]
        public void FirstLoadMeansNoSceneYetOrAChangedMode()
        {
            FactoryPlan demo = TestData.SamplePlan();
            FactoryPlan live = TestData.Plan(TestData.PayloadJson(string.Empty, string.Empty, string.Empty, "live"));

            Assert.IsTrue(FactoryPlayback.IsFirstLoad(null, demo));
            Assert.IsFalse(FactoryPlayback.IsFirstLoad(demo, TestData.SamplePlan()));
            Assert.IsTrue(FactoryPlayback.IsFirstLoad(demo, live));
        }

        [Test]
        public void SceneKeyIsAnExactDeterministicEncoding()
        {
            FactoryPlan plan = Plan(TestData.LaneJson("s1"), TestData.BoxJson("t1", "s1"), TestData.EventJson("e1", "t1", "enter", "investigating"));

            string key = FactoryPlayback.SceneKey(plan, string.Empty, 1);

            Assert.AreEqual(TestData.Q("[[['s1','alpha',null,false]],[['t1','s1',false,false]],[['e1','" + TestData.At + "','t1','enter','investigating',null]]]"), key);
        }

        [Test]
        public void SceneKeyOnlyCoversTheRequestedNumberOfSteps()
        {
            FactoryPlan plan = TestData.SamplePlan();

            Assert.AreNotEqual(FactoryPlayback.SceneKey(plan, string.Empty, 2), FactoryPlayback.SceneKey(plan, string.Empty, 3));
            Assert.AreEqual(FactoryPlayback.SceneKey(plan, string.Empty, 0), FactoryPlayback.SceneKey(plan, string.Empty, -5));
            Assert.AreEqual(FactoryPlayback.SceneKey(plan, string.Empty, plan.Steps.Count), FactoryPlayback.SceneKey(plan, string.Empty, 99));
        }

        [Test]
        public void SceneKeyChangesWhenALaneGainsOrLosesAnOpenIncidentButNotWithTheIncidentIds()
        {
            string Key(string incidents) => FactoryPlayback.SceneKey(Plan(TestData.LaneJson("s1", "alpha", null, null, incidents)), string.Empty, 0);

            Assert.AreNotEqual(Key("['i-1']"), Key("[]"));
            Assert.AreEqual(Key("['i-1']"), Key("['i-2','i-3']"));
            Assert.AreEqual(Key("[]"), Key(null));
        }

        [Test]
        public void SceneKeyChangesWhenTheLaneReportChanges()
        {
            string Key(string status) => FactoryPlayback.SceneKey(Plan(TestData.LaneJson("s1", "alpha", null, TestData.StatusJson(status))), string.Empty, 0);

            Assert.AreNotEqual(Key("working"), Key("waiting"));
            Assert.AreNotEqual(Key("waiting"), Key("blocked"));
            Assert.AreEqual(Key("idle"), FactoryPlayback.SceneKey(Plan(TestData.LaneJson("s1")), string.Empty, 0), "idle reads like no report");
        }

        [Test]
        public void SceneKeyOfAReplayIgnoresTheLaneReport()
        {
            FactoryPlan blocked = Plan(TestData.LaneJson("s1", "alpha", null, TestData.StatusJson("blocked")));
            FactoryPlan idle = Plan(TestData.LaneJson("s1", "alpha", null, TestData.StatusJson("idle")));

            Assert.AreEqual(FactoryPlayback.SceneKey(blocked, "t1", 0), FactoryPlayback.SceneKey(idle, "t1", 0));
            Assert.AreNotEqual(FactoryPlayback.SceneKey(blocked, string.Empty, 0), FactoryPlayback.SceneKey(idle, string.Empty, 0));
        }

        [Test]
        public void SceneKeyShowsTheReportedBlockedMarkOnlyOutsideAReplay()
        {
            string lane = TestData.LaneJson("s1");
            FactoryPlan marked = Plan(lane, TestData.BoxJson("t1", "s1", "'reported_blocked':true"));
            FactoryPlan plain = Plan(lane, TestData.BoxJson("t1", "s1"));

            Assert.AreNotEqual(FactoryPlayback.SceneKey(marked, string.Empty, 0), FactoryPlayback.SceneKey(plain, string.Empty, 0));
            Assert.AreEqual(FactoryPlayback.SceneKey(marked, "t1", 0), FactoryPlayback.SceneKey(plain, "t1", 0));
        }

        [Test]
        public void SceneKeyShowsABlockResolutionOnlyOutsideAReplay()
        {
            string lane = TestData.LaneJson("s1");
            FactoryPlan resolved = Plan(lane, TestData.BoxJson("t1", "s1", "'block_resolved':true"));
            FactoryPlan open = Plan(lane, TestData.BoxJson("t1", "s1"));

            Assert.AreNotEqual(FactoryPlayback.SceneKey(resolved, string.Empty, 0), FactoryPlayback.SceneKey(open, string.Empty, 0));
            Assert.AreEqual(FactoryPlayback.SceneKey(resolved, "t1", 0), FactoryPlayback.SceneKey(open, "t1", 0));
        }

        [Test]
        public void IdenticalRefreshIsTheSameSceneAndAnAppendedStepIsStillTheSameOverTheKnownSteps()
        {
            var playback = new FactoryPlayback();
            FactoryPlan current = Plan(TestData.ValidLanes, TestData.ValidBoxes, TestData.EventJson("e1", "t1", "enter", "investigating"));
            FactoryPlan same = Plan(TestData.ValidLanes, TestData.ValidBoxes, TestData.EventJson("e1", "t1", "enter", "investigating"));
            FactoryPlan longer = Plan(TestData.ValidLanes, TestData.ValidBoxes,
                TestData.EventJson("e1", "t1", "enter", "investigating") + "," + TestData.EventJson("e2", "t1", "move", "review"));
            FactoryPlan otherLanes = Plan(TestData.LaneJson("s1", "alpha", "Ada"), TestData.BoxJson("t1", "s1"), TestData.EventJson("e1", "t1", "enter", "investigating"));

            Assert.IsTrue(playback.IsSameScene(same, current));
            Assert.IsTrue(playback.IsSameScene(longer, current));
            Assert.IsFalse(playback.IsSameScene(otherLanes, current));
        }
    }
}
