using Factory.Floor;
using NUnit.Framework;
using UnityEngine;

namespace Factory.Tests.Floor
{
    public sealed class BeltScrollerTests
    {
        GameObject holder;
        Material material;

        [SetUp]
        public void CreateScroller()
        {
            holder = new GameObject("TestBelt");
            material = new Material(Shader.Find("Universal Render Pipeline/Lit"));
        }

        [TearDown]
        public void Destroy()
        {
            Object.DestroyImmediate(holder);
            Object.DestroyImmediate(material);
        }

        [Test]
        public void NextOffsetMovesTheTextureAgainstTheBeltDirectionAndWrapsIntoZeroToOne()
        {
            float next = BeltScroller.NextOffset(0f, 0.35f, 1f, 2f, 1f);

            Assert.AreEqual(0.3f, next, 1e-5f);
            Assert.GreaterOrEqual(BeltScroller.NextOffset(0.1f, 5f, 1f, 2f, 10f), 0f);
            Assert.Less(BeltScroller.NextOffset(0.1f, 5f, 1f, 2f, 10f), 1f);
        }

        [Test]
        public void NextOffsetStandsStillAtPlaybackScaleZeroOrZeroTime()
        {
            Assert.AreEqual(0.25f, BeltScroller.NextOffset(0.25f, 0.35f, 0f, 2f, 1f), 1e-6f);
            Assert.AreEqual(0.25f, BeltScroller.NextOffset(0.25f, 0.35f, 1f, 2f, 0f), 1e-6f);
        }

        [Test]
        public void AdvanceAppliesTheOffsetToTheMaterial()
        {
            var scroller = holder.AddComponent<BeltScroller>();
            scroller.Configure(material, 2f);

            scroller.Advance(1f);

            Assert.AreEqual(0.3f, scroller.OffsetU, 1e-5f);
            Assert.AreEqual(scroller.OffsetU, material.GetTextureOffset("_BaseMap").x, 1e-5f);
        }

        [Test]
        public void ATimeScaleOfZeroStopsTheBeltAndANegativeOneIsTreatedAsZero()
        {
            var scroller = holder.AddComponent<BeltScroller>();
            scroller.Configure(material, 2f);

            scroller.TimeScale = -4f;
            scroller.Advance(1f);

            Assert.AreEqual(0f, scroller.TimeScale);
            Assert.AreEqual(0f, scroller.OffsetU, 1e-6f);
        }

        [Test]
        public void SpeedIsInMetresPerSecondAndScalesTheScroll()
        {
            var scroller = holder.AddComponent<BeltScroller>();
            scroller.Configure(material, 1f);
            scroller.Speed = 0.1f;

            scroller.Advance(2f);

            Assert.AreEqual(0.1f, scroller.Speed);
            Assert.AreEqual(0.8f, scroller.OffsetU, 1e-5f);
        }

        [Test]
        public void AdvanceWithoutAMaterialStillTracksTheOffset()
        {
            var scroller = holder.AddComponent<BeltScroller>();

            Assert.DoesNotThrow(() => scroller.Advance(0.5f));
            Assert.AreNotEqual(0f, scroller.OffsetU);
        }
    }
}
