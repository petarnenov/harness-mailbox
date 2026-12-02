using System;
using System.Collections.Generic;
using Factory.Robots;
using UnityEngine;

namespace Factory.Choreography
{
    /// <summary>One cast robot: its rig and motor plus the walk, stand and facing commands the choreography uses.</summary>
    public sealed class RobotActor
    {
        const string IdleKey = "idle";
        static readonly Vector3[] NoRoute = new Vector3[0];

        readonly RobotRig rig;
        readonly RobotMotor motor;
        readonly float idleOffset;
        Quaternion facing;
        bool hasFacing;
        float legScale = 1f;
        float speed = 1f;
        bool running = true;
        string poseKey = string.Empty;

        RobotActor(RobotRig rig, RobotMotor motor, Vector3 home, Quaternion homeRotation)
        {
            this.rig = rig;
            this.motor = motor;
            Home = home;
            HomeRotation = homeRotation;
            idleOffset = Mathf.Abs(home.x * 0.37f + home.z * 0.73f) % 7f;
        }

        public Vector3 Home { get; }
        public Quaternion HomeRotation { get; }
        public RobotRole Role => rig.Role;
        public Transform Root => rig.Root;
        public Transform CarryAnchor => rig.CarryAnchor;
        public bool IsMoving => motor.IsMoving;

        public static RobotActor Create(RobotRole role, Transform parent, Vector3 position, float yawDegrees, string detail)
        {
            RobotRig rig = RobotFactory.Build(role, parent);
            RobotMotor motor = RobotMotor.Attach(rig);
            Quaternion rotation = Quaternion.Euler(0f, yawDegrees, 0f);
            rig.Root.SetPositionAndRotation(position, rotation);

            var actor = new RobotActor(rig, motor, position, rotation);
            motor.OnArrived += actor.HandleArrived;
            AddHoverTarget(rig.Root.gameObject, role, detail);
            actor.StandIdle();
            return actor;
        }

        static void AddHoverTarget(GameObject root, RobotRole role, string detail)
        {
            var capsule = root.AddComponent<CapsuleCollider>();
            capsule.center = new Vector3(0f, RobotRig.StandingHeight * 0.5f, 0f);
            capsule.height = RobotRig.StandingHeight;
            capsule.radius = 0.3f;
            HoverInfo.Attach(root, CastRoles.Label(role), detail);
        }

        /// <summary>Seats the robot in a vehicle: parented, scaled down and kept there.</summary>
        public void MountOn(Transform vehicle, Vector3 localPosition, float scale)
        {
            Transform root = rig.Root;
            root.SetParent(vehicle, false);
            root.localPosition = localPosition;
            root.localRotation = Quaternion.identity;
            root.localScale = Vector3.one * scale;
        }

        public void SetClock(float playbackSpeed, bool isRunning)
        {
            speed = playbackSpeed;
            running = isRunning;
            ApplyClock();
        }

        /// <summary>Walks the route so it ends when the window (choreography seconds) ends.</summary>
        public void WalkRoute(IReadOnlyList<Vector3> route, float windowSeconds, bool carrying)
        {
            motor.IsCarrying = carrying;
            hasFacing = false;
            float distance = StepTiming.PathLength(rig.Root.position, route);
            if (distance < StepTiming.MinimumWalkDistance)
            {
                motor.MoveAlong(NoRoute);
                legScale = 1f;
            }
            else
            {
                legScale = StepTiming.WalkScale(distance, windowSeconds);
                motor.MoveAlong(route);
            }
            ApplyClock();
        }

        public void SetCarrying(bool carrying)
        {
            motor.IsCarrying = carrying;
        }

        /// <summary>Holds the pose while standing; the same key keeps the running animation instead of restarting it.</summary>
        public void Stand(string key, Func<float, RobotPose> pose)
        {
            if (key == poseKey)
            {
                return;
            }
            poseKey = key;
            motor.SetStationaryPose(pose);
        }

        public void StandIdle()
        {
            Stand(IdleKey, time => RobotPoses.Idle(time + idleOffset));
        }

        public void StandWork(RobotStation station)
        {
            Stand("work:" + station, time => RobotPoses.Work(time, station));
        }

        public void FaceToward(Vector3 worldPoint)
        {
            Vector3 direction = worldPoint - rig.Root.position;
            direction.y = 0f;
            if (direction.sqrMagnitude < 1e-4f)
            {
                return;
            }
            facing = Quaternion.LookRotation(direction);
            hasFacing = true;
        }

        public void FaceHome()
        {
            facing = HomeRotation;
            hasFacing = true;
        }

        /// <summary>Cancels any walk and puts the robot back at its post.</summary>
        public void SnapHome()
        {
            motor.MoveAlong(NoRoute);
            motor.IsCarrying = false;
            legScale = 1f;
            hasFacing = false;
            rig.Root.SetPositionAndRotation(Home, HomeRotation);
            ApplyClock();
        }

        /// <summary>Turns a standing robot toward its facing target; choreography seconds.</summary>
        public void Tick(float deltaSeconds)
        {
            if (deltaSeconds <= 0f || !hasFacing || motor.IsMoving)
            {
                return;
            }
            float blend = 1f - Mathf.Exp(-RobotMotor.TurnRate * deltaSeconds);
            rig.Root.rotation = Quaternion.Slerp(rig.Root.rotation, facing, blend);
        }

        void HandleArrived()
        {
            legScale = 1f;
            ApplyClock();
        }

        void ApplyClock()
        {
            motor.TimeScale = StepTiming.MotorScale(legScale, speed, running);
        }
    }
}
