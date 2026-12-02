using System.Collections.Generic;
using Factory.Choreography;
using NUnit.Framework;

namespace Factory.Tests.Choreography
{
    public sealed class SecretaryScheduleTests
    {
        static SecretarySchedule With(params float[] draws)
        {
            var queue = new Queue<float>(draws);
            return new SecretarySchedule(() => queue.Dequeue());
        }

        [TestCase(0f, 180f)]
        [TestCase(1f, 480f)]
        [TestCase(0.5f, 330f)]
        [TestCase(-3f, 180f)]
        [TestCase(7f, 480f)]
        public void TheWaitIsBetweenThreeAndEightMinutes(float draw, float seconds)
        {
            Assert.AreEqual(seconds, With(draw).SecondsLeft, 1e-3f);
        }

        [Test]
        public void AVisitIsDueOnlyOnceTheWaitIsOverAndTheNextWaitIsDrawnThen()
        {
            SecretarySchedule schedule = With(0f, 1f);

            schedule.Advance(179f);
            Assert.IsFalse(schedule.TakeDue());
            schedule.Advance(-50f);
            schedule.Advance(1f);
            Assert.IsTrue(schedule.TakeDue());
            Assert.AreEqual(480f, schedule.SecondsLeft, 1e-3f);
            Assert.IsFalse(schedule.TakeDue());
        }
    }
}
