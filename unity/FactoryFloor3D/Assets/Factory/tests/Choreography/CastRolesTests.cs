using System;
using System.Linq;
using Factory.Choreography;
using Factory.Data;
using Factory.Robots;
using NUnit.Framework;

namespace Factory.Tests.Choreography
{
    public sealed class CastRolesTests
    {
        [Test]
        public void EachStationHasItsCrew()
        {
            CollectionAssert.AreEqual(new[] { RobotRole.Worker }, CastRoles.StationRoles(0));
            CollectionAssert.AreEqual(new[] { RobotRole.Writer, RobotRole.Tester }, CastRoles.StationRoles(1));
            CollectionAssert.AreEqual(new[] { RobotRole.Reviewer }, CastRoles.StationRoles(2));
            CollectionAssert.AreEqual(new[] { RobotRole.Verifier }, CastRoles.StationRoles(3));
            CollectionAssert.AreEqual(new[] { RobotRole.Verifier }, CastRoles.StationRoles(9));
        }

        [TestCase(0, new[] { 0f })]
        [TestCase(1, new[] { 0f })]
        [TestCase(2, new[] { -0.4f, 0.4f })]
        [TestCase(3, new[] { -0.8f, 0f, 0.8f })]
        public void StationOffsetsKeepACrewApartAroundTheStation(int crewSize, float[] expected)
        {
            float[] offsets = CastRoles.StationOffsets(crewSize);

            Assert.AreEqual(expected.Length, offsets.Length);
            for (int index = 0; index < expected.Length; index++)
            {
                Assert.AreEqual(expected[index], offsets[index], 1e-5f);
            }
        }

        [Test]
        public void EveryRoleHasADistinctFixedLabel()
        {
            string[] labels = ((RobotRole[])Enum.GetValues(typeof(RobotRole))).Select(CastRoles.Label).ToArray();

            Assert.AreEqual(labels.Length, labels.Distinct().Count());
            Assert.AreEqual("Product owner", CastRoles.Label(RobotRole.ProductOwner));
            Assert.AreEqual("Office owner", CastRoles.Label(RobotRole.OfficeOwner));
            Assert.AreEqual("Inspector", CastRoles.Label(RobotRole.Inspector));
            Assert.AreEqual("Driver", CastRoles.Label(RobotRole.Driver));
        }

        [Test]
        public void ALaneIsNamedBySessionNameThenProjectThenSessionId()
        {
            Assert.AreEqual("Ada", CastRoles.LaneLabel(new FactoryLane("s1", "proj", "Ada", null, false)));
            Assert.AreEqual("proj", CastRoles.LaneLabel(new FactoryLane("s1", "proj", string.Empty, null, false)));
            Assert.AreEqual("s1", CastRoles.LaneLabel(new FactoryLane("s1", string.Empty, string.Empty, null, false)));
        }
    }
}
