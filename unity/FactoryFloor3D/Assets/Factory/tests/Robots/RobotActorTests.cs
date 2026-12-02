using System.Collections.Generic;
using Factory.Choreography;
using Factory.Robots;
using NUnit.Framework;
using UnityEngine;

namespace Factory.Tests.Robots
{
    public sealed class RobotActorTests
    {
        GameObject parent;
        RobotActor actor;
        RobotMotor motor;

        [SetUp]
        public void CreateActor()
        {
            parent = new GameObject("TestActorParent");
            actor = RobotActor.Create(RobotRole.Writer, parent.transform, new Vector3(2f, 0f, 3f), 90f, "Lane A");
            motor = actor.Root.GetComponent<RobotMotor>();
        }

        [TearDown]
        public void Destroy()
        {
            Object.DestroyImmediate(parent);
        }

        [Test]
        public void PlaceAtStopsTheWalkKeepsTheFacingAndAppliesThePoseAtOnce()
        {
            actor.WalkRoute(new[] { new Vector3(2f, 0f, 9f) }, 3f, false);
            motor.Tick(0.2f);
            Quaternion rotation = actor.Root.rotation;

            actor.PlaceAt(new Vector3(5f, 0f, 3f), "lying", RobotPoses.Lying);

            Assert.IsFalse(actor.IsMoving);
            Assert.AreEqual(0f, Vector3.Distance(new Vector3(5f, 0f, 3f), actor.Root.position), 1e-5f);
            Assert.AreEqual(0f, Quaternion.Angle(rotation, actor.Root.rotation), 1e-3f);
            Assert.AreEqual("lying", actor.PoseKey);
            Assert.AreEqual(0f, Quaternion.Angle(RobotPoses.Lying(0f).Get(RobotJoint.Pelvis), motor.Rig.Current.Get(RobotJoint.Pelvis)), 1e-3f, "no blend");
            Assert.AreEqual(RobotPoses.Lying(0f).PelvisOffset, motor.Rig.Current.PelvisOffset);
        }

        [Test]
        public void WatchTurnsTowardThePointAndStopWatchingTurnsBack()
        {
            Quaternion before = actor.Root.rotation;
            actor.Watch(new Vector3(2f, 0f, 10f));
            TickTurns(actor, 2f);
            Assert.AreEqual(0f, Quaternion.Angle(Quaternion.Euler(0f, 0f, 0f), actor.Root.rotation), 1f, "faces the point");

            actor.StopWatching();
            TickTurns(actor, 2f);
            Assert.AreEqual(0f, Quaternion.Angle(before, actor.Root.rotation), 1f, "faces its old way again, even with no facing set before");
        }

        [Test]
        public void StopWatchingRestoresOnlyAnUntouchedFacing()
        {
            actor.Watch(new Vector3(2f, 0f, 10f));
            actor.FaceToward(new Vector3(-5f, 0f, 3f));
            actor.StopWatching();
            TickTurns(actor, 2f);

            Assert.AreEqual(0f, Quaternion.Angle(Quaternion.Euler(0f, -90f, 0f), actor.Root.rotation), 1f, "the newer facing wins");
        }

        static void TickTurns(RobotActor robot, float seconds)
        {
            for (float played = 0f; played < seconds; played += 0.05f)
            {
                robot.Tick(0.05f);
            }
        }

        [Test]
        public void CreateStandsTheRobotAtItsPostFacingItsYaw()
        {
            Assert.AreEqual(RobotRole.Writer, actor.Role);
            Assert.AreEqual(0f, Vector3.Distance(new Vector3(2f, 0f, 3f), actor.Root.position), 1e-5f);
            Assert.AreEqual(0f, Quaternion.Angle(Quaternion.Euler(0f, 90f, 0f), actor.Root.rotation), 0.01f);
            Assert.AreEqual(actor.Home, actor.Root.position);
            Assert.IsFalse(actor.IsMoving);
        }

        [Test]
        public void HoverTargetNamesTheRoleAndTheLane()
        {
            var info = actor.Root.GetComponent<HoverInfo>();
            var capsule = actor.Root.GetComponent<CapsuleCollider>();

            Assert.AreEqual("Writer", info.Heading);
            Assert.AreEqual("Lane A", info.Detail);
            Assert.AreEqual(RobotRig.StandingHeight, capsule.height, 1e-5f);
        }

        [Test]
        public void ALongRouteStartsAWalkAndAShortOneIsNotAnimated()
        {
            actor.WalkRoute(new[] { new Vector3(2f, 0f, 6f) }, 1f, false);
            Assert.IsTrue(actor.IsMoving);

            actor.SnapHome();
            actor.WalkRoute(new[] { new Vector3(2.005f, 0f, 3f) }, 1f, false);
            Assert.IsFalse(actor.IsMoving);
        }

        [Test]
        public void TheWalkIsScaledSoItEndsWhenItsWindowEnds()
        {
            actor.SetClock(1f, true);

            actor.WalkRoute(new[] { new Vector3(2f, 0f, 3f + RobotMotor.WalkSpeed) }, 2f, false);

            Assert.AreEqual(0.5f, motor.TimeScale, 1e-4f);
        }

        [Test]
        public void PlaybackSpeedAndTheRunStateDriveTheMotorClock()
        {
            actor.WalkRoute(new[] { new Vector3(2f, 0f, 3f + RobotMotor.WalkSpeed) }, 1f, false);

            actor.SetClock(2f, true);
            Assert.AreEqual(2f, motor.TimeScale, 1e-4f);

            actor.SetClock(2f, false);
            Assert.AreEqual(0f, motor.TimeScale);
        }

        [Test]
        public void ArrivingRestoresTheNormalLegScale()
        {
            actor.SetClock(1f, true);
            actor.WalkRoute(new[] { new Vector3(2f, 0f, 3f + RobotMotor.WalkSpeed) }, 2f, false);

            motor.Tick(10f);

            Assert.IsFalse(actor.IsMoving);
            Assert.AreEqual(1f, motor.TimeScale, 1e-4f);
        }

        [Test]
        public void SnapHomeCancelsTheWalkAndPutsTheRobotBackAtItsPost()
        {
            actor.WalkRoute(new[] { new Vector3(9f, 0f, 9f) }, 1f, true);
            motor.Tick(0.5f);

            actor.SnapHome();

            Assert.IsFalse(actor.IsMoving);
            Assert.IsFalse(motor.IsCarrying);
            Assert.AreEqual(actor.Home, actor.Root.position);
            Assert.AreEqual(0f, Quaternion.Angle(actor.HomeRotation, actor.Root.rotation), 0.01f);
        }

        [Test]
        public void FaceTowardTurnsAStandingRobotOnTick()
        {
            actor.FaceToward(actor.Root.position + Vector3.back * 5f);

            for (int step = 0; step < 5; step++)
            {
                actor.Tick(0.2f);
            }

            Assert.Greater(Vector3.Dot(actor.Root.forward, Vector3.back), 0.95f);
        }

        [Test]
        public void FaceTowardItsOwnPositionIsIgnored()
        {
            Quaternion before = actor.Root.rotation;

            actor.FaceToward(actor.Root.position + Vector3.up * 3f);
            actor.Tick(1f);

            Assert.AreEqual(0f, Quaternion.Angle(before, actor.Root.rotation), 0.01f);
        }

        [Test]
        public void FaceHomeTurnsBackToTheHomeRotation()
        {
            actor.FaceToward(actor.Root.position + Vector3.back * 5f);
            actor.Tick(5f);

            actor.FaceHome();
            actor.Tick(5f);

            Assert.AreEqual(0f, Quaternion.Angle(actor.HomeRotation, actor.Root.rotation), 0.5f);
        }

        [Test]
        public void ATickWithoutTimeOrWhileWalkingDoesNotTurnTheRobot()
        {
            actor.FaceToward(actor.Root.position + Vector3.back * 5f);
            Quaternion before = actor.Root.rotation;

            actor.Tick(0f);
            Assert.AreEqual(0f, Quaternion.Angle(before, actor.Root.rotation), 0.001f);

            actor.WalkRoute(new[] { new Vector3(9f, 0f, 9f) }, 1f, false);
            actor.FaceToward(actor.Root.position + Vector3.back * 5f);
            actor.Tick(0.5f);
            Assert.AreEqual(0f, Quaternion.Angle(before, actor.Root.rotation), 0.001f);
        }

        [Test]
        public void StandKeepsARunningPoseWhenTheKeyRepeats()
        {
            int calls = 0;
            System.Func<float, RobotPose> counting = time => { calls++; return new RobotPose(); };

            actor.Stand("same", counting);
            actor.Stand("same", time => { calls += 100; return new RobotPose(); });
            motor.Tick(0.1f);

            Assert.AreEqual(1, calls, "the second pose with the same key was ignored");
        }

        [Test]
        public void StandIdleAndStandWorkSwitchPoses()
        {
            actor.StandWork(RobotStation.Implementation);
            motor.Tick(1f);
            float working = Quaternion.Angle(Quaternion.identity, actor.Root.GetComponent<RobotMotor>().Rig.Current.Get(RobotJoint.ShoulderR));

            actor.StandIdle();
            motor.Tick(1f);
            float idle = Quaternion.Angle(Quaternion.identity, motor.Rig.Current.Get(RobotJoint.ShoulderR));

            Assert.Greater(working, idle + 15f);
        }

        [Test]
        public void MountOnSeatsTheRobotInAVehicleScaledDown()
        {
            var vehicle = new GameObject("TestVehicle");
            vehicle.transform.SetParent(parent.transform, false);

            actor.MountOn(vehicle.transform, new Vector3(0.1f, 0.4f, 0f), 0.6f);

            Assert.AreSame(vehicle.transform, actor.Root.parent);
            Assert.AreEqual(0.6f, actor.Root.localScale.x, 1e-5f);
            Assert.AreEqual(new Vector3(0.1f, 0.4f, 0f), actor.Root.localPosition);
        }

        [Test]
        public void CarryAnchorAndCarryingAreExposed()
        {
            actor.SetCarrying(true);

            Assert.IsNotNull(actor.CarryAnchor);
            Assert.IsTrue(motor.IsCarrying);
        }

        [Test]
        public void ARestPoseReplacesIdleAndIsTakenAtOnceByARestingRobot()
        {
            actor.SetRestPose("seated", RobotPoses.Sit);
            Assert.AreEqual("seated", actor.PoseKey);

            actor.Stand("rage", RobotPoses.Rage);
            actor.StandIdle();

            Assert.AreEqual("seated", actor.PoseKey);
        }

        [Test]
        public void ANewRestPoseWaitsWhileTheRobotIsBusyWithAnotherPose()
        {
            actor.Stand("rage", RobotPoses.Rage);

            actor.SetRestPose("seated", RobotPoses.Sit);

            Assert.AreEqual("rage", actor.PoseKey);
        }

        [Test]
        public void ABriefPoseEndsAfterItsSecondsAndReturnsToTheEarlierPose()
        {
            actor.StandWork(RobotStation.Implementation);
            string working = actor.PoseKey;

            actor.StandBriefly("kicked", RobotPoses.Kicked, 1f);
            Assert.IsTrue(actor.InBriefPose);
            Assert.AreEqual("kicked", actor.PoseKey);

            actor.Tick(0.6f);
            Assert.AreEqual("kicked", actor.PoseKey);
            actor.Tick(0.5f);

            Assert.IsFalse(actor.InBriefPose);
            Assert.AreEqual(working, actor.PoseKey);
        }

        [Test]
        public void APoseGivenDuringABriefPoseIsTheOneItReturnsTo()
        {
            actor.StandBriefly("kicked", RobotPoses.Kicked, 1f);

            actor.Stand("rage", RobotPoses.Rage);
            Assert.AreEqual("kicked", actor.PoseKey, "the brief pose keeps playing");

            actor.EndBriefPose();
            Assert.AreEqual("rage", actor.PoseKey);
        }

        [Test]
        public void ARepeatedBriefPoseRestartsItsTimeButKeepsTheOriginalReturnPose()
        {
            actor.StandBriefly("kicked", RobotPoses.Kicked, 1f);
            actor.Tick(0.8f);
            actor.StandBriefly("kicked", RobotPoses.Kicked, 1f);
            actor.Tick(0.8f);
            Assert.IsTrue(actor.InBriefPose);

            actor.Tick(0.3f);

            Assert.AreEqual("idle", actor.PoseKey);
        }

        [Test]
        public void EndingWithoutABriefPoseOrTickingNoTimeChangesNothing()
        {
            actor.Stand("rage", RobotPoses.Rage);
            actor.EndBriefPose();
            Assert.AreEqual("rage", actor.PoseKey);

            actor.StandBriefly("kicked", RobotPoses.Kicked, 0.5f);
            actor.Tick(0f);

            Assert.IsTrue(actor.InBriefPose);
        }
    }
}
