using System;
using System.Collections.Generic;
using Factory.Floor;
using NUnit.Framework;

namespace Factory.Tests.Floor
{
    public sealed class FloorLayoutTests
    {
        [TestCase("dark", FloorTheme.Dark)]
        [TestCase("light", FloorTheme.Light)]
        [TestCase("blue", FloorTheme.Light)]
        [TestCase(null, FloorTheme.Light)]
        public void OnlyDarkSelectsTheDarkTheme(string value, FloorTheme expected)
        {
            Assert.AreEqual(expected, FloorLayout.ParseTheme(value));
        }

        [Test]
        public void LayoutKeepsItsLanesAndTheme()
        {
            var lanes = new List<LaneSpec> { new LaneSpec("a", "A") };

            var layout = new FloorLayout(lanes, FloorTheme.Dark);

            Assert.AreSame(lanes, layout.Lanes);
            Assert.AreEqual(FloorTheme.Dark, layout.Theme);
        }

        [Test]
        public void LayoutWithoutALaneListIsRejected()
        {
            Assert.Throws<ArgumentNullException>(() => new FloorLayout(null, FloorTheme.Light));
        }

        [Test]
        public void LaneSpecTurnsNullTextIntoEmptyText()
        {
            var spec = new LaneSpec(null, null);

            Assert.AreEqual(string.Empty, spec.Id);
            Assert.AreEqual(string.Empty, spec.Label);
        }
    }
}
