using System;
using Factory.Floor;
using NUnit.Framework;
using UnityEngine;

namespace Factory.Tests.Floor
{
    public sealed class FloorMetricsTests
    {
        [TestCase(0, 0)]
        [TestCase(1, 2)]
        [TestCase(2, 3)]
        [TestCase(3, 5)]
        public void StationsStandAtSlotsZeroTwoThreeFive(int station, int slot)
        {
            Assert.AreEqual(slot, FloorMetrics.StationSlot(station));
        }

        [TestCase(-1)]
        [TestCase(4)]
        public void UnknownStationIsRejected(int station)
        {
            Assert.Throws<ArgumentOutOfRangeException>(() => FloorMetrics.StationSlot(station));
        }

        [TestCase(-3, 0)]
        [TestCase(0, 0)]
        [TestCase(5, 5)]
        [TestCase(9, 5)]
        public void ClampSlotStaysOnTheBelt(int slot, int expected)
        {
            Assert.AreEqual(expected, FloorMetrics.ClampSlot(slot));
        }

        [Test]
        public void SlotsAreEvenlySpacedAlongTheBelt()
        {
            Assert.AreEqual(1.25f, FloorMetrics.SlotX(0), 1e-5f);
            Assert.AreEqual(FloorMetrics.SlotSpacing, FloorMetrics.SlotX(1) - FloorMetrics.SlotX(0), 1e-5f);
            Assert.AreEqual(15f, FloorMetrics.BeltLength, 1e-5f);
            Assert.Less(FloorMetrics.SlotX(FloorMetrics.SlotCount - 1), FloorMetrics.BeltLength);
        }

        [Test]
        public void LanesAreOneLanePitchApart()
        {
            Assert.AreEqual(0f, FloorMetrics.LaneZ(0));
            Assert.AreEqual(FloorMetrics.LanePitch, FloorMetrics.LaneZ(1), 1e-5f);
            Assert.AreEqual(2f * FloorMetrics.LanePitch, FloorMetrics.LaneZ(2), 1e-5f);
        }

        [Test]
        public void AislesSitOnEitherSideOfTheBeltClearOfItsEdge()
        {
            float edge = FloorMetrics.BeltWidth * 0.5f;

            Assert.AreEqual(1.35f, FloorMetrics.AisleOffset(AisleSide.North), 1e-5f);
            Assert.AreEqual(-1.35f, FloorMetrics.AisleOffset(AisleSide.South), 1e-5f);
            Assert.Greater(FloorMetrics.AisleOffset(AisleSide.North) - FloorMetrics.AisleWidth * 0.5f, edge - 1e-5f);
            Assert.AreEqual(FloorMetrics.LaneZ(2) + 1.35f, FloorMetrics.AisleZ(2, AisleSide.North), 1e-5f);
        }

        [Test]
        public void SlotPositionIsOnTheBeltSurfaceAndStationPositionOnTheNorthAisleFloor()
        {
            Vector3 slot = FloorMetrics.SlotPosition(1, 3);
            Vector3 station = FloorMetrics.StationPosition(1, 1);

            Assert.AreEqual(new Vector3(FloorMetrics.SlotX(3), FloorMetrics.BeltTopHeight, FloorMetrics.LaneZ(1)), slot);
            Assert.AreEqual(new Vector3(FloorMetrics.SlotX(2), 0f, FloorMetrics.AisleZ(1, AisleSide.North)), station);
        }

        [Test]
        public void BeltEndsAreCrossedOutsideTheBelt()
        {
            Assert.Less(FloorMetrics.CrossingX(BeltEnd.Start), 0f);
            Assert.Greater(FloorMetrics.CrossingX(BeltEnd.End), FloorMetrics.BeltLength);
            Assert.Less(FloorMetrics.InGateX, 0f);
            Assert.Greater(FloorMetrics.OutDoorX, FloorMetrics.BeltLength);
        }
    }
}
