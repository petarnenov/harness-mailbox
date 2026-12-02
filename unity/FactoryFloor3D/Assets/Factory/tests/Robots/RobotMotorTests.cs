using System.Collections.Generic;
using Factory.Robots;
using NUnit.Framework;
using UnityEngine;

namespace Factory.Tests.Robots
{
    public sealed class RobotMotorTests
    {
        GameObject parent;
        RobotRig rig;
        RobotMotor motor;
        int arrivals;

        [SetUp]
        public void BuildRobotWithMotor()
        {
            parent = new GameObject("TestMotorParent");
            rig = RobotFactory.Build(RobotRole.Worker, parent.transform);
            motor = RobotMotor.Attach(rig);
            arrivals = 0;
            motor.OnArrived += () => arrivals++;
        }

        [TearDown]
        public void Destroy()
        {
            Object.DestroyImmediate(parent);
        }

        [TestCase(0f, 0.45f, 0.5f)]
        [TestCase(0.9f, 0.9f, 0.9f)]
        [TestCase(0.25f, 0f, 0.25f)]
        [TestCase(0f, -0.45f, 0.5f)]
        [TestCase(0.5f, 9f, 0.5f)]
        public void GaitPhaseAdvancesByDistanceOverTheStrideAndWrapsIntoZeroToOne(float phase, float distance, float expected)
        {
            float next = RobotMotor.AdvanceGaitPhase(phase, distance);

            Assert.AreEqual(expected, next, 1e-4f);
            Assert.GreaterOrEqual(next, 0f);
            Assert.Less(next, 1f);
        }

        [Test]
        public void TickWalksAtWalkSpeedAndRaisesArrivalOnceAtTheEnd()
        {
            motor.MoveAlong(new List<Vector3> { new Vector3(0f, 0f, 3f) });

            motor.Tick(1f);
            Assert.AreEqual(1.2f, rig.Root.position.z, 1e-3f);
            Assert.IsTrue(motor.IsMoving);

            motor.Tick(1f);
            Assert.AreEqual(2.4f, rig.Root.position.z, 1e-3f);
            Assert.AreEqual(0, arrivals);

            motor.Tick(1f);
            Assert.AreEqual(3f, rig.Root.position.z, 1e-4f);
            Assert.IsFalse(motor.IsMoving);
            Assert.AreEqual(1, arrivals);

            motor.Tick(1f);
            Assert.AreEqual(1, arrivals, "arrival is raised once per walk");
        }

        [Test]
        public void ALongTickCarriesTheRobotThroughSeveralWaypoints()
        {
            motor.MoveAlong(new List<Vector3> { new Vector3(0f, 0f, 0.6f), new Vector3(0.6f, 0f, 0.6f) });

            motor.Tick(2f);

            Assert.AreEqual(0f, Vector3.Distance(new Vector3(0.6f, 0f, 0.6f), rig.Root.position), 1e-4f);
            Assert.AreEqual(1, arrivals);
        }

        [Test]
        public void TheGaitAdvancesWithTheDistanceWalked()
        {
            motor.MoveAlong(new List<Vector3> { new Vector3(0f, 0f, 9f) });

            motor.Tick(0.5f);

            Assert.AreEqual(0.6f / RobotMotor.StrideLength, motor.GaitPhase, 1e-3f);
        }

        [Test]
        public void TheRobotTurnsToFaceItsHeading()
        {
            motor.MoveAlong(new List<Vector3> { new Vector3(20f, 0f, 0f) });

            for (int step = 0; step < 5; step++)
            {
                motor.Tick(0.1f);
            }

            Assert.Greater(Vector3.Dot(rig.Root.forward, Vector3.right), 0.95f);
        }

        [Test]
        public void WalkingUsesTheWalkPose()
        {
            motor.MoveAlong(new List<Vector3> { new Vector3(0f, 0f, 9f) });

            motor.Tick(0.5f);

            Assert.Greater(Quaternion.Angle(Quaternion.identity, rig.Current.Get(RobotJoint.HipL)), 10f);
        }

        [Test]
        public void CarryingWalkHoldsTheArmsForward()
        {
            motor.IsCarrying = true;
            motor.MoveAlong(new List<Vector3> { new Vector3(0f, 0f, 9f) });

            motor.Tick(0.5f);

            Assert.Greater(Quaternion.Angle(Quaternion.identity, rig.Current.Get(RobotJoint.ShoulderL)), 50f);
        }

        [Test]
        public void CarryingWhileStandingKeepsTheArmsForwardWithoutWalking()
        {
            motor.IsCarrying = true;

            motor.Tick(1f);

            Assert.Greater(Quaternion.Angle(Quaternion.identity, rig.Current.Get(RobotJoint.ShoulderR)), 50f);
            Assert.AreEqual(0f, Quaternion.Angle(Quaternion.identity, rig.Current.Get(RobotJoint.HipL)), 0.5f);
        }

        [Test]
        public void ATimeScaleOfZeroOrLessFreezesTheRobot()
        {
            motor.MoveAlong(new List<Vector3> { new Vector3(0f, 0f, 3f) });

            motor.TimeScale = 0f;
            motor.Tick(1f);
            motor.TimeScale = -2f;
            motor.Tick(1f);

            Assert.AreEqual(0f, motor.TimeScale);
            Assert.AreEqual(0f, rig.Root.position.z, 1e-5f);
            Assert.AreEqual(0, arrivals);
        }

        [Test]
        public void ATimeScaleOfTwoDoublesTheWalkSpeed()
        {
            motor.MoveAlong(new List<Vector3> { new Vector3(0f, 0f, 9f) });
            motor.TimeScale = 2f;

            motor.Tick(1f);

            Assert.AreEqual(2.4f, rig.Root.position.z, 1e-3f);
        }

        [TestCase(0f)]
        [TestCase(-1f)]
        public void ATickWithoutTimeChangesNothing(float delta)
        {
            motor.MoveAlong(new List<Vector3> { new Vector3(0f, 0f, 3f) });
            RobotPose before = rig.Current;

            motor.Tick(delta);

            Assert.AreSame(before, rig.Current);
            Assert.AreEqual(0f, rig.Root.position.z, 1e-6f);
        }

        [Test]
        public void AnEmptyRouteIsNotAWalk()
        {
            motor.MoveAlong(new List<Vector3>());

            Assert.IsFalse(motor.IsMoving);
        }

        [Test]
        public void AStationaryPoseIsPlayedAsAFunctionOfTheTimeSpentStanding()
        {
            var times = new List<float>();
            motor.SetStationaryPose(time =>
            {
                times.Add(time);
                return new RobotPose { TorsoOffset = new Vector3(0f, 0.2f, 0f) };
            });

            motor.Tick(0.5f);
            motor.Tick(0.25f);

            Assert.AreEqual(new[] { 0.5f, 0.75f }, times.ToArray());
            Assert.AreEqual(0.2f, rig.Current.TorsoOffset.y, 1e-2f);
        }

        [Test]
        public void StandingWithoutAPoseFunctionIdles()
        {
            motor.Tick(1f);

            Assert.AreEqual(RobotPoses.Idle(1f).TorsoOffset.y, rig.Current.TorsoOffset.y, 1e-3f);
        }

        [Test]
        public void StartingAWalkRestartsTheStandingClock()
        {
            var times = new List<float>();
            motor.SetStationaryPose(time =>
            {
                times.Add(time);
                return new RobotPose();
            });
            motor.Tick(1f);

            motor.MoveAlong(new List<Vector3>());
            motor.Tick(0.5f);

            Assert.AreEqual(0.5f, times[times.Count - 1], 1e-5f);
        }
    }
}
