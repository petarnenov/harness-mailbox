using System.Collections.Generic;
using Factory.Data;
using Factory.Robots;

namespace Factory.Choreography
{
    /// <summary>Which robots stand where, and the fixed texts shown for them.</summary>
    public static class CastRoles
    {
        const float PairSpread = 0.4f;

        static readonly RobotRole[] Investigating = { RobotRole.Worker };
        static readonly RobotRole[] Implementation = { RobotRole.Writer, RobotRole.Tester };
        static readonly RobotRole[] Review = { RobotRole.Reviewer };
        static readonly RobotRole[] Verification = { RobotRole.Verifier };

        /// <summary>The robots of one station in standing order; the first one is the lead that walks with boxes.</summary>
        public static IReadOnlyList<RobotRole> StationRoles(int station)
        {
            switch (station)
            {
                case 0: return Investigating;
                case 1: return Implementation;
                case 2: return Review;
                default: return Verification;
            }
        }

        /// <summary>Offsets along the belt axis that keep a station crew apart.</summary>
        public static float[] StationOffsets(int crewSize)
        {
            if (crewSize <= 1)
            {
                return new[] { 0f };
            }
            var offsets = new float[crewSize];
            for (int index = 0; index < crewSize; index++)
            {
                offsets[index] = (index - (crewSize - 1) * 0.5f) * 2f * PairSpread;
            }
            return offsets;
        }

        public static string Label(RobotRole role)
        {
            switch (role)
            {
                case RobotRole.Worker: return "Worker";
                case RobotRole.Writer: return "Writer";
                case RobotRole.Tester: return "Tester";
                case RobotRole.Reviewer: return "Reviewer";
                case RobotRole.Verifier: return "Verifier";
                case RobotRole.Inspector: return "Inspector";
                case RobotRole.ProductOwner: return "Product owner";
                case RobotRole.Driver: return "Driver";
                case RobotRole.Secretary: return "Secretary";
                default: return "Office owner";
            }
        }

        /// <summary>Session name, else the project, else the session id: the text that names a lane on screen.</summary>
        public static string LaneLabel(FactoryLane lane)
        {
            if (!string.IsNullOrEmpty(lane.Name))
            {
                return lane.Name;
            }
            return string.IsNullOrEmpty(lane.Project) ? lane.SessionId : lane.Project;
        }
    }
}
