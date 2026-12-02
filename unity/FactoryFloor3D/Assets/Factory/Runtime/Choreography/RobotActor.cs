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
        bool watching;
        Quaternion facingBeforeWatch;
        float legScale = 1f;
        float speed = 1f;
        bool running = true;
        string poseKey = string.Empty;
        Func<float, RobotPose> currentPose;
        string restKey = IdleKey;
        Func<float, RobotPose> restPose;
        float briefSecondsLeft;
        string afterBriefKey = string.Empty;
        Func<float, RobotPose> afterBriefPose;

        RobotActor(RobotRig rig, RobotMotor motor, Vector3 home, Quaternion homeRotation)
        {
            this.rig = rig;
            this.motor = motor;
            Home = home;
            HomeRotation = homeRotation;
            idleOffset = Mathf.Abs(home.x * 0.37f + home.z * 0.73f) % 7f;
            restPose = time => RobotPoses.Idle(time + idleOffset);
        }

        public Vector3 Home { get; }
        public Quaternion HomeRotation { get; }
        public RobotRole Role => rig.Role;
        public Transform Root => rig.Root;
        public Transform CarryAnchor => rig.CarryAnchor;
        public Transform RightGrip => rig.RightGrip;
        public bool IsMoving => motor.IsMoving;
        /// <summary>Key of the pose the robot holds while standing still.</summary>
        public string PoseKey => poseKey;
        public bool InBriefPose => briefSecondsLeft > 0f;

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
            watching = false;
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

        /// <summary>
        /// Holds the pose while standing; the same key keeps the running animation instead of restarting it.
        /// During a brief pose the new pose is kept for when the brief one ends.
        /// </summary>
        public void Stand(string key, Func<float, RobotPose> pose)
        {
            if (InBriefPose)
            {
                afterBriefKey = key;
                afterBriefPose = pose;
                return;
            }
            Apply(key, pose);
        }

        /// <summary>The robot's resting pose; the default is standing idle.</summary>
        public void StandIdle()
        {
            Stand(restKey, restPose);
        }

        /// <summary>Replaces the resting pose that StandIdle uses, and takes it at once when the robot is resting.</summary>
        public void SetRestPose(string key, Func<float, RobotPose> pose)
        {
            bool resting = poseKey == restKey;
            restKey = key;
            restPose = pose;
            if (resting)
            {
                StandIdle();
            }
        }

        /// <summary>Plays a pose for a number of choreography seconds, then returns to the pose held before (or set meanwhile).</summary>
        public void StandBriefly(string key, Func<float, RobotPose> pose, float seconds)
        {
            if (!InBriefPose)
            {
                afterBriefKey = poseKey;
                afterBriefPose = currentPose;
            }
            briefSecondsLeft = Mathf.Max(1e-4f, seconds);
            poseKey = key;
            currentPose = pose;
            motor.SetStationaryPose(pose);
        }

        /// <summary>Ends a brief pose at once and returns to the pose it interrupted.</summary>
        public void EndBriefPose()
        {
            if (!InBriefPose)
            {
                return;
            }
            FinishBriefPose();
        }

        void FinishBriefPose()
        {
            briefSecondsLeft = 0f;
            Apply(afterBriefKey, afterBriefPose);
        }

        public void StandWork(RobotStation station)
        {
            Stand("work:" + station, time => RobotPoses.Work(time, station));
        }

        public void FaceToward(Vector3 worldPoint)
        {
            watching = false;
            TurnToward(worldPoint);
        }

        public void FaceHome()
        {
            watching = false;
            facing = HomeRotation;
            hasFacing = true;
        }

        /// <summary>Turns to look at a point, remembering which way it faced so StopWatching can turn it back.</summary>
        public void Watch(Vector3 worldPoint)
        {
            facingBeforeWatch = hasFacing ? facing : rig.Root.rotation;
            watching = true;
            TurnToward(worldPoint);
        }

        /// <summary>Turns back to the facing it had before Watch, unless it was told to face elsewhere meanwhile.</summary>
        public void StopWatching()
        {
            if (!watching)
            {
                return;
            }
            watching = false;
            facing = facingBeforeWatch;
            hasFacing = true;
        }

        /// <summary>Takes a fast pose that the body follows exactly, frame by frame, with no smoothing lag.</summary>
        public void StandExactly(string key, Func<float, RobotPose> pose)
        {
            briefSecondsLeft = 0f;
            poseKey = key;
            currentPose = pose;
            motor.HoldPoseExactly(pose);
        }

        /// <summary>Takes the resting pose at once, body included, as after a reset.</summary>
        public void RestAtOnce()
        {
            briefSecondsLeft = 0f;
            poseKey = restKey;
            currentPose = restPose;
            motor.SetStationaryPose(restPose);
            rig.Apply(restPose(0f));
        }

        /// <summary>Stops any walk and puts the robot at a point, keeping its rotation, in the given pose at once.</summary>
        public void PlaceAt(Vector3 position, string key, Func<float, RobotPose> pose)
        {
            motor.MoveAlong(NoRoute);
            legScale = 1f;
            briefSecondsLeft = 0f;
            rig.Root.position = position;
            poseKey = key;
            currentPose = pose;
            motor.SetStationaryPose(pose);
            rig.Apply(pose(0f));
            ApplyClock();
        }

        void TurnToward(Vector3 worldPoint)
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

        /// <summary>Cancels any walk and puts the robot back at its post.</summary>
        public void SnapHome()
        {
            motor.MoveAlong(NoRoute);
            motor.IsCarrying = false;
            legScale = 1f;
            hasFacing = false;
            watching = false;
            rig.Root.SetPositionAndRotation(Home, HomeRotation);
            ApplyClock();
        }

        /// <summary>Counts down a brief pose and turns a standing robot toward its facing target; choreography seconds.</summary>
        public void Tick(float deltaSeconds)
        {
            if (deltaSeconds <= 0f)
            {
                return;
            }
            if (InBriefPose)
            {
                briefSecondsLeft -= deltaSeconds;
                if (briefSecondsLeft <= 0f)
                {
                    FinishBriefPose();
                }
            }
            if (!hasFacing || motor.IsMoving)
            {
                return;
            }
            float blend = 1f - Mathf.Exp(-RobotMotor.TurnRate * deltaSeconds);
            rig.Root.rotation = Quaternion.Slerp(rig.Root.rotation, facing, blend);
        }

        void Apply(string key, Func<float, RobotPose> pose)
        {
            if (key == poseKey)
            {
                return;
            }
            poseKey = key;
            currentPose = pose;
            motor.SetStationaryPose(pose);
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
