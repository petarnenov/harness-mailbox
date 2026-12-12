using System.Collections.Generic;
using Factory.Core;

namespace Factory.Data
{
    /// <summary>Pure port of the box-state rules of static/factory.js (advance, consistency, refusal checkpoint).</summary>
    public static class FactoryAdvance
    {
        public static List<FactoryBoxState> InitialState(IReadOnlyList<FactoryBox> boxes)
        {
            var state = new List<FactoryBoxState>(boxes.Count);
            foreach (FactoryBox box in boxes) state.Add(new FactoryBoxState(box.TaskId, box.LaneId, null, null, false));
            return state;
        }

        public static FactoryBoxState Find(IReadOnlyList<FactoryBoxState> state, string taskId)
        {
            foreach (FactoryBoxState box in state)
            {
                if (box.TaskId == taskId) return box;
            }
            return null;
        }

        /// <summary>Index of the station in the fixed station order, or -1.</summary>
        public static int StationIndex(string stage)
        {
            for (int index = 0; index < FactoryConstants.Stations.Count; index++)
            {
                if (FactoryConstants.Stations[index] == stage) return index;
            }
            return -1;
        }

        /// <summary>Lowest slot not taken by another box of the same lane at the same station.</summary>
        public static int FreeSlot(IReadOnlyList<FactoryBoxState> state, string laneId, int station)
        {
            var taken = new HashSet<int>();
            foreach (FactoryBoxState box in state)
            {
                if (box.LaneId == laneId && box.Station == station && box.Slot.HasValue) taken.Add(box.Slot.Value);
            }
            int slot = 0;
            while (taken.Contains(slot)) slot++;
            return slot;
        }

        public static List<FactoryBoxState> Apply(IReadOnlyList<FactoryBoxState> state, FactoryStep step)
        {
            var next = new List<FactoryBoxState>(state.Count);
            foreach (FactoryBoxState box in state) next.Add(box.TaskId == step.TaskId ? BoxAfter(box, step, state) : box);
            return next;
        }

        private static FactoryBoxState BoxAfter(FactoryBoxState box, FactoryStep step, IReadOnlyList<FactoryBoxState> state)
        {
            if (step.Kind == FactoryConstants.KindExit) return new FactoryBoxState(box.TaskId, box.LaneId, null, null, true);
            if (step.Kind == FactoryConstants.KindRefuse) return box;
            int station = StationIndex(step.Stage);
            var others = new List<FactoryBoxState>();
            foreach (FactoryBoxState other in state)
            {
                if (other.TaskId != box.TaskId) others.Add(other);
            }
            return new FactoryBoxState(box.TaskId, box.LaneId, station, FreeSlot(others, box.LaneId, station), false);
        }

        /// <summary>An enter needs a box off the belts; move, refuse and exit need a box on them. Gone boxes accept nothing.</summary>
        public static bool StepApplies(IReadOnlyList<FactoryBoxState> state, FactoryStep step)
        {
            FactoryBoxState box = Find(state, step.TaskId);
            if (box == null || box.Gone) return false;
            return step.Kind == FactoryConstants.KindEnter ? !box.Station.HasValue : box.Station.HasValue;
        }

        public static List<FactoryStep> ConsistentSteps(IReadOnlyList<FactoryStep> candidates, IReadOnlyList<FactoryBox> boxes)
        {
            List<FactoryBoxState> state = InitialState(boxes);
            var kept = new List<FactoryStep>();
            foreach (FactoryStep step in candidates)
            {
                if (!StepApplies(state, step)) continue;
                state = Apply(state, step);
                kept.Add(step);
            }
            return kept;
        }

        /// <summary>State after the first <paramref name="count"/> steps.</summary>
        public static List<FactoryBoxState> StateAfter(IReadOnlyList<FactoryBox> boxes, IReadOnlyList<FactoryStep> steps, int count)
        {
            List<FactoryBoxState> state = InitialState(boxes);
            int limit = System.Math.Min(steps.Count, System.Math.Max(0, count));
            for (int index = 0; index < limit; index++) state = Apply(state, steps[index]);
            return state;
        }

        public static int OnFloor(IReadOnlyList<FactoryBoxState> state)
        {
            int count = 0;
            foreach (FactoryBoxState box in state)
            {
                if (box.Station.HasValue) count++;
            }
            return count;
        }

        /// <summary>G1 or G2 for a refusal; a "report" refusal is G1 up to implementation and G2 after.</summary>
        public static string RefusalCheckpoint(string gate, int station)
        {
            if (gate == FactoryConstants.GateOne || gate == FactoryConstants.GateTwo) return gate;
            return station <= 1 ? FactoryConstants.GateOne : FactoryConstants.GateTwo;
        }

        /// <summary>Lane animation state: working, waiting, blocked or null (idle/unknown). Replay forces working.</summary>
        public static string LaneActivity(FactoryLane lane, bool replaying)
        {
            if (replaying) return "working";
            string status = lane.LastStatus?.Status;
            return status != null && status != FactoryConstants.StatusIdle ? status : null;
        }

        /// <summary>Whether the lane's worker is busy: working, waiting or blocked (a replay counts as busy).</summary>
        public static bool LaneBusy(FactoryLane lane, bool replaying)
        {
            return LaneActivity(lane, replaying) != null;
        }

        /// <summary>Whether a box shows its resolved-block mark; replays never do.</summary>
        public static bool ShowsBlockResolved(FactoryBox box, bool replaying)
        {
            return !replaying && box.BlockResolved;
        }
    }
}
