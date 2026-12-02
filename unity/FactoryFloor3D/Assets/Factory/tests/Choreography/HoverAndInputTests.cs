using Factory.Choreography;
using NUnit.Framework;
using UnityEngine;

namespace Factory.Tests.Choreography
{
    public sealed class HoverAndInputTests
    {
        GameObject holder;

        [SetUp]
        public void Create()
        {
            holder = new GameObject("TestHover");
        }

        [TearDown]
        public void Destroy()
        {
            Object.DestroyImmediate(holder);
        }

        [Test]
        public void HoverInfoKeepsItsHeadingAndDetail()
        {
            HoverInfo info = HoverInfo.Attach(holder, "Worker", "Lane A");

            Assert.AreSame(info, holder.GetComponent<HoverInfo>());
            Assert.AreEqual("Worker", info.Heading);
            Assert.AreEqual("Lane A", info.Detail);
        }

        [Test]
        public void HoverInfoTurnsMissingTextIntoEmptyText()
        {
            HoverInfo info = HoverInfo.Attach(holder, null, null);

            Assert.AreEqual(string.Empty, info.Heading);
            Assert.AreEqual(string.Empty, info.Detail);
        }

        [Test]
        public void TheTooltipCanBeBoundToACameraAndSwitchedOnAndOff()
        {
            var tooltip = holder.AddComponent<HoverTooltip>();
            var camera = holder.AddComponent<Camera>();

            Assert.DoesNotThrow(() =>
            {
                tooltip.Bind(camera);
                tooltip.SetActive(true);
                tooltip.SetActive(false);
            });
        }

        [Test]
        public void WithoutAMouseButtonOrWheelTheInputReadsAsIdle()
        {
            Assert.IsFalse(FactoryInput.RightButtonHeld());
            Assert.IsFalse(FactoryInput.LeftButtonHeld());
            Assert.AreEqual(0f, FactoryInput.ScrollY());
        }
    }
}
