using System.Collections.Generic;
using Factory.Choreography;
using NUnit.Framework;

namespace Factory.Tests.Choreography
{
    public sealed class BossKickScheduleTests
    {
        static readonly string[] AdaAndBob = { "ada", "bob" };

        [Test]
        public void AnUnresponsiveLaneIsDueAtOnceTheFirstTimeItIsSeen()
        {
            var schedule = new BossKickSchedule();

            CollectionAssert.AreEqual(AdaAndBob, schedule.TakeDue(AdaAndBob));
        }

        [Test]
        public void AKickedLaneIsNotDueAgainBeforeTheIntervalAndIsDueWhenItEnds()
        {
            var schedule = new BossKickSchedule();
            schedule.TakeDue(new[] { "ada" });

            schedule.Advance(BossKickSchedule.IntervalSeconds - 0.5f);
            CollectionAssert.IsEmpty(schedule.TakeDue(new[] { "ada" }));

            schedule.Advance(0.5f);
            CollectionAssert.AreEqual(new[] { "ada" }, schedule.TakeDue(new[] { "ada" }));
        }

        [Test]
        public void ALaneThatRecoversIsForgottenAndKickedAtOnceWhenItStallsAgain()
        {
            var schedule = new BossKickSchedule();
            schedule.TakeDue(new[] { "ada" });
            schedule.Advance(5f);

            CollectionAssert.IsEmpty(schedule.TakeDue(new List<string>()));

            CollectionAssert.AreEqual(new[] { "ada" }, schedule.TakeDue(new[] { "ada" }));
        }

        [Test]
        public void ANewLaneIsDueWhileAnotherStillWaitsForItsMinute()
        {
            var schedule = new BossKickSchedule();
            schedule.TakeDue(new[] { "ada" });
            schedule.Advance(10f);

            CollectionAssert.AreEqual(new[] { "bob" }, schedule.TakeDue(AdaAndBob));
        }

        [Test]
        public void ARepeatedLaneIsListedOnceAndNonPositiveTimeDoesNotCount()
        {
            var schedule = new BossKickSchedule();

            CollectionAssert.AreEqual(new[] { "ada" }, schedule.TakeDue(new[] { "ada", "ada" }));

            schedule.Advance(-100f);
            schedule.Advance(BossKickSchedule.IntervalSeconds - 1f);
            CollectionAssert.IsEmpty(schedule.TakeDue(new[] { "ada" }));
        }
    }
}
