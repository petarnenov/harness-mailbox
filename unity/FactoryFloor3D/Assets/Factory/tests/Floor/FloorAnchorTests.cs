using Factory.Floor;
using NUnit.Framework;
using UnityEngine;

namespace Factory.Tests.Floor
{
    public sealed class FloorAnchorTests
    {
        [Test]
        public void ZeroYawFacesPlusZ()
        {
            var anchor = new FloorAnchor(new Vector3(1f, 0f, 2f), 0f);

            Assert.AreEqual(0f, Vector3.Distance(Vector3.forward, anchor.Rotation * Vector3.forward), 1e-5f);
        }

        [Test]
        public void ANinetyDegreeYawTurnsTheFacingFromPlusZToPlusX()
        {
            var anchor = new FloorAnchor(Vector3.zero, 90f);

            Assert.AreEqual(0f, Vector3.Distance(Vector3.right, anchor.Rotation * Vector3.forward), 1e-5f);
            Assert.AreEqual(0f, Vector3.Distance(Vector3.up, anchor.Rotation * Vector3.up), 1e-5f, "the turn is about +Y only");
        }

        [Test]
        public void TheAnchorKeepsItsPositionAndYaw()
        {
            var anchor = new FloorAnchor(new Vector3(3f, 0.5f, -4f), 45f);

            Assert.AreEqual(new Vector3(3f, 0.5f, -4f), anchor.Position);
            Assert.AreEqual(45f, anchor.YawDegrees);
            Assert.AreEqual(45f, anchor.Rotation.eulerAngles.y, 1e-3f);
        }
    }
}
