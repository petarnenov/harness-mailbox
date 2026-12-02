using System;
using System.Collections.Generic;
using UnityEngine;

namespace Factory.Robots
{
    /// <summary>Walks a robot along world waypoints; the gait advances with distance so feet do not slide.</summary>
    public sealed class RobotMotor : MonoBehaviour
    {
        public const float WalkSpeed = 1.2f;
        public const float StrideLength = 0.9f;
        public const float TurnRate = 10f;
        public const float BlendRate = 12f;

        readonly List<Vector3> waypoints = new List<Vector3>();
        RobotRig rig;
        Func<float, RobotPose> stationaryPose;
        bool holdsPoseExactly;
        int nextIndex;
        float gaitPhase;
        float stationaryTime;
        float timeScale = 1f;
        bool arrivalPending;

        public event Action OnArrived;

        public RobotRig Rig => rig;
        public bool IsMoving { get; private set; }
        public bool IsCarrying { get; set; }
        public float GaitPhase => gaitPhase;

        /// <summary>Playback speed set by the choreography; 0 pauses the robot. Negative values are treated as 0.</summary>
        public float TimeScale
        {
            get => timeScale;
            set => timeScale = Mathf.Max(0f, value);
        }

        public static RobotMotor Attach(RobotRig rig)
        {
            var motor = rig.Root.gameObject.AddComponent<RobotMotor>();
            motor.rig = rig;
            return motor;
        }

        /// <summary>Gait phase in 0..1 after travelling the given distance from the given phase.</summary>
        public static float AdvanceGaitPhase(float phase, float distance)
        {
            float advanced = phase + distance / StrideLength;
            return advanced - Mathf.Floor(advanced);
        }

        public void MoveAlong(IReadOnlyList<Vector3> worldWaypoints)
        {
            waypoints.Clear();
            waypoints.AddRange(worldWaypoints);
            nextIndex = 0;
            IsMoving = waypoints.Count > 0;
            stationaryTime = 0f;
            holdsPoseExactly = false;
        }

        /// <summary>Pose to hold while not moving, as a function of seconds spent standing; null means idle.</summary>
        public void SetStationaryPose(Func<float, RobotPose> poseAtTime)
        {
            stationaryPose = poseAtTime;
            stationaryTime = 0f;
            holdsPoseExactly = false;
        }

        /// <summary>Like SetStationaryPose, but the rig follows the pose frame by frame without smoothing, for fast moves.</summary>
        public void HoldPoseExactly(Func<float, RobotPose> poseAtTime)
        {
            SetStationaryPose(poseAtTime);
            holdsPoseExactly = true;
            rig.Apply(poseAtTime(0f));
        }

        public void Tick(float deltaSeconds)
        {
            float dt = deltaSeconds * timeScale;
            if (dt <= 0f)
            {
                return;
            }
            if (IsMoving)
            {
                WalkPath(dt);
            }
            else
            {
                stationaryTime += dt;
            }
            if (holdsPoseExactly && !IsMoving)
            {
                rig.Apply(TargetPose());
            }
            else
            {
                rig.BlendTo(TargetPose(), 1f - Mathf.Exp(-BlendRate * dt));
            }
            RaiseArrival();
        }

        void Update()
        {
            Tick(Time.deltaTime);
        }

        void WalkPath(float dt)
        {
            float budget = WalkSpeed * dt;
            float travelled = 0f;
            Vector3 heading = Vector3.zero;

            while (nextIndex < waypoints.Count)
            {
                Vector3 offset = waypoints[nextIndex] - transform.position;
                float distance = offset.magnitude;
                if (distance > budget)
                {
                    transform.position += offset / distance * budget;
                    travelled += budget;
                    heading = offset;
                    break;
                }
                transform.position = waypoints[nextIndex];
                budget -= distance;
                travelled += distance;
                if (distance > 1e-4f)
                {
                    heading = offset;
                }
                nextIndex++;
            }

            gaitPhase = AdvanceGaitPhase(gaitPhase, travelled);
            TurnToward(heading, dt);
            if (nextIndex >= waypoints.Count)
            {
                FinishPath();
            }
        }

        void TurnToward(Vector3 heading, float dt)
        {
            heading.y = 0f;
            if (heading.sqrMagnitude < 1e-6f)
            {
                return;
            }
            Quaternion target = Quaternion.LookRotation(heading.normalized, Vector3.up);
            transform.rotation = Quaternion.Slerp(transform.rotation, target, 1f - Mathf.Exp(-TurnRate * dt));
        }

        void FinishPath()
        {
            waypoints.Clear();
            nextIndex = 0;
            IsMoving = false;
            stationaryTime = 0f;
            arrivalPending = true;
        }

        RobotPose TargetPose()
        {
            if (IsMoving)
            {
                return IsCarrying ? RobotPoses.Carry(gaitPhase) : RobotPoses.Walk(gaitPhase, WalkSpeed);
            }
            if (IsCarrying)
            {
                return RobotPoses.Carry(gaitPhase, 0f);
            }
            return stationaryPose != null ? stationaryPose(stationaryTime) : RobotPoses.Idle(stationaryTime);
        }

        void RaiseArrival()
        {
            if (!arrivalPending)
            {
                return;
            }
            arrivalPending = false;
            OnArrived?.Invoke();
        }
    }
}
