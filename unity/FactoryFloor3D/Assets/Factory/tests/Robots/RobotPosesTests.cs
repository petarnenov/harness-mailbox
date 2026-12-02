using System;
using System.Linq;
using Factory.Robots;
using NUnit.Framework;
using UnityEngine;

namespace Factory.Tests.Robots
{
    public sealed class RobotPosesTests
    {
        static float Angle(RobotPose pose, RobotJoint joint)
        {
            return Quaternion.Angle(Quaternion.identity, pose.Get(joint));
        }

        [Test]
        public void TheFlightEndsExactlyInTheLyingPoseFlightMetresAhead()
        {
            RobotPose end = RobotPoses.Flying(RobotPoses.FlightSeconds);
            RobotPose lying = RobotPoses.Lying(0f);

            Assert.AreEqual(lying.PelvisOffset + Vector3.forward * RobotPoses.FlightMetres, end.PelvisOffset);
            foreach (RobotJoint joint in Enum.GetValues(typeof(RobotJoint)))
            {
                Assert.AreEqual(0f, Quaternion.Angle(lying.Get(joint), end.Get(joint)), 1e-3f, joint.ToString());
            }
            Assert.Greater(RobotPoses.Flying(RobotPoses.FlightSeconds * 0.5f).PelvisOffset.y, lying.PelvisOffset.y + 0.3f, "an arc through the air");
        }

        [Test]
        public void LyingPitchesTheBodyFlatAndGettingUpEndsStanding()
        {
            Assert.AreEqual(90f, Angle(RobotPoses.Lying(0f), RobotJoint.Pelvis), 1e-3f);
            Assert.Less(RobotPoses.Lying(0f).PelvisOffset.y, -0.7f, "down on the floor");
            RobotPose up = RobotPoses.GettingUp(RobotPoses.GetUpSeconds);
            Assert.AreEqual(0f, Angle(up, RobotJoint.Pelvis), 1e-3f);
            Assert.AreEqual(RobotPoses.Idle(0f).PelvisOffset, up.PelvisOffset);
        }

        [Test]
        public void SameTimeAlwaysGivesTheSamePose()
        {
            RobotPose first = RobotPoses.Idle(1.7f);
            RobotPose second = RobotPoses.Idle(1.7f);

            foreach (RobotJoint joint in Enum.GetValues(typeof(RobotJoint)))
            {
                Assert.AreEqual(0f, Quaternion.Angle(first.Get(joint), second.Get(joint)), 1e-4f, joint.ToString());
            }
            Assert.AreEqual(first.TorsoOffset, second.TorsoOffset);
        }

        [Test]
        public void IdleBreathesAndLooksAroundOverTime()
        {
            Assert.AreNotEqual(RobotPoses.Idle(0.4f).TorsoOffset.y, RobotPoses.Idle(1.0f).TorsoOffset.y);
            Assert.Greater(Quaternion.Angle(RobotPoses.Idle(0.4f).Get(RobotJoint.Head), RobotPoses.Idle(1.5f).Get(RobotJoint.Head)), 1f);
        }

        [TestCase(-1f, 0f)]
        [TestCase(0f, 0f)]
        [TestCase(0.6f, 0.8f)]
        [TestCase(1.2f, 1f)]
        [TestCase(5f, 1f)]
        public void WalkAmplitudeGrowsWithSpeedAndSaturatesAtTheReferenceSpeed(float speed, float expected)
        {
            Assert.AreEqual(expected, RobotPoses.WalkAmplitude(speed), 1e-5f);
        }

        [Test]
        public void WalkSwingsOppositeArmsAndLegsTogether()
        {
            RobotPose pose = RobotPoses.Walk(0.25f, RobotPoses.ReferenceWalkSpeed);

            Assert.Greater(Quaternion.Angle(pose.Get(RobotJoint.ShoulderL), pose.Get(RobotJoint.ShoulderR)), 30f);
            Assert.Greater(Quaternion.Angle(pose.Get(RobotJoint.HipL), pose.Get(RobotJoint.HipR)), 40f);
        }

        [Test]
        public void CarryDefaultsToTheReferenceWalkSpeed()
        {
            RobotPose defaulted = RobotPoses.Carry(0.3f);
            RobotPose explicitSpeed = RobotPoses.Carry(0.3f, RobotPoses.ReferenceWalkSpeed);

            Assert.AreEqual(0f, Quaternion.Angle(defaulted.Get(RobotJoint.HipL), explicitSpeed.Get(RobotJoint.HipL)), 1e-4f);
        }

        [Test]
        public void CarryHoldsBothArmsForwardAndTheGrippersClosed()
        {
            RobotPose pose = RobotPoses.Carry(0f, 0f);

            Assert.That(Angle(pose, RobotJoint.ShoulderL), Is.InRange(65f, 80f));
            Assert.That(Angle(pose, RobotJoint.ShoulderR), Is.InRange(65f, 80f));
            Assert.AreEqual(0f, Angle(pose, RobotJoint.FingerLA), 1e-3f);
            Assert.AreEqual(0f, Angle(pose, RobotJoint.FingerRB), 1e-3f);
        }

        [Test]
        public void CarryStandingStillKeepsTheLegsStraight()
        {
            RobotPose pose = RobotPoses.Carry(0.25f, 0f);

            Assert.AreEqual(0f, Angle(pose, RobotJoint.HipL), 1e-3f);
            Assert.AreEqual(0f, Angle(pose, RobotJoint.HipR), 1e-3f);
        }

        [Test]
        public void InspectRaisesTheRightArmOnceTheRampIsOver()
        {
            Assert.Less(Angle(RobotPoses.Inspect(0f), RobotJoint.ShoulderR), 10f);
            Assert.Greater(Angle(RobotPoses.Inspect(1f), RobotJoint.ShoulderR), 40f);
        }

        [Test]
        public void RefuseShakeTurnsTheHeadFromSideToSide()
        {
            Assert.AreEqual(0f, Angle(RobotPoses.RefuseShake(0f), RobotJoint.Head), 1e-3f);
            float left = RobotPoses.RefuseShake(0.25f).Get(RobotJoint.Head).eulerAngles.y;
            float right = RobotPoses.RefuseShake(0.4f).Get(RobotJoint.Head).eulerAngles.y;
            Assert.AreNotEqual(Mathf.Round(left), Mathf.Round(right));
        }

        [Test]
        public void CheerRaisesBothArmsAndHopsTheOwner()
        {
            RobotPose pose = RobotPoses.Cheer(0.2f);

            Assert.Greater(Angle(RobotPoses.Cheer(1f), RobotJoint.ShoulderL), 120f);
            Assert.Greater(Angle(RobotPoses.Cheer(1f), RobotJoint.ShoulderR), 120f);
            Assert.GreaterOrEqual(pose.PelvisOffset.y, 0f);
            Assert.Greater(Enumerable.Range(1, 40).Max(step => RobotPoses.Cheer(step * 0.05f).PelvisOffset.y), 0.02f);
        }

        [Test]
        public void RageShakesTheArmsAndTheAntenna()
        {
            Assert.Greater(Angle(RobotPoses.Rage(1f), RobotJoint.ShoulderL), 80f);
            Assert.Greater(Enumerable.Range(1, 40).Max(step => Angle(RobotPoses.Rage(step * 0.03f), RobotJoint.Antenna)), 5f);
        }

        [Test]
        public void EachStationHasItsOwnWorkingMotion()
        {
            RobotStation[] stations = (RobotStation[])Enum.GetValues(typeof(RobotStation));
            float[] times = { 0.3f, 0.7f, 1.1f };

            for (int first = 0; first < stations.Length; first++)
            {
                for (int second = first + 1; second < stations.Length; second++)
                {
                    bool differ = times.Any(time => Quaternion.Angle(
                        RobotPoses.Work(time, stations[first]).Get(RobotJoint.ShoulderR),
                        RobotPoses.Work(time, stations[second]).Get(RobotJoint.ShoulderR)) > 1f);
                    Assert.IsTrue(differ, stations[first] + " and " + stations[second] + " must not move alike");
                }
            }
        }

        [Test]
        public void LerpBlendsRotationsAndOffsetsAndClampsTheWeight()
        {
            var start = new RobotPose { PelvisOffset = Vector3.zero };
            RobotPose target = RobotPoses.Cheer(1f);

            Assert.AreEqual(0f, Quaternion.Angle(RobotPose.Lerp(start, target, -2f).Get(RobotJoint.ShoulderL), Quaternion.identity), 1e-3f);
            Assert.AreEqual(0f, Quaternion.Angle(RobotPose.Lerp(start, target, 7f).Get(RobotJoint.ShoulderL), target.Get(RobotJoint.ShoulderL)), 1e-3f);
            Assert.AreEqual(target.PelvisOffset.y * 0.5f, RobotPose.Lerp(start, target, 0.5f).PelvisOffset.y, 1e-5f);
        }

        [Test]
        public void CloneIsIndependentOfTheOriginal()
        {
            RobotPose original = RobotPoses.Cheer(1f);

            RobotPose copy = original.Clone();
            copy.Set(RobotJoint.Head, Quaternion.Euler(0f, 90f, 0f));

            Assert.AreNotEqual(Angle(original, RobotJoint.Head), Angle(copy, RobotJoint.Head));
            Assert.AreEqual(original.PelvisOffset, original.Clone().PelvisOffset);
        }

        [Test]
        public void JointTablesMapEachSideToItsOwnJoints()
        {
            Assert.AreEqual(RobotJoint.ShoulderL, RobotJoints.Arm(RobotSide.Left).Shoulder);
            Assert.AreEqual(RobotJoint.FingerRB, RobotJoints.Arm(RobotSide.Right).FingerB);
            Assert.AreEqual(RobotJoint.KneeL, RobotJoints.Leg(RobotSide.Left).Knee);
            Assert.AreEqual(RobotJoint.AnkleR, RobotJoints.Leg(RobotSide.Right).Ankle);
            Assert.AreEqual(Enum.GetValues(typeof(RobotJoint)).Length, RobotJoints.Count);
        }

        static float ShinForward(RobotPose pose, RobotJoint hip)
        {
            return (pose.Get(hip) * Vector3.down).z;
        }

        [Test]
        public void SitPutsTheHipsOnTheSeatWithThighsLevelAndShinsDown()
        {
            RobotPose pose = RobotPoses.Sit(1.3f);

            Assert.AreEqual(RobotPoses.SeatedPelvisOffset, pose.PelvisOffset);
            Assert.AreEqual(90f, Angle(pose, RobotJoint.HipL), 0.5f);
            Assert.AreEqual(90f, Angle(pose, RobotJoint.HipR), 0.5f);
            Assert.AreEqual(90f, Angle(pose, RobotJoint.KneeL), 0.5f);
            Assert.AreEqual(90f, Angle(pose, RobotJoint.KneeR), 0.5f);
            Assert.Greater(ShinForward(pose, RobotJoint.HipL), 0.99f, "the thighs point forward");
        }

        [Test]
        public void SitRubHandsStaysSeatedAndRubsTheHandsAgainstEachOther()
        {
            RobotPose still = RobotPoses.SitRubHands(0f);
            RobotPose rubbing = RobotPoses.SitRubHands(1f / 16f);

            Assert.AreEqual(RobotPoses.SeatedPelvisOffset, rubbing.PelvisOffset);
            Assert.Greater(Quaternion.Angle(still.Get(RobotJoint.ShoulderL), rubbing.Get(RobotJoint.ShoulderL)), 4f);
            Assert.Greater(Quaternion.Angle(still.Get(RobotJoint.ShoulderR), rubbing.Get(RobotJoint.ShoulderR)), 4f);
            Assert.Greater(Angle(rubbing, RobotJoint.ElbowL), 95f, "the forearms are raised in front of the chest");
        }

        [Test]
        public void KickWindsTheRightLegBackThenSwingsItThroughAndSettles()
        {
            Assert.Less(ShinForward(RobotPoses.Kick(0.35f), RobotJoint.HipR), -0.4f, "wind-up: the leg is behind");
            Assert.Greater(ShinForward(RobotPoses.Kick(RobotPoses.KickContactSeconds), RobotJoint.HipR), 0.8f, "contact: the leg swings high forward");
            Assert.AreEqual(0f, ShinForward(RobotPoses.Kick(1.2f), RobotJoint.HipR), 0.05f, "settled");
            Assert.AreEqual(0f, ShinForward(RobotPoses.Kick(RobotPoses.KickContactSeconds), RobotJoint.HipL), 0.05f, "the standing leg stays down");
        }

        [Test]
        public void KickedJoltsTheHipsForwardAndSettlesBack()
        {
            Assert.AreEqual(0.15f, RobotPoses.Kicked(0.15f).PelvisOffset.z, 1e-4f);
            Assert.Greater(RobotPoses.Kicked(0.15f).PelvisOffset.y, 0.05f);
            Assert.Greater(Angle(RobotPoses.Kicked(0.15f), RobotJoint.ShoulderL), 90f, "the arms fly up");
            Assert.AreEqual(Vector3.zero, RobotPoses.Kicked(1.5f).PelvisOffset);
        }
    }
}
