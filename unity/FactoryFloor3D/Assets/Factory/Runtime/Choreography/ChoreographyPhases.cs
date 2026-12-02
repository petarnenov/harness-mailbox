using System.Collections.Generic;
using Factory.Core;

namespace Factory.Choreography
{
    public readonly struct Phase
    {
        public readonly string Name;
        public readonly TimeWindow Window;

        public Phase(string name, TimeWindow window)
        {
            Name = name;
            Window = window;
        }
    }

    /// <summary>The fixed split of one step (0..1 choreography seconds) into named phases per event kind.</summary>
    public static class ChoreographyPhases
    {
        public static readonly TimeWindow EnterCarry = new TimeWindow(0f, 0.45f);
        public static readonly TimeWindow EnterPlace = new TimeWindow(0.45f, 0.6f);
        public static readonly TimeWindow EnterReturn = new TimeWindow(0.6f, 1f);

        public static readonly TimeWindow MoveRide = new TimeWindow(0f, 0.55f);
        public static readonly TimeWindow MoveHome = new TimeWindow(0.55f, 1f);

        public static readonly TimeWindow RefuseToGate = new TimeWindow(0f, 0.3f);
        public static readonly TimeWindow RefuseInspect = new TimeWindow(0.3f, 0.5f);
        public static readonly TimeWindow RefuseShake = new TimeWindow(0.5f, 0.85f);
        public static readonly TimeWindow RefuseRage = new TimeWindow(0.3f, 0.85f);
        public static readonly TimeWindow RefuseMoney = new TimeWindow(0.35f, 0.8f);
        public static readonly TimeWindow RefuseBack = new TimeWindow(0.55f, 0.95f);

        public static readonly TimeWindow ExitCarCome = new TimeWindow(0f, 0.3f);
        public static readonly TimeWindow ExitPick = new TimeWindow(0f, 0.1f);
        public static readonly TimeWindow ExitWalk = new TimeWindow(0f, 0.5f);
        public static readonly TimeWindow ExitHandoff = new TimeWindow(0.5f, 0.65f);
        public static readonly TimeWindow ExitReturn = new TimeWindow(0.65f, 0.97f);
        public static readonly TimeWindow ExitCarLeave = new TimeWindow(0.65f, 1f);
        public static readonly TimeWindow ExitCheer = new TimeWindow(0.5f, 0.95f);
        public static readonly TimeWindow ExitMoney = new TimeWindow(0.6f, 0.95f);

        /// <summary>Choreography seconds the car needs to roll back to its parking spot after leaving.</summary>
        public const float CarReturnSeconds = 0.6f;

        static readonly Phase[] Enter =
        {
            new Phase("carry", EnterCarry), new Phase("place", EnterPlace), new Phase("return", EnterReturn)
        };

        static readonly Phase[] Move =
        {
            new Phase("ride", MoveRide), new Phase("home", MoveHome)
        };

        static readonly Phase[] Refuse =
        {
            new Phase("to-gate", RefuseToGate), new Phase("inspect", RefuseInspect), new Phase("shake", RefuseShake),
            new Phase("rage", RefuseRage), new Phase("money", RefuseMoney), new Phase("back", RefuseBack)
        };

        static readonly Phase[] Exit =
        {
            new Phase("car-come", ExitCarCome), new Phase("pick", ExitPick), new Phase("walk", ExitWalk),
            new Phase("handoff", ExitHandoff), new Phase("return", ExitReturn), new Phase("car-leave", ExitCarLeave),
            new Phase("cheer", ExitCheer), new Phase("money", ExitMoney)
        };

        static readonly Phase[] None = new Phase[0];

        public static IReadOnlyList<Phase> For(string kind)
        {
            switch (kind)
            {
                case FactoryConstants.KindEnter: return Enter;
                case FactoryConstants.KindMove: return Move;
                case FactoryConstants.KindRefuse: return Refuse;
                case FactoryConstants.KindExit: return Exit;
                default: return None;
            }
        }

        /// <summary>Names of the phases of the kind that are running at the given time inside the step.</summary>
        public static List<string> ActiveAt(string kind, float time)
        {
            var names = new List<string>();
            foreach (Phase phase in For(kind))
            {
                if (phase.Window.Contains(time))
                {
                    names.Add(phase.Name);
                }
            }
            return names;
        }
    }
}
