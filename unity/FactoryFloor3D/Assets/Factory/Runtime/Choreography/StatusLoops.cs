using Factory.Data;
using Factory.Robots;
using UnityEngine;

namespace Factory.Choreography
{
    public enum LoopKind
    {
        None,
        Work,
        Waiting,
        Blocked
    }

    public enum WorkGlyph
    {
        Magnifier,
        Code,
        Document,
        Checklist
    }

    /// <summary>Pure selection and motion rules of the lane status loops (static/factory.js factoryStartWork).</summary>
    public static class StatusLoops
    {
        public const float GlyphTravelSeconds = 0.5f;
        public const float PulseSeconds = 1.6f;
        public const float GlyphHeight = 0.8f;
        public const float EnvelopeHeight = 0.9f;
        public const float PadlockHeight = 0.95f;
        public const float WorkerPostHeight = 1.25f;

        /// <summary>The loop for a lane activity (working, waiting, blocked or null); a resolved block shows nothing.</summary>
        public static LoopKind Select(string activity, bool blockResolved)
        {
            switch (activity)
            {
                case "working": return LoopKind.Work;
                case "waiting": return LoopKind.Waiting;
                case "blocked": return blockResolved ? LoopKind.None : LoopKind.Blocked;
                default: return LoopKind.None;
            }
        }

        /// <summary>The loop of a box on its lane; the padlock shows only on a box whose task the newest blocked report names.</summary>
        public static LoopKind Select(FactoryLane lane, FactoryBox box, bool replaying)
        {
            string activity = FactoryAdvance.LaneActivity(lane, replaying);
            bool padlockWithheld = activity == "blocked" && !box.ReportedBlocked;
            return padlockWithheld ? LoopKind.None : Select(activity, FactoryAdvance.ShowsBlockResolved(box, replaying));
        }

        public static WorkGlyph GlyphFor(int station)
        {
            switch (station)
            {
                case 0: return WorkGlyph.Magnifier;
                case 1: return WorkGlyph.Code;
                case 3: return WorkGlyph.Checklist;
                default: return WorkGlyph.Document;
            }
        }

        public static RobotStation WorkStation(int station)
        {
            return (RobotStation)Mathf.Clamp(station, 0, 3);
        }

        /// <summary>0..1..0 travel of the working glyph between the robot and the box.</summary>
        public static float GlyphTravel(float time)
        {
            return StepTiming.Ease(Mathf.PingPong(time / GlyphTravelSeconds, 1f));
        }

        public static float PulseScale(float time)
        {
            return 1f + 0.12f * Mathf.Sin(time * Mathf.PI * 2f / PulseSeconds);
        }

        public static Vector3 GlyphPosition(LoopKind kind, float time, Vector3 post, Vector3 boxSpot)
        {
            switch (kind)
            {
                case LoopKind.Work:
                    return Vector3.Lerp(post, boxSpot + Vector3.up * GlyphHeight, GlyphTravel(time));
                case LoopKind.Waiting:
                    return boxSpot + Vector3.up * (EnvelopeHeight + 0.08f * Mathf.Sin(time * Mathf.PI * 2f / PulseSeconds));
                case LoopKind.Blocked:
                    return boxSpot + Vector3.up * PadlockHeight;
                default:
                    return boxSpot;
            }
        }
    }
}
