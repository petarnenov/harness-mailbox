using System.Collections.Generic;

namespace Factory.Choreography
{
    /// <summary>
    /// When the office owner may kick each unresponsive worker again: at once on first sight, then once per interval
    /// while the lane stays unresponsive. A lane that recovers is forgotten, so a new stall is kicked at once.
    /// </summary>
    internal sealed class BossKickSchedule
    {
        public const float IntervalSeconds = 60f;

        readonly Dictionary<string, float> lastKick = new Dictionary<string, float>();
        float clock;

        public void Advance(float seconds)
        {
            if (seconds > 0f)
            {
                clock += seconds;
            }
        }

        /// <summary>The lanes due for a kick now, in the given order; they count as kicked from now on.</summary>
        public List<string> TakeDue(IReadOnlyList<string> unresponsiveLaneIds)
        {
            var current = new HashSet<string>(unresponsiveLaneIds);
            Forget(current);
            var due = new List<string>();
            foreach (string laneId in unresponsiveLaneIds)
            {
                bool kicked = lastKick.TryGetValue(laneId, out float at);
                if (due.Contains(laneId) || (kicked && clock - at < IntervalSeconds))
                {
                    continue;
                }
                lastKick[laneId] = clock;
                due.Add(laneId);
            }
            return due;
        }

        void Forget(HashSet<string> current)
        {
            var recovered = new List<string>();
            foreach (string laneId in lastKick.Keys)
            {
                if (!current.Contains(laneId))
                {
                    recovered.Add(laneId);
                }
            }
            foreach (string laneId in recovered)
            {
                lastKick.Remove(laneId);
            }
        }
    }
}
