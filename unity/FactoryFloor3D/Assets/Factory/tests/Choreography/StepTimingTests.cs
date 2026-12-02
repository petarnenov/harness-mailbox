using Factory.Choreography;
using Factory.Robots;
using NUnit.Framework;
using UnityEngine;

namespace Factory.Tests.Choreography
{
    public sealed class StepTimingTests
    {
        [TestCase(0.5f, 2f)]
        [TestCase(1f, 1f)]
        [TestCase(2f, 0.5f)]
        [TestCase(4f, 0.25f)]
        public void RealSecondsOfAStepFollowThePlaybackSpeed(float speed, float expected)
        {
            Assert.AreEqual(expected, StepTiming.RealSeconds(speed), 1e-6f);
        }

        [Test]
        public void ChoreoDeltaScalesRealTimeBySpeedWhileRunning()
        {
            Assert.AreEqual(0.2f, StepTiming.ChoreoDelta(0.1f, 2f, true), 1e-6f);
        }

        [TestCase(0.1f, 2f, false)]
        [TestCase(0f, 2f, true)]
        [TestCase(-0.1f, 2f, true)]
        [TestCase(0.1f, 0f, true)]
        [TestCase(0.1f, -1f, true)]
        public void ChoreoDeltaIsZeroWhenPausedOrWithoutTimeOrSpeed(float realDelta, float speed, bool running)
        {
            Assert.AreEqual(0f, StepTiming.ChoreoDelta(realDelta, speed, running));
        }

        [TestCase(2.4f, 1f, 2f)]
        [TestCase(1.2f, 2f, 0.5f)]
        [TestCase(1.2f, 1f, 1f)]
        public void WalkScaleMakesTheWalkEndWhenItsWindowEnds(float distance, float window, float expected)
        {
            Assert.AreEqual(expected, StepTiming.WalkScale(distance, window), 1e-5f);
            Assert.AreEqual(window, distance / (RobotMotor.WalkSpeed * StepTiming.WalkScale(distance, window)), 1e-4f);
        }

        [TestCase(0.01f, 1f)]
        [TestCase(5f, 0f)]
        [TestCase(5f, -1f)]
        public void WalkScaleOfATinyWalkOrNoWindowIsNeutral(float distance, float window)
        {
            Assert.AreEqual(1f, StepTiming.WalkScale(distance, window));
        }

        [Test]
        public void MotorScaleCombinesLegScaleAndSpeedAndIsZeroWhenNotRunning()
        {
            Assert.AreEqual(1f, StepTiming.MotorScale(2f, 0.5f, true), 1e-6f);
            Assert.AreEqual(0f, StepTiming.MotorScale(2f, 0.5f, false));
            Assert.AreEqual(0f, StepTiming.MotorScale(-1f, 2f, true));
            Assert.AreEqual(0f, StepTiming.MotorScale(1f, -2f, true));
        }

        [Test]
        public void PathLengthAddsTheSegmentsFromTheStart()
        {
            var route = new[] { new Vector3(0f, 0f, 3f), new Vector3(4f, 0f, 3f) };

            Assert.AreEqual(7f, StepTiming.PathLength(Vector3.zero, route), 1e-5f);
            Assert.AreEqual(0f, StepTiming.PathLength(Vector3.zero, new Vector3[0]));
        }

        [Test]
        public void EaseIsSmoothAndClamped()
        {
            Assert.AreEqual(0f, StepTiming.Ease(-1f));
            Assert.AreEqual(0f, StepTiming.Ease(0f));
            Assert.AreEqual(0.5f, StepTiming.Ease(0.5f), 1e-6f);
            Assert.AreEqual(1f, StepTiming.Ease(2f));
            Assert.Less(StepTiming.Ease(0.1f), 0.1f, "slow start");
        }

        [Test]
        public void TimeWindowIsHalfOpenAndReportsProgress()
        {
            var window = new TimeWindow(0.25f, 0.75f);

            Assert.AreEqual(0.5f, window.Duration);
            Assert.IsFalse(window.Contains(0.24f));
            Assert.IsTrue(window.Contains(0.25f));
            Assert.IsFalse(window.Contains(0.75f));
            Assert.AreEqual(0f, window.Progress(0f));
            Assert.AreEqual(0.5f, window.Progress(0.5f), 1e-6f);
            Assert.AreEqual(1f, window.Progress(5f));
        }

        [Test]
        public void ProgressOfAnEmptyWindowJumpsFromZeroToOne()
        {
            var window = new TimeWindow(0.5f, 0.5f);

            Assert.AreEqual(0f, window.Progress(0.4f));
            Assert.AreEqual(1f, window.Progress(0.5f));
        }

        [Test]
        public void AStepIsOneChoreographySecond()
        {
            Assert.AreEqual(1f, StepTiming.StepLength);
        }
    }
}
