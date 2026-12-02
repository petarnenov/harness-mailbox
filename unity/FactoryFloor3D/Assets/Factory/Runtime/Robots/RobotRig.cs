using UnityEngine;

namespace Factory.Robots
{
    /// <summary>One built robot: its joint transforms and the pose functions that drive them.</summary>
    public sealed class RobotRig
    {
        public const float StandingHeight = 1.7f;

        readonly Transform[] joints;
        readonly Transform leftGrip;
        readonly Transform rightGrip;
        readonly Vector3 pelvisRest;
        readonly Vector3 torsoRest;
        RobotPose current = new RobotPose();

        internal RobotRig(RobotRole role, Transform[] joints, Transform carryAnchor, Transform clipboard, Transform leftGrip, Transform rightGrip)
        {
            Role = role;
            this.joints = joints;
            CarryAnchor = carryAnchor;
            Clipboard = clipboard;
            this.leftGrip = leftGrip;
            this.rightGrip = rightGrip;
            pelvisRest = joints[(int)RobotJoint.Pelvis].localPosition;
            torsoRest = joints[(int)RobotJoint.Torso].localPosition;
        }

        public RobotRole Role { get; }
        public Transform Root => joints[(int)RobotJoint.Root];

        /// <summary>Between the two grippers; a carried box is parented here.</summary>
        public Transform CarryAnchor { get; }

        /// <summary>Held prop of the Inspector; null for every other role.</summary>
        public Transform Clipboard { get; }

        /// <summary>The pose last written to the joints.</summary>
        public RobotPose Current => current;

        /// <summary>Where the right hand holds a small prop.</summary>
        public Transform RightGrip => rightGrip;

        public Transform GetJoint(RobotJoint joint)
        {
            return joints[(int)joint];
        }

        public void ApplyIdle(float time)
        {
            Apply(RobotPoses.Idle(time));
        }

        public void ApplyWalk(float phase, float speed)
        {
            Apply(RobotPoses.Walk(phase, speed));
        }

        public void ApplyCarry(float phase)
        {
            Apply(RobotPoses.Carry(phase));
        }

        public void ApplyInspect(float time)
        {
            Apply(RobotPoses.Inspect(time));
        }

        public void ApplyRefuseShake(float time)
        {
            Apply(RobotPoses.RefuseShake(time));
        }

        public void ApplyCheer(float time)
        {
            Apply(RobotPoses.Cheer(time));
        }

        public void ApplyRage(float time)
        {
            Apply(RobotPoses.Rage(time));
        }

        public void ApplyWork(float time, RobotStation station)
        {
            Apply(RobotPoses.Work(time, station));
        }

        /// <summary>Moves the current pose toward the target by weight (0 keeps it, 1 reaches the target) and writes it.</summary>
        public void BlendTo(RobotPose target, float weight)
        {
            Apply(RobotPose.Lerp(current, target, weight));
        }

        public void Apply(RobotPose pose)
        {
            current = pose;
            for (int index = 0; index < joints.Length; index++)
            {
                if (index != (int)RobotJoint.Root)
                {
                    joints[index].localRotation = pose.Get((RobotJoint)index);
                }
            }
            joints[(int)RobotJoint.Pelvis].localPosition = pelvisRest + pose.PelvisOffset;
            joints[(int)RobotJoint.Torso].localPosition = torsoRest + pose.TorsoOffset;
            PlaceCarryAnchor();
        }

        void PlaceCarryAnchor()
        {
            CarryAnchor.position = (leftGrip.position + rightGrip.position) * 0.5f;
            CarryAnchor.rotation = joints[(int)RobotJoint.Torso].rotation;
        }
    }
}
