using Factory.Robots;
using NUnit.Framework;
using UnityEngine;

namespace Factory.Tests.Robots
{
    public sealed class RobotPosesOilTests
    {
        static float Angle(RobotPose pose, RobotJoint joint)
        {
            return Quaternion.Angle(Quaternion.identity, pose.Get(joint));
        }

        [Test]
        public void OilingDabsTheKneeFirstAndThenTheRaisedLeftElbow()
        {
            RobotPose knee = RobotPoses.OilJoints(0.5f);
            RobotPose elbow = RobotPoses.OilJoints(RobotPoses.OilKneeSeconds + 0.5f);
            RobotPose seated = RobotPoses.Sit(0.5f);

            Assert.Greater(Angle(knee, RobotJoint.Head), 20f, "it looks down at its knee");
            Assert.AreEqual(0f, Quaternion.Angle(seated.Get(RobotJoint.ShoulderL), knee.Get(RobotJoint.ShoulderL)), 1e-3f, "the left arm rests while the knee is oiled");
            Assert.Greater(Quaternion.Angle(seated.Get(RobotJoint.ShoulderL), elbow.Get(RobotJoint.ShoulderL)), 30f, "then the left arm is raised");
            Assert.Greater(Quaternion.Angle(knee.Get(RobotJoint.ShoulderR), elbow.Get(RobotJoint.ShoulderR)), 10f, "and the can moves up to the elbow");
            Assert.AreEqual(0f, Quaternion.Angle(seated.Get(RobotJoint.HipL), knee.Get(RobotJoint.HipL)), 1e-3f, "seated all along");
        }
    }
}
