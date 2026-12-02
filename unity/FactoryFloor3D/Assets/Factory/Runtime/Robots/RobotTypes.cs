using System;
using UnityEngine;

namespace Factory.Robots
{
    public enum RobotRole
    {
        Worker,
        Writer,
        Tester,
        Reviewer,
        Verifier,
        Inspector,
        ProductOwner,
        Driver,
        OfficeOwner,
        /// <summary>The office owner's human secretary; built with a person's look, not a robot's.</summary>
        Secretary
    }

    public enum RobotSide
    {
        Left,
        Right
    }

    /// <summary>The four factory stations; selects the working motion of ApplyWork.</summary>
    public enum RobotStation
    {
        Investigating,
        Implementation,
        Review,
        Verification
    }

    public enum RobotJoint
    {
        Root,
        Pelvis,
        Torso,
        Neck,
        Head,
        Antenna,
        ShoulderL, UpperArmL, ElbowL, ForearmL, WristL, FingerLA, FingerLB,
        ShoulderR, UpperArmR, ElbowR, ForearmR, WristR, FingerRA, FingerRB,
        HipL, ThighL, KneeL, ShinL, AnkleL, FootL,
        HipR, ThighR, KneeR, ShinR, AnkleR, FootR
    }

    public readonly struct ArmJoints
    {
        public readonly RobotJoint Shoulder;
        public readonly RobotJoint Elbow;
        public readonly RobotJoint Wrist;
        public readonly RobotJoint FingerA;
        public readonly RobotJoint FingerB;

        public ArmJoints(RobotJoint shoulder, RobotJoint elbow, RobotJoint wrist, RobotJoint fingerA, RobotJoint fingerB)
        {
            Shoulder = shoulder;
            Elbow = elbow;
            Wrist = wrist;
            FingerA = fingerA;
            FingerB = fingerB;
        }
    }

    public readonly struct LegJoints
    {
        public readonly RobotJoint Hip;
        public readonly RobotJoint Knee;
        public readonly RobotJoint Ankle;

        public LegJoints(RobotJoint hip, RobotJoint knee, RobotJoint ankle)
        {
            Hip = hip;
            Knee = knee;
            Ankle = ankle;
        }
    }

    public static class RobotJoints
    {
        public static readonly int Count = Enum.GetValues(typeof(RobotJoint)).Length;

        public static ArmJoints Arm(RobotSide side)
        {
            return side == RobotSide.Left
                ? new ArmJoints(RobotJoint.ShoulderL, RobotJoint.ElbowL, RobotJoint.WristL, RobotJoint.FingerLA, RobotJoint.FingerLB)
                : new ArmJoints(RobotJoint.ShoulderR, RobotJoint.ElbowR, RobotJoint.WristR, RobotJoint.FingerRA, RobotJoint.FingerRB);
        }

        public static LegJoints Leg(RobotSide side)
        {
            return side == RobotSide.Left
                ? new LegJoints(RobotJoint.HipL, RobotJoint.KneeL, RobotJoint.AnkleL)
                : new LegJoints(RobotJoint.HipR, RobotJoint.KneeR, RobotJoint.AnkleR);
        }
    }

    /// <summary>
    /// Local rotations of every joint relative to the rest pose (identity) plus pelvis and torso offsets.
    /// Rig convention: the robot faces +Z, +X is its right side, +Y is up.
    /// </summary>
    public sealed class RobotPose
    {
        readonly Quaternion[] rotations = new Quaternion[RobotJoints.Count];

        public RobotPose()
        {
            for (int index = 0; index < rotations.Length; index++)
            {
                rotations[index] = Quaternion.identity;
            }
        }

        public Vector3 PelvisOffset { get; set; }
        public Vector3 TorsoOffset { get; set; }

        public Quaternion Get(RobotJoint joint)
        {
            return rotations[(int)joint];
        }

        public void Set(RobotJoint joint, Quaternion rotation)
        {
            rotations[(int)joint] = rotation;
        }

        public RobotPose Clone()
        {
            return Lerp(this, this, 0f);
        }

        public static RobotPose Lerp(RobotPose from, RobotPose to, float weight)
        {
            float clamped = Mathf.Clamp01(weight);
            var result = new RobotPose
            {
                PelvisOffset = Vector3.Lerp(from.PelvisOffset, to.PelvisOffset, clamped),
                TorsoOffset = Vector3.Lerp(from.TorsoOffset, to.TorsoOffset, clamped)
            };
            for (int index = 0; index < result.rotations.Length; index++)
            {
                result.rotations[index] = Quaternion.Slerp(from.rotations[index], to.rotations[index], clamped);
            }
            return result;
        }
    }
}
