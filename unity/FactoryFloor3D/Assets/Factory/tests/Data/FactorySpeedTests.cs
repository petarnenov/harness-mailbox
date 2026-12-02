using Factory.Core;
using NUnit.Framework;

namespace Factory.Tests.Data
{
    public sealed class FactorySpeedTests
    {
        [TestCase("0.5", 0.5f)]
        [TestCase("0.50", 0.5f)]
        [TestCase("1", 1f)]
        [TestCase("1.0", 1f)]
        [TestCase("2", 2f)]
        [TestCase("4", 4f)]
        public void ParsesTheAllowedSpeeds(string value, float expected)
        {
            Assert.AreEqual(expected, FactorySpeed.Parse(value));
        }

        [TestCase("3")]
        [TestCase("0")]
        [TestCase("-1")]
        [TestCase("8")]
        [TestCase("fast")]
        [TestCase("")]
        [TestCase("NaN")]
        [TestCase("Infinity")]
        [TestCase(null)]
        public void AnythingElseFallsBackToTheDefaultHalfSpeed(string value)
        {
            Assert.AreEqual(0.5f, FactorySpeed.Parse(value));
            Assert.AreEqual(FactorySpeed.Default, FactorySpeed.Parse(value));
        }

        [Test]
        public void TheDefaultIsHalfSpeed()
        {
            Assert.AreEqual(0.5f, FactorySpeed.Default);
        }

        [TestCase(1f, 1f)]
        [TestCase(2f, 0.5f)]
        [TestCase(4f, 0.25f)]
        [TestCase(0.5f, 2f)]
        public void StepDurationIsOneStepDividedByTheSpeed(float speed, float expectedSeconds)
        {
            Assert.AreEqual(expectedSeconds, FactorySpeed.StepDuration(speed), 1e-6f);
        }

        [TestCase(0f)]
        [TestCase(-3f)]
        public void StepDurationOfANonPositiveSpeedUsesTheDefault(float speed)
        {
            Assert.AreEqual(FactoryConstants.StepSeconds / FactorySpeed.Default, FactorySpeed.StepDuration(speed), 1e-6f);
        }
    }
}
