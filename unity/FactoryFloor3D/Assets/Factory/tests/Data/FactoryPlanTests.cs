using System.Collections.Generic;
using System.Linq;
using Factory.Core;
using Factory.Data;
using NUnit.Framework;

namespace Factory.Tests.Data
{
    public sealed class FactoryPlanTests
    {
        [Test]
        public void KeepsValidItemsAndDropsMalformedDuplicatesAndInconsistentSteps()
        {
            string lanes = TestData.ValidLanes + ",null,'text',"
                + TestData.LaneJson("s1", "dup", "Duplicate") + ","
                + TestData.LaneJson("", "alpha") + ","
                + TestData.LaneJson("s9", "");
            string boxes = TestData.ValidBoxes + ","
                + TestData.BoxJson("t1", "s2") + ","
                + TestData.BoxJson("t5", "unknown") + ","
                + "{'task_id':'t6','session_id':'s1'},7";
            string events = TestData.ValidEvents + ","
                + TestData.EventJson("e1", "t3", "enter", "review") + ","
                + TestData.EventJson("e-unknown", "nobody", "enter", "investigating") + ","
                + TestData.EventJson("e-kind", "t1", "jump", "review") + ","
                + TestData.EventJson("e-stage", "t1", "move", "attic") + ","
                + TestData.EventJson("e-gate", "t1", "refuse", "review", "g3") + ","
                + TestData.EventJson("e-nogate", "t1", "refuse", "review") + ","
                + TestData.EventJson("e-twice", "t1", "enter", "investigating") + ","
                + TestData.EventJson("e-after-exit", "t2", "move", "review") + ","
                + "{'at':'x','task_id':'t1','kind':'move','stage':'review'},null";

            FactoryPlan plan = TestData.Plan(TestData.PayloadJson(lanes, boxes, events));

            Assert.AreEqual(new[] { "s1", "s2" }, plan.Lanes.Select(lane => lane.SessionId).ToArray());
            Assert.AreEqual("Ada", plan.Lanes[0].Name);
            Assert.AreEqual("working", plan.Lanes[0].LastStatus.Status);
            Assert.IsFalse(plan.Lanes[0].HasIncident);
            Assert.AreEqual("beta", plan.Lanes[1].Project);
            Assert.AreEqual("s2", plan.Lanes[1].Name, "a lane without a session name is named by its id");
            Assert.IsNull(plan.Lanes[1].LastStatus);
            Assert.AreEqual(new[] { "t1", "t2", "t3" }, plan.Boxes.Select(box => box.TaskId).ToArray());
            Assert.AreEqual("s1", plan.Boxes[0].LaneId, "the first duplicate wins");
            Assert.AreEqual(TestData.ValidEventIds, plan.Steps.Select(step => step.Id).ToArray());
            Assert.AreEqual(FactoryConstants.Stations, plan.Stations);
            Assert.AreEqual("demo", plan.Mode);
        }

        [TestCase("")]
        [TestCase("not json at all")]
        [TestCase("[]")]
        [TestCase("7")]
        [TestCase("null")]
        [TestCase("'text'")]
        [TestCase("{'lanes':")]
        public void PayloadThatIsNotAnObjectFailsWithTheFixedInvalidKey(string json)
        {
            FactoryPlanResult result = FactoryPlan.FromJson(TestData.Q(json));

            Assert.IsFalse(result.Ok);
            Assert.IsNull(result.Plan);
            Assert.AreEqual(FactoryStatusKeys.Invalid, result.FailureKey);
        }

        [Test]
        public void WrongTypedCollectionsGiveAnEmptyPlanWithoutThrowing()
        {
            FactoryPlan plan = TestData.Plan("{'lanes':'x','boxes':5,'events':{}}");

            Assert.AreEqual(0, plan.Lanes.Count);
            Assert.AreEqual(0, plan.Boxes.Count);
            Assert.AreEqual(0, plan.Steps.Count);
            Assert.AreEqual(string.Empty, plan.Mode);
        }

        [Test]
        public void LastStatusOutsideTheProtocolOrWithoutTimeIsDropped()
        {
            string lanes = string.Join(",", new[]
            {
                TestData.LaneJson("a", "p", "A", "{'status':'sleeping','at':'" + TestData.At + "'}"),
                TestData.LaneJson("b", "p", "B", "{'status':'idle'}"),
                TestData.LaneJson("c", "p", "C", "'idle'"),
                TestData.LaneJson("d", "p", "D", TestData.StatusJson("blocked"))
            });

            FactoryPlan plan = TestData.Plan(TestData.PayloadJson(lanes, string.Empty, string.Empty));

            Assert.AreEqual(new[] { false, false, false, true }, plan.Lanes.Select(lane => lane.LastStatus != null).ToArray());
            Assert.AreEqual("blocked", plan.Lanes[3].LastStatus.Status);
            Assert.AreEqual(TestData.At, plan.Lanes[3].LastStatus.At);
        }

        [TestCase("['i-1']", true)]
        [TestCase("['i-1','i-2']", true)]
        [TestCase("[]", false)]
        [TestCase("null", false)]
        [TestCase("'i-1'", false)]
        [TestCase("{'length':1}", false)]
        [TestCase("7", false)]
        public void LaneHasAnIncidentOnlyForANonEmptyList(string incidents, bool expected)
        {
            string lane = TestData.LaneJson("s1", "alpha", null, null, incidents);

            FactoryPlan plan = TestData.Plan(TestData.PayloadJson(lane, string.Empty, string.Empty));

            Assert.AreEqual(expected, plan.Lanes[0].HasIncident);
        }

        [Test]
        public void MissingIncidentsFieldMeansNoIncident()
        {
            FactoryPlan plan = TestData.Plan(TestData.PayloadJson(TestData.LaneJson("s1"), string.Empty, string.Empty));

            Assert.IsFalse(plan.Lanes[0].HasIncident);
        }

        [TestCase("true", true)]
        [TestCase("false", false)]
        [TestCase("'true'", false)]
        [TestCase("1", false)]
        [TestCase("null", false)]
        public void BlockResolvedIsOnlyTrueForABooleanTrue(string value, bool expected)
        {
            string box = TestData.BoxJson("t1", "s1", "'block_resolved':" + value);

            FactoryPlan plan = TestData.Plan(TestData.PayloadJson(TestData.LaneJson("s1"), box, string.Empty));

            Assert.AreEqual(expected, plan.Boxes[0].BlockResolved);
        }

        [TestCase("true", true)]
        [TestCase("false", false)]
        [TestCase("'true'", false)]
        [TestCase("1", false)]
        [TestCase("null", false)]
        public void ReportedBlockedIsOnlyTrueForABooleanTrue(string value, bool expected)
        {
            string box = TestData.BoxJson("t1", "s1", "'reported_blocked':" + value);

            FactoryPlan plan = TestData.Plan(TestData.PayloadJson(TestData.LaneJson("s1"), box, string.Empty));

            Assert.AreEqual(expected, plan.Boxes[0].ReportedBlocked);
        }

        [Test]
        public void ABoxWithoutReportedBlockedIsNotMarkedAndTheTwoFlagsAreIndependent()
        {
            string unmarked = TestData.BoxJson("t1", "s1");
            string both = TestData.BoxJson("t2", "s1", "'reported_blocked':true,'block_resolved':true");
            string resolvedOnly = TestData.BoxJson("t3", "s1", "'block_resolved':true");

            FactoryPlan plan = TestData.Plan(TestData.PayloadJson(TestData.LaneJson("s1"), unmarked + "," + both + "," + resolvedOnly, string.Empty));

            Assert.IsFalse(plan.Boxes[0].ReportedBlocked);
            Assert.IsTrue(plan.Boxes[1].ReportedBlocked);
            Assert.IsTrue(plan.Boxes[1].BlockResolved);
            Assert.IsFalse(plan.Boxes[2].ReportedBlocked);
            Assert.IsTrue(plan.Boxes[2].BlockResolved);
        }

        [Test]
        public void TheSevenArgumentBoxConstructorLeavesTheBoxUnmarkedAndTheEightArgumentOneMarksIt()
        {
            var plain = new FactoryBox("t1", "Title", "alpha", "s1", string.Empty, false, null);
            var marked = new FactoryBox("t1", "Title", "alpha", "s1", string.Empty, false, null, true);

            Assert.IsFalse(plain.ReportedBlocked);
            Assert.IsTrue(marked.ReportedBlocked);
        }

        [Test]
        public void BoxWithoutStageGetsAnEmptyStageAndOneWithoutTitleIsDropped()
        {
            string noTitle = "{'task_id':'t2','project':'alpha','session_id':'s1'}";

            FactoryPlan plan = TestData.Plan(TestData.PayloadJson(TestData.LaneJson("s1"), TestData.BoxJson("t1", "s1") + "," + noTitle, string.Empty));

            Assert.AreEqual(1, plan.Boxes.Count);
            Assert.AreEqual(string.Empty, plan.Boxes[0].Stage);
        }

        [Test]
        public void ABoxCarriesItsTicketKeys()
        {
            string box = TestData.BoxJson("t1", "s1", "'issue_keys':['GEO-1','GEO-22']");

            FactoryPlan plan = TestData.Plan(TestData.PayloadJson(TestData.LaneJson("s1"), box, string.Empty));

            Assert.AreEqual(new[] { "GEO-1", "GEO-22" }, plan.Boxes[0].IssueKeys.ToArray());
        }

        [TestCase(null)]
        [TestCase("'issue_keys':'GEO-1'")]
        [TestCase("'issue_keys':null")]
        public void ABoxWithoutTicketKeysParsesWithAnEmptyList(string field)
        {
            string box = field == null ? TestData.BoxJson("t1", "s1") : TestData.BoxJson("t1", "s1", field);

            FactoryPlan plan = TestData.Plan(TestData.PayloadJson(TestData.LaneJson("s1"), box, string.Empty));

            Assert.AreEqual(1, plan.Boxes.Count);
            Assert.AreEqual(0, plan.Boxes[0].IssueKeys.Count);
        }

        [Test]
        public void NonStringTicketKeysAreSkipped()
        {
            string box = TestData.BoxJson("t1", "s1", "'issue_keys':[7,null,'',{'k':1},'GEO-3']");

            FactoryPlan plan = TestData.Plan(TestData.PayloadJson(TestData.LaneJson("s1"), box, string.Empty));

            Assert.AreEqual(new[] { "GEO-3" }, plan.Boxes[0].IssueKeys.ToArray());
        }

        [Test]
        public void OnlyARefusalKeepsItsGate()
        {
            string boxes = TestData.BoxJson("t1", "s1");
            string events = TestData.EventJson("a", "t1", "enter", "investigating", "g2") + ","
                + TestData.EventJson("b", "t1", "refuse", "investigating", "report");

            FactoryPlan plan = TestData.Plan(TestData.PayloadJson(TestData.LaneJson("s1"), boxes, events));

            Assert.IsNull(plan.Steps[0].Gate);
            Assert.AreEqual("report", plan.Steps[1].Gate);
        }

        [TestCase("true", true)]
        [TestCase("false", false)]
        [TestCase(null, false)]
        [TestCase("'yes'", false)]
        [TestCase("1", false)]
        public void ALaneIsUnresponsiveOnlyWhenTheFieldIsBooleanTrue(string field, bool expected)
        {
            FactoryPlan plan = TestData.Plan(TestData.PayloadJson(TestData.LaneJson("s1", unresponsive: field), string.Empty, string.Empty));

            Assert.AreEqual(expected, plan.Lanes[0].Unresponsive);
        }

        [Test]
        public void ParsersRejectNonObjects()
        {
            Assert.IsNull(FactoryPlanParser.ParseLane("text"));
            Assert.IsNull(FactoryPlanParser.ParseBox(5d, new HashSet<string>()));
            Assert.IsNull(FactoryPlanParser.ParseStep(null, new HashSet<string>()));
            Assert.IsNull(FactoryPlanParser.ParseLastStatus(null));
        }
    }
}
