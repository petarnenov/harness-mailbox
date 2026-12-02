using System.Linq;
using Factory.Choreography;
using NUnit.Framework;

namespace Factory.Tests.Choreography
{
    public sealed class ChoreographyPhasesTests
    {
        [TestCase("enter", 3)]
        [TestCase("move", 2)]
        [TestCase("refuse", 6)]
        [TestCase("exit", 8)]
        [TestCase("jump", 0)]
        [TestCase("", 0)]
        public void EachEventKindHasItsFixedPhases(string kind, int count)
        {
            Assert.AreEqual(count, ChoreographyPhases.For(kind).Count);
        }

        [TestCase("enter")]
        [TestCase("move")]
        [TestCase("refuse")]
        [TestCase("exit")]
        public void EveryPhaseFitsInsideTheStep(string kind)
        {
            foreach (Phase phase in ChoreographyPhases.For(kind))
            {
                Assert.GreaterOrEqual(phase.Window.Start, 0f, phase.Name);
                Assert.LessOrEqual(phase.Window.End, StepTiming.StepLength, phase.Name);
                Assert.Greater(phase.Window.Duration, 0f, phase.Name);
            }
        }

        [Test]
        public void EnterPhasesFollowEachOtherWithoutGaps()
        {
            Assert.AreEqual(0f, ChoreographyPhases.EnterCarry.Start);
            Assert.AreEqual(ChoreographyPhases.EnterCarry.End, ChoreographyPhases.EnterPlace.Start);
            Assert.AreEqual(ChoreographyPhases.EnterPlace.End, ChoreographyPhases.EnterReturn.Start);
            Assert.AreEqual(1f, ChoreographyPhases.EnterReturn.End);
            Assert.AreEqual(ChoreographyPhases.MoveRide.End, ChoreographyPhases.MoveHome.Start);
        }

        [Test]
        public void ActiveAtNamesThePhasesRunningAtATime()
        {
            CollectionAssert.AreEqual(new[] { "carry" }, ChoreographyPhases.ActiveAt("enter", 0.1f));
            CollectionAssert.AreEqual(new[] { "place" }, ChoreographyPhases.ActiveAt("enter", 0.5f));
            CollectionAssert.AreEqual(new[] { "return" }, ChoreographyPhases.ActiveAt("enter", 0.7f));
            CollectionAssert.AreEqual(new[] { "home" }, ChoreographyPhases.ActiveAt("move", 0.6f));
            CollectionAssert.AreEqual(new[] { "inspect", "rage", "money" }, ChoreographyPhases.ActiveAt("refuse", 0.4f));
            CollectionAssert.AreEqual(new[] { "handoff", "cheer" }, ChoreographyPhases.ActiveAt("exit", 0.55f));
        }

        [Test]
        public void NothingIsActiveAtTheEndOfTheStepOrForAnUnknownKind()
        {
            Assert.AreEqual(0, ChoreographyPhases.ActiveAt("enter", 1f).Count);
            Assert.AreEqual(0, ChoreographyPhases.ActiveAt("jump", 0.5f).Count);
        }

        [Test]
        public void ARefusalIsOverBeforeTheStepEndsAndTheOwnerMovesInsideIt()
        {
            Assert.Less(ChoreographyPhases.RefuseBack.End, 1f);
            Assert.IsTrue(ChoreographyPhases.For("refuse").All(phase => phase.Window.End <= 0.95f));
            Assert.GreaterOrEqual(ChoreographyPhases.RefuseMoney.Start, ChoreographyPhases.RefuseRage.Start);
            Assert.LessOrEqual(ChoreographyPhases.RefuseMoney.End, ChoreographyPhases.RefuseRage.End);
        }

        [Test]
        public void TheCarNeedsSixTenthsOfAChoreographySecondToRollBack()
        {
            Assert.AreEqual(0.6f, ChoreographyPhases.CarReturnSeconds);
        }
    }
}
