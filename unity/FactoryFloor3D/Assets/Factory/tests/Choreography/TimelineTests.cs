using System.Collections.Generic;
using Factory.Choreography;
using NUnit.Framework;

namespace Factory.Tests.Choreography
{
    public sealed class TimelineTests
    {
        [Test]
        public void ANegativeLengthIsTreatedAsZero()
        {
            var timeline = new Timeline(-3f);

            Assert.AreEqual(0f, timeline.Length);
            Assert.IsTrue(timeline.IsComplete);
        }

        [Test]
        public void ATweenGetsProgressFromItsStartAndDeliversOneExactlyOnce()
        {
            var timeline = new Timeline(1f);
            var progress = new List<float>();
            timeline.Add(0.25f, 0.5f, progress.Add);

            timeline.Tick(0.125f);
            Assert.AreEqual(0, progress.Count, "not started yet");
            timeline.Tick(0.25f);
            timeline.Tick(0.375f);
            timeline.Tick(0.5f);

            Assert.AreEqual(new[] { 0.25f, 1f }, progress.ToArray());
            Assert.AreEqual(0, timeline.PendingCount);
        }

        [Test]
        public void ACallFiresOnceAtItsTime()
        {
            var timeline = new Timeline(1f);
            int calls = 0;
            timeline.Call(0.5f, () => calls++);

            timeline.Tick(0.25f);
            Assert.AreEqual(0, calls);
            timeline.Tick(0.25f);
            timeline.Tick(0.25f);

            Assert.AreEqual(1, calls);
        }

        [Test]
        public void AZeroTickStillRunsWhatIsDueAtTheCurrentTime()
        {
            var timeline = new Timeline(1f);
            int calls = 0;
            timeline.Call(0f, () => calls++);

            timeline.Tick(0f);

            Assert.AreEqual(1, calls);
        }

        [Test]
        public void ANegativeDeltaDoesNotRewindTheClock()
        {
            var timeline = new Timeline(1f);

            timeline.Tick(0.5f);
            timeline.Tick(-9f);

            Assert.AreEqual(0.5f, timeline.Elapsed);
        }

        [Test]
        public void IsCompleteOnceTheLengthIsReached()
        {
            var timeline = new Timeline(0.5f);

            timeline.Tick(0.25f);
            Assert.IsFalse(timeline.IsComplete);
            timeline.Tick(0.25f);

            Assert.IsTrue(timeline.IsComplete);
        }

        [Test]
        public void FinishRunsEveryEntryToTheEndInInsertionOrder()
        {
            var timeline = new Timeline(1f);
            var log = new List<string>();
            timeline.Add(0f, 0.5f, progress => log.Add("tween:" + progress));
            timeline.Call(0.9f, () => log.Add("late call"));
            timeline.Add(0.5f, 2f, progress => log.Add("long:" + progress));

            timeline.Finish();

            Assert.AreEqual(new[] { "tween:1", "late call", "long:1" }, log.ToArray());
            Assert.AreEqual(2.5f, timeline.Elapsed);
            Assert.IsTrue(timeline.IsComplete);
        }

        [Test]
        public void FinishDoesNotRunEntriesTwice()
        {
            var timeline = new Timeline(1f);
            int calls = 0;
            timeline.Call(0.2f, () => calls++);
            timeline.Tick(0.5f);

            timeline.Finish();

            Assert.AreEqual(1, calls);
        }

        [Test]
        public void AddNowStartsAtTheCurrentElapsedTime()
        {
            var timeline = new Timeline(0f);
            var progress = new List<float>();
            timeline.Tick(4f);

            timeline.AddNow(1f, progress.Add);
            timeline.Tick(0.5f);
            timeline.Tick(0.5f);

            Assert.AreEqual(new[] { 0.5f, 1f }, progress.ToArray());
        }

        [Test]
        public void ATweenOfZeroDurationDeliversOneAtOnce()
        {
            var timeline = new Timeline(1f);
            float seen = -1f;
            timeline.Add(0.1f, -5f, progress => seen = progress);

            timeline.Tick(0.2f);

            Assert.AreEqual(1f, seen);
        }
    }
}
