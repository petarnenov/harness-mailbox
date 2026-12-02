using Factory.Choreography;
using NUnit.Framework;
using UnityEngine;

namespace Factory.Tests.Choreography
{
    public sealed class FactoryInputTests
    {
        [TearDown]
        public void RestoreUnityInput()
        {
            FactoryInput.UseUnityInput();
        }

        [Test]
        public void TheFacadeReadsEveryValueFromTheInstalledSource()
        {
            FactoryInput.Source = new FakeFactoryInput { Mouse = new Vector2(12f, 34f), RightHeld = true, LeftHeld = true, Scroll = -2f };

            bool hasMouse = FactoryInput.TryGetMouse(out Vector2 position);

            Assert.IsTrue(hasMouse);
            Assert.AreEqual(new Vector2(12f, 34f), position);
            Assert.IsTrue(FactoryInput.RightButtonHeld());
            Assert.IsTrue(FactoryInput.LeftButtonHeld());
            Assert.AreEqual(-2f, FactoryInput.ScrollY());
        }

        [Test]
        public void ASourceWithoutAMouseReportsNoPointer()
        {
            FactoryInput.Source = new FakeFactoryInput { HasMouse = false };

            Assert.IsFalse(FactoryInput.TryGetMouse(out Vector2 position));
            Assert.AreEqual(Vector2.zero, position);
        }

        [Test]
        public void UseUnityInputReplacesAnInstalledSource()
        {
            var fake = new FakeFactoryInput { RightHeld = true, Scroll = 5f };
            FactoryInput.Source = fake;

            FactoryInput.UseUnityInput();

            Assert.AreNotSame(fake, FactoryInput.Source);
            Assert.IsFalse(FactoryInput.RightButtonHeld(), "no real button is pressed in a test run");
            Assert.IsFalse(FactoryInput.LeftButtonHeld(), "no real button is pressed in a test run");
            Assert.AreEqual(0f, FactoryInput.ScrollY());
        }

        [Test]
        public void TheUnitySourceAnswersWithoutThrowingAndKeepsTheOriginOnNoMouse()
        {
            FactoryInput.UseUnityInput();

            bool hasMouse = false;
            Vector2 position = Vector2.one;

            Assert.DoesNotThrow(() => hasMouse = FactoryInput.TryGetMouse(out position));
            if (!hasMouse)
            {
                Assert.AreEqual(Vector2.zero, position);
            }
        }
    }
}
