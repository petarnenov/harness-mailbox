using System.Linq;
using Factory.Choreography;
using Factory.Data;
using NUnit.Framework;

namespace Factory.Tests.Choreography
{
    public sealed class ReplayRulesTests
    {
        static FactoryScope Scope(string json)
        {
            Assert.IsTrue(FactoryScope.TryParse(TestData.Q(json), out FactoryScope scope));
            return scope;
        }

        [Test]
        public void ATaskWithABoxInScopeCanBeReplayed()
        {
            FactoryPlan plan = TestData.SamplePlan();

            Assert.IsTrue(ReplayRules.IsAvailable(plan, FactoryScope.Open, "t2"));
        }

        [TestCase(null)]
        [TestCase("")]
        [TestCase("nobody")]
        public void NoTaskUnknownTaskOrEmptyIdCannotBeReplayed(string taskId)
        {
            Assert.IsFalse(ReplayRules.IsAvailable(TestData.SamplePlan(), FactoryScope.Open, taskId));
        }

        [Test]
        public void ATaskOutsideTheScopeCannotBeReplayed()
        {
            FactoryScope scope = Scope("{'limited':true,'taskIds':['t1']}");

            Assert.IsTrue(ReplayRules.IsAvailable(TestData.SamplePlan(), scope, "t1"));
            Assert.IsFalse(ReplayRules.IsAvailable(TestData.SamplePlan(), scope, "t3"));
        }

        [Test]
        public void TasksAreListedMostRecentlyActiveFirstWithTheirTitles()
        {
            var tasks = ReplayRules.Tasks(TestData.SamplePlan(), FactoryScope.Open);

            Assert.AreEqual(new[] { "t2", "t3", "t1" }, tasks.Select(task => task.TaskId).ToArray());
            Assert.AreEqual("Title t2", tasks[0].Title);
        }

        [Test]
        public void TheTaskListOffersOnlyTasksInScope()
        {
            var tasks = ReplayRules.Tasks(TestData.SamplePlan(), Scope("{'limited':true,'taskIds':['t1','t3']}"));

            Assert.AreEqual(new[] { "t3", "t1" }, tasks.Select(task => task.TaskId).ToArray());
        }

        [Test]
        public void AnEmptyLimitedScopeOffersNothing()
        {
            Assert.AreEqual(0, ReplayRules.Tasks(TestData.SamplePlan(), Scope("{'limited':true,'taskIds':[]}")).Count);
        }

        [Test]
        public void BoxesWithoutEventsComeLastInPayloadOrder()
        {
            FactoryPlan plan = TestData.Plan(TestData.PayloadJson(TestData.LaneJson("s1"),
                TestData.BoxJson("a", "s1") + "," + TestData.BoxJson("b", "s1") + "," + TestData.BoxJson("c", "s1"),
                TestData.EventJson("e1", "c", "enter", "investigating")));

            var tasks = ReplayRules.Tasks(plan, FactoryScope.Open);

            Assert.AreEqual(new[] { "c", "a", "b" }, tasks.Select(task => task.TaskId).ToArray());
        }

        [Test]
        public void LastStepIndexIsTheLatestStepOfTheTaskOrMinusOne()
        {
            FactoryPlan plan = TestData.SamplePlan();

            Assert.AreEqual(1, ReplayRules.LastStepIndex(plan, "t1"));
            Assert.AreEqual(5, ReplayRules.LastStepIndex(plan, "t2"));
            Assert.AreEqual(-1, ReplayRules.LastStepIndex(plan, "nobody"));
        }

        [Test]
        public void TheStatusKeysAreTheFixedHostVocabulary()
        {
            Assert.AreEqual("factory.replaying", ReplayRules.StatusKey(true));
            Assert.AreEqual("factory.ok", ReplayRules.StatusKey(false));
            Assert.AreEqual("factory.loading", ChoreoStatus.Loading);
            Assert.AreEqual("factory.unavailable", ChoreoStatus.Unavailable);
            Assert.AreEqual("factory.invalid", ChoreoStatus.Invalid);
            Assert.AreEqual("factory.empty", ChoreoStatus.Empty);
            Assert.AreEqual("factory.ok", ChoreoStatus.Ok);
        }
    }
}
