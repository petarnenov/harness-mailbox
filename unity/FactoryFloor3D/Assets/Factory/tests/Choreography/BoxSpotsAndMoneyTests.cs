using Factory.Choreography;
using NUnit.Framework;
using UnityEngine;

namespace Factory.Tests.Choreography
{
    public sealed class BoxSpotsAndMoneyTests
    {
        [TestCase(0, 0f)]
        [TestCase(1, 0.55f)]
        [TestCase(2, -0.55f)]
        [TestCase(3, 1.1f)]
        [TestCase(4, -1.1f)]
        [TestCase(5, 0f)]
        [TestCase(-3, 0f)]
        public void BoxesAtOneStationSpreadAlongTheBeltThenWrapToTheNextLayer(int stackIndex, float expected)
        {
            Assert.AreEqual(expected, BoxSpots.AlongOffset(stackIndex), 1e-5f);
        }

        [TestCase(0, 0)]
        [TestCase(4, 0)]
        [TestCase(5, 1)]
        [TestCase(12, 2)]
        [TestCase(-1, 0)]
        public void LayersFillFiveBoxesAtATime(int stackIndex, int layer)
        {
            Assert.AreEqual(layer, BoxSpots.Layer(stackIndex));
        }

        [Test]
        public void ABoxRestsOnTheBeltSurfaceAlongTheBeltAxis()
        {
            Vector3 surface = new Vector3(2f, 0.8f, 1f);

            Vector3 first = BoxSpots.At(surface, new Vector3(3f, 0f, 0f), 0);
            Vector3 second = BoxSpots.At(surface, new Vector3(3f, 0f, 0f), 1);
            Vector3 stacked = BoxSpots.At(surface, Vector3.right, 5);

            Assert.AreEqual(0f, Vector3.Distance(surface + Vector3.up * BoxSpots.BoxSize.y * 0.5f, first), 1e-5f);
            Assert.AreEqual(0.55f, second.x - first.x, 1e-5f, "the axis is normalised");
            Assert.AreEqual(BoxSpots.BoxSize.y, stacked.y - first.y, 1e-5f, "the second layer sits one box higher");
        }

        [Test]
        public void MoneyNotesStartLaterAndAllLandWithTheBurst()
        {
            var burst = new TimeWindow(0.5f, 0.9f);

            TimeWindow first = MoneyFlight.Schedule(burst, 0);
            TimeWindow last = MoneyFlight.Schedule(burst, MoneyFlight.Count - 1);

            Assert.AreEqual(burst.Start, first.Start, 1e-6f);
            Assert.AreEqual(burst.End, last.End, 1e-5f);
            Assert.Greater(last.Start, first.Start);
            Assert.AreEqual(first.Duration, last.Duration, 1e-6f);
        }

        [Test]
        public void MoneyNoteIndexIsClampedIntoTheBurst()
        {
            var burst = new TimeWindow(0f, 1f);

            Assert.AreEqual(MoneyFlight.Schedule(burst, 0).Start, MoneyFlight.Schedule(burst, -4).Start);
            Assert.AreEqual(MoneyFlight.Schedule(burst, MoneyFlight.Count - 1).Start, MoneyFlight.Schedule(burst, 99).Start);
        }

        [Test]
        public void ScatteredNotesRestAroundAndAboveTheMoneyBoxAtDifferentPlaces()
        {
            Vector3 box = new Vector3(1f, 0.9f, 2f);
            var spots = new System.Collections.Generic.HashSet<Vector3>();

            for (int index = 0; index < MoneyFlight.Count; index++)
            {
                Vector3 spot = MoneyFlight.Scatter(box, index);
                spots.Add(spot);
                Assert.Greater(spot.y, box.y + 0.5f);
                Assert.LessOrEqual(Vector2.Distance(new Vector2(spot.x, spot.z), new Vector2(box.x, box.z)), 0.8f + 1e-4f);
            }

            Assert.AreEqual(MoneyFlight.Count, spots.Count);
        }

        [Test]
        public void ANoteFliesInAnArcBetweenItsEnds()
        {
            Vector3 from = Vector3.zero;
            Vector3 to = new Vector3(2f, 0f, 0f);

            Assert.AreEqual(from, MoneyFlight.Position(from, to, 0f));
            Assert.AreEqual(0f, Vector3.Distance(to, MoneyFlight.Position(from, to, 1f)), 1e-5f);
            Vector3 middle = MoneyFlight.Position(from, to, 0.5f);
            Assert.AreEqual(1f, middle.x, 1e-5f);
            Assert.AreEqual(MoneyFlight.ArcHeight, middle.y, 1e-5f);
            Assert.AreEqual(0f, Vector3.Distance(to, MoneyFlight.Position(from, to, 9f)), 1e-5f, "progress is clamped");
        }
    }
}
