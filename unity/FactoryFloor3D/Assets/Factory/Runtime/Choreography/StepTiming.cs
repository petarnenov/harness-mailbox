using System.Collections.Generic;
using Factory.Core;
using Factory.Robots;
using UnityEngine;

namespace Factory.Choreography
{
    /// <summary>A span of one step, in choreography seconds (0..1 inside a step).</summary>
    public readonly struct TimeWindow
    {
        public readonly float Start;
        public readonly float End;

        public TimeWindow(float start, float end)
        {
            Start = start;
            End = end;
        }

        public float Duration => End - Start;

        public bool Contains(float time)
        {
            return time >= Start && time < End;
        }

        public float Progress(float time)
        {
            if (Duration <= 0f)
            {
                return time >= Start ? 1f : 0f;
            }
            return Mathf.Clamp01((time - Start) / Duration);
        }
    }

    /// <summary>Pure timing rules: speed to clock, walk speed compression and easing.</summary>
    public static class StepTiming
    {
        /// <summary>Choreography seconds in one step; real time is this divided by the playback speed.</summary>
        public const float StepLength = FactoryConstants.StepSeconds;

        /// <summary>Shorter walks than this are not animated.</summary>
        public const float MinimumWalkDistance = 0.02f;

        /// <summary>Real seconds one step takes at the given speed.</summary>
        public static float RealSeconds(float speed)
        {
            return FactorySpeed.StepDuration(speed);
        }

        /// <summary>Choreography seconds that pass during realDelta; zero while not running.</summary>
        public static float ChoreoDelta(float realDelta, float speed, bool running)
        {
            if (!running || realDelta <= 0f || speed <= 0f)
            {
                return 0f;
            }
            return realDelta * speed;
        }

        /// <summary>Multiplier of the motor walk speed so a walk of the given length ends exactly when its window ends.</summary>
        public static float WalkScale(float distance, float windowSeconds)
        {
            if (distance < MinimumWalkDistance || windowSeconds <= 0f)
            {
                return 1f;
            }
            return distance / (RobotMotor.WalkSpeed * windowSeconds);
        }

        /// <summary>RobotMotor.TimeScale for the current leg, playback speed and run state; 0 while paused or hidden.</summary>
        public static float MotorScale(float legScale, float speed, bool running)
        {
            return running ? Mathf.Max(0f, legScale) * Mathf.Max(0f, speed) : 0f;
        }

        public static float PathLength(Vector3 start, IReadOnlyList<Vector3> route)
        {
            float length = 0f;
            Vector3 previous = start;
            foreach (Vector3 point in route)
            {
                length += Vector3.Distance(previous, point);
                previous = point;
            }
            return length;
        }

        public static float Ease(float progress)
        {
            return Mathf.SmoothStep(0f, 1f, Mathf.Clamp01(progress));
        }
    }
}
