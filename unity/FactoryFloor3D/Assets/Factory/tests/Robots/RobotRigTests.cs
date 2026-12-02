using System;
using System.Collections.Generic;
using System.Linq;
using Factory.Choreography;
using Factory.Data;
using Factory.Robots;
using NUnit.Framework;
using UnityEngine;

namespace Factory.Tests.Robots
{
    public sealed class RobotRigTests
    {
        GameObject parent;
        RobotRig rig;

        static readonly RobotRole[] AllRoles = (RobotRole[])Enum.GetValues(typeof(RobotRole));

        [SetUp]
        public void BuildRobot()
        {
            parent = new GameObject("TestRobotParent");
            rig = RobotFactory.Build(RobotRole.Worker, parent.transform);
        }

        [TearDown]
        public void DestroyRobot()
        {
            UnityEngine.Object.DestroyImmediate(parent);
        }

        Quaternion Local(RobotJoint joint)
        {
            return rig.GetJoint(joint).localRotation;
        }

        static float WidestAngle(IList<Quaternion> samples)
        {
            float widest = 0f;
            for (int first = 0; first < samples.Count; first++)
            {
                for (int second = first + 1; second < samples.Count; second++)
                {
                    widest = Mathf.Max(widest, Quaternion.Angle(samples[first], samples[second]));
                }
            }
            return widest;
        }

        [Test]
        public void HasLimbHierarchy()
        {
            var expectedParents = new Dictionary<RobotJoint, RobotJoint>
            {
                { RobotJoint.Pelvis, RobotJoint.Root }, { RobotJoint.Torso, RobotJoint.Pelvis },
                { RobotJoint.Neck, RobotJoint.Torso }, { RobotJoint.Head, RobotJoint.Neck }, { RobotJoint.Antenna, RobotJoint.Head },
                { RobotJoint.ShoulderL, RobotJoint.Torso }, { RobotJoint.UpperArmL, RobotJoint.ShoulderL },
                { RobotJoint.ElbowL, RobotJoint.UpperArmL }, { RobotJoint.ForearmL, RobotJoint.ElbowL },
                { RobotJoint.WristL, RobotJoint.ForearmL }, { RobotJoint.FingerLA, RobotJoint.WristL }, { RobotJoint.FingerLB, RobotJoint.WristL },
                { RobotJoint.ShoulderR, RobotJoint.Torso }, { RobotJoint.UpperArmR, RobotJoint.ShoulderR },
                { RobotJoint.ElbowR, RobotJoint.UpperArmR }, { RobotJoint.ForearmR, RobotJoint.ElbowR },
                { RobotJoint.WristR, RobotJoint.ForearmR }, { RobotJoint.FingerRA, RobotJoint.WristR }, { RobotJoint.FingerRB, RobotJoint.WristR },
                { RobotJoint.HipL, RobotJoint.Pelvis }, { RobotJoint.ThighL, RobotJoint.HipL }, { RobotJoint.KneeL, RobotJoint.ThighL },
                { RobotJoint.ShinL, RobotJoint.KneeL }, { RobotJoint.AnkleL, RobotJoint.ShinL }, { RobotJoint.FootL, RobotJoint.AnkleL },
                { RobotJoint.HipR, RobotJoint.Pelvis }, { RobotJoint.ThighR, RobotJoint.HipR }, { RobotJoint.KneeR, RobotJoint.ThighR },
                { RobotJoint.ShinR, RobotJoint.KneeR }, { RobotJoint.AnkleR, RobotJoint.ShinR }, { RobotJoint.FootR, RobotJoint.AnkleR }
            };

            foreach (RobotJoint joint in Enum.GetValues(typeof(RobotJoint)))
            {
                Assert.IsNotNull(rig.GetJoint(joint), joint + " exists");
            }
            Assert.AreEqual(RobotJoints.Count, expectedParents.Count + 1, "every joint but the root has an expected parent");
            foreach (KeyValuePair<RobotJoint, RobotJoint> pair in expectedParents)
            {
                Assert.AreSame(rig.GetJoint(pair.Value), rig.GetJoint(pair.Key).parent, pair.Key + " hangs under " + pair.Value);
            }
            Assert.AreSame(parent.transform, rig.Root.parent);
            Assert.AreEqual("Robot_Worker", rig.Root.name);
        }

        [Test]
        public void ArmsAndLegsAreMirroredAcrossTheBody()
        {
            Assert.Less(rig.GetJoint(RobotJoint.ShoulderL).localPosition.x, 0f);
            Assert.Greater(rig.GetJoint(RobotJoint.ShoulderR).localPosition.x, 0f);
            Assert.AreEqual(-rig.GetJoint(RobotJoint.HipL).localPosition.x, rig.GetJoint(RobotJoint.HipR).localPosition.x, 1e-5f);
            Assert.Less(rig.GetJoint(RobotJoint.FingerLA).localPosition.z, 0f);
            Assert.Greater(rig.GetJoint(RobotJoint.FingerLB).localPosition.z, 0f);
        }

        [Test]
        public void FeetStandOnTheFloorAndTheHeadIsAboveTheHips()
        {
            float lowest = rig.Root.GetComponentsInChildren<Renderer>().Min(renderer => renderer.bounds.min.y);

            Assert.AreEqual(0f, lowest, 0.03f);
            Assert.Greater(rig.GetJoint(RobotJoint.Head).position.y, rig.GetJoint(RobotJoint.Pelvis).position.y + 0.4f);
        }

        [TestCaseSource(nameof(AllRoles))]
        public void EveryRoleBuildsARigWithCarryAnchorAndRenderers(RobotRole role)
        {
            RobotRig built = RobotFactory.Build(role, parent.transform);

            Assert.AreEqual(role, built.Role);
            Assert.AreEqual((role == RobotRole.Secretary ? "Person_" : "Robot_") + role, built.Root.name);
            Assert.IsNotNull(built.CarryAnchor);
            Assert.Greater(built.Root.GetComponentsInChildren<MeshRenderer>().Length, 20);
            Assert.AreEqual(role == RobotRole.Inspector, built.Clipboard != null, "only the inspector holds a clipboard");
        }

        [Test]
        public void ClipboardOfTheInspectorIsHeldByTheRightWrist()
        {
            RobotRig inspector = RobotFactory.Build(RobotRole.Inspector, parent.transform);

            Assert.AreSame(inspector.GetJoint(RobotJoint.WristR), inspector.Clipboard.parent);
        }

        [Test]
        public void GaitMovesHipKneeShoulderElbowOverPhase()
        {
            float[] phases = { 0f, 0.25f, 0.5f, 0.75f };

            foreach (RobotJoint joint in new[] { RobotJoint.HipL, RobotJoint.KneeL, RobotJoint.ShoulderL, RobotJoint.ElbowL })
            {
                var samples = new List<Quaternion>();
                foreach (float phase in phases)
                {
                    rig.ApplyWalk(phase, RobotPoses.ReferenceWalkSpeed);
                    samples.Add(Local(joint));
                }
                Assert.Greater(WidestAngle(samples), 10f, joint + " must move through the gait cycle");
            }
        }

        [Test]
        public void GaitCycleRepeatsEveryPhaseOfOne()
        {
            rig.ApplyWalk(0.3f, RobotPoses.ReferenceWalkSpeed);
            Quaternion start = Local(RobotJoint.HipL);

            rig.ApplyWalk(1.3f, RobotPoses.ReferenceWalkSpeed);

            Assert.AreEqual(0f, Quaternion.Angle(start, Local(RobotJoint.HipL)), 0.01f);
        }

        [Test]
        public void TheTwoLegsSwingInOppositeDirections()
        {
            rig.ApplyWalk(0.25f, RobotPoses.ReferenceWalkSpeed);

            Quaternion left = Local(RobotJoint.HipL);
            Quaternion right = Local(RobotJoint.HipR);

            Assert.Greater(Quaternion.Angle(left, right), 40f);
            Assert.AreEqual(0f, Quaternion.Angle(left, Quaternion.Inverse(right)), 0.1f);
        }

        [Test]
        public void TheFootSwingsForwardAndBackAlongTheFacingDirection()
        {
            rig.ApplyWalk(0.25f, RobotPoses.ReferenceWalkSpeed);
            float forward = rig.GetJoint(RobotJoint.FootL).position.z;
            rig.ApplyWalk(0.75f, RobotPoses.ReferenceWalkSpeed);
            float back = rig.GetJoint(RobotJoint.FootL).position.z;

            Assert.Greater(forward - back, 0.2f);
        }

        [Test]
        public void WalkingAtZeroSpeedKeepsTheHipsStill()
        {
            rig.ApplyWalk(0.25f, 0f);

            Assert.AreEqual(0f, Quaternion.Angle(Quaternion.identity, Local(RobotJoint.HipL)), 0.01f);
        }

        [Test]
        public void CarryPoseHoldsBoxBetweenGrippers()
        {
            Transform left = rig.GetJoint(RobotJoint.WristL).Find("GripAnchor");
            Transform right = rig.GetJoint(RobotJoint.WristR).Find("GripAnchor");
            var box = BoxActor.Create(new FactoryBox("task-1234567890", "Title", "alpha", "s1", string.Empty, false), "Lane", parent.transform);
            box.Show(true);
            box.AttachTo(rig.CarryAnchor);

            rig.ApplyIdle(0f);
            float idleSeparation = Vector3.Distance(left.position, right.position);

            foreach (float phase in new[] { 0f, 0.2f, 0.4f, 0.6f, 0.8f })
            {
                rig.ApplyCarry(phase);
                Vector3 between = (left.position + right.position) * 0.5f;

                Assert.AreEqual(0f, Vector3.Distance(between, rig.CarryAnchor.position), 1e-4f, "anchor between grippers at phase " + phase);
                Assert.AreEqual(0f, Vector3.Distance(between, box.WorldPosition), 1e-4f, "box between grippers at phase " + phase);
                Assert.Less(Vector3.Distance(left.position, right.position), idleSeparation - 0.1f, "hands are brought together");
                Assert.Greater(left.position.z - rig.GetJoint(RobotJoint.Torso).position.z, 0.3f, "hands are held out in front");
                Assert.Greater(right.position.z - rig.GetJoint(RobotJoint.Torso).position.z, 0.3f);
            }
        }

        [Test]
        public void CarryAnchorFollowsTheTorsoRotation()
        {
            rig.ApplyCarry(0.1f);

            Assert.AreEqual(0f, Quaternion.Angle(rig.GetJoint(RobotJoint.Torso).rotation, rig.CarryAnchor.rotation), 0.01f);
        }

        [Test]
        public void ApplyWritesPelvisAndTorsoOffsetsOnTopOfTheirRestPlaces()
        {
            float pelvisRest = rig.GetJoint(RobotJoint.Pelvis).localPosition.y;
            float torsoRest = rig.GetJoint(RobotJoint.Torso).localPosition.y;

            rig.Apply(new RobotPose { PelvisOffset = new Vector3(0f, 0.1f, 0f), TorsoOffset = new Vector3(0f, -0.05f, 0f) });

            Assert.AreEqual(pelvisRest + 0.1f, rig.GetJoint(RobotJoint.Pelvis).localPosition.y, 1e-5f);
            Assert.AreEqual(torsoRest - 0.05f, rig.GetJoint(RobotJoint.Torso).localPosition.y, 1e-5f);
        }

        [Test]
        public void BlendToMovesTheCurrentPoseTowardTheTargetByWeight()
        {
            RobotPose target = RobotPoses.Cheer(1f);
            rig.Apply(new RobotPose());

            rig.BlendTo(target, 0f);
            Assert.AreEqual(0f, Quaternion.Angle(Quaternion.identity, rig.Current.Get(RobotJoint.ShoulderL)), 0.01f);

            rig.BlendTo(target, 1f);
            Assert.AreEqual(0f, Quaternion.Angle(target.Get(RobotJoint.ShoulderL), rig.Current.Get(RobotJoint.ShoulderL)), 0.01f);
        }

        [Test]
        public void EveryNamedPoseWritesIntoTheJoints()
        {
            rig.ApplyInspect(1f);
            Assert.Greater(Quaternion.Angle(Quaternion.identity, Local(RobotJoint.ShoulderR)), 30f, "inspect raises the right arm");
            rig.ApplyRefuseShake(0.25f);
            Assert.Greater(Quaternion.Angle(Quaternion.identity, Local(RobotJoint.Head)), 20f, "refuse shakes the head");
            rig.ApplyCheer(1f);
            Assert.Greater(Quaternion.Angle(Quaternion.identity, Local(RobotJoint.ShoulderL)), 120f, "cheer raises the arms");
            rig.ApplyRage(1f);
            Assert.Greater(Quaternion.Angle(Quaternion.identity, Local(RobotJoint.ShoulderL)), 80f, "rage swings the arms");
            rig.ApplyWork(1f, RobotStation.Verification);
            Assert.Greater(Quaternion.Angle(Quaternion.identity, Local(RobotJoint.ShoulderR)), 30f, "work moves the arm");
            rig.ApplyIdle(0.8f);
            Assert.Less(Quaternion.Angle(Quaternion.identity, Local(RobotJoint.Head)), 30f, "idle keeps the head near neutral");
        }
    }
}
