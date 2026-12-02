using System.Linq;
using Factory.Data;
using NUnit.Framework;

namespace Factory.Tests.Data
{
    public sealed class FactoryScopeTests
    {
        static FactoryScope Parse(string json)
        {
            Assert.IsTrue(FactoryScope.TryParse(TestData.Q(json), out FactoryScope scope), json);
            return scope;
        }

        [Test]
        public void OpenScopeLimitsNothing()
        {
            Assert.IsFalse(FactoryScope.Open.Limited);
            Assert.AreEqual("open", FactoryScope.Open.Key);
            Assert.AreEqual(0, FactoryScope.Open.TaskIds.Count);
        }

        [Test]
        public void ParsesALimitedScopeKeepingOnlyNonBlankTaskIds()
        {
            FactoryScope scope = Parse("{'limited':true,'taskIds':['b','a','',7,null,'  '],'key':'k1'}");

            Assert.IsTrue(scope.Limited);
            Assert.AreEqual(new[] { "a", "b" }, scope.TaskIds.OrderBy(id => id).ToArray());
            Assert.AreEqual("k1", scope.Key);
        }

        [Test]
        public void MissingKeyDefaultsByWhetherTheScopeIsLimited()
        {
            Assert.AreEqual("open", Parse("{}").Key);
            Assert.AreEqual(string.Empty, Parse("{'limited':true}").Key);
        }

        [Test]
        public void OnlyABooleanTrueLimitsTheScope()
        {
            Assert.IsFalse(Parse("{'limited':'true'}").Limited);
            Assert.IsFalse(Parse("{'limited':1}").Limited);
            Assert.IsTrue(Parse("{'limited':true}").Limited);
        }

        [TestCase("")]
        [TestCase("text")]
        [TestCase("[]")]
        [TestCase("{'limited':")]
        public void MalformedScopeIsRejected(string json)
        {
            Assert.IsFalse(FactoryScope.TryParse(TestData.Q(json), out FactoryScope scope));
            Assert.IsNull(scope);
        }

        [Test]
        public void OpenScopeShowsEveryBoxAndALimitedOneOnlyItsTasks()
        {
            FactoryBox inScope = TestData.Box("t1", "s1");
            FactoryBox outOfScope = TestData.Box("t9", "s1");
            FactoryScope limited = Parse("{'limited':true,'taskIds':['t1'],'key':'k'}");

            Assert.IsTrue(FactoryScope.Open.Shows(outOfScope, string.Empty));
            Assert.IsTrue(limited.Shows(inScope, string.Empty));
            Assert.IsFalse(limited.Shows(outOfScope, string.Empty));
        }

        [Test]
        public void AReplayShowsOnlyItsTaskEvenOutsideTheScope()
        {
            FactoryBox inScope = TestData.Box("t1", "s1");
            FactoryBox outOfScope = TestData.Box("t9", "s1");
            FactoryScope limited = Parse("{'limited':true,'taskIds':['t1']}");

            Assert.IsTrue(FactoryScope.Open.Shows(inScope, "t1"));
            Assert.IsFalse(FactoryScope.Open.Shows(outOfScope, "t1"));
            Assert.IsTrue(limited.Shows(outOfScope, "t9"));
        }

        [Test]
        public void OpenScopeKeepsTheWholePlan()
        {
            FactoryPlan full = TestData.SamplePlan();

            FactoryPlan visible = FactoryScope.Open.VisiblePlan(full, null);

            Assert.AreEqual(full.Lanes.Count, visible.Lanes.Count);
            Assert.AreEqual(full.Boxes.Count, visible.Boxes.Count);
            Assert.AreEqual(full.Steps.Count, visible.Steps.Count);
            Assert.AreEqual(full.Mode, visible.Mode);
        }

        [Test]
        public void LimitedScopeHidesBoxesStepsAndLanesWithoutATaskInScope()
        {
            FactoryPlan full = TestData.SamplePlan();
            FactoryScope scope = Parse("{'limited':true,'taskIds':['t1','t2']}");

            FactoryPlan visible = scope.VisiblePlan(full, string.Empty);

            Assert.AreEqual(new[] { "t1", "t2" }, visible.Boxes.Select(box => box.TaskId).ToArray());
            Assert.AreEqual(new[] { "s1" }, visible.Lanes.Select(lane => lane.SessionId).ToArray());
            Assert.IsTrue(visible.Steps.All(step => step.TaskId == "t1" || step.TaskId == "t2"));
            Assert.AreEqual(new[] { "e1", "e2", "e3", "e6" }, visible.Steps.Select(step => step.Id).ToArray());
        }

        [Test]
        public void EmptyLimitedScopeEmptiesTheFloor()
        {
            FactoryPlan visible = Parse("{'limited':true,'taskIds':[]}").VisiblePlan(TestData.SamplePlan(), string.Empty);

            Assert.AreEqual(0, visible.Lanes.Count);
            Assert.AreEqual(0, visible.Boxes.Count);
            Assert.AreEqual(0, visible.Steps.Count);
        }

        [Test]
        public void ReplayNarrowsTheOpenPlanToOneTaskLaneAndItsSteps()
        {
            FactoryPlan visible = FactoryScope.Open.VisiblePlan(TestData.SamplePlan(), "t3");

            Assert.AreEqual(new[] { "t3" }, visible.Boxes.Select(box => box.TaskId).ToArray());
            Assert.AreEqual(new[] { "s2" }, visible.Lanes.Select(lane => lane.SessionId).ToArray());
            Assert.AreEqual(new[] { "e4", "e5" }, visible.Steps.Select(step => step.Id).ToArray());
        }
    }
}
