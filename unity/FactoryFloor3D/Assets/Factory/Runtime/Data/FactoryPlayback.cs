using System.Collections.Generic;
using System.Text;
using Factory.Core;

namespace Factory.Data
{
    public sealed class FactorySplit
    {
        public readonly List<FactoryStep> Played = new List<FactoryStep>();
        public readonly List<FactoryStep> Fresh = new List<FactoryStep>();
    }

    /// <summary>
    /// Tracks which event ids have been animated so a refresh plays only unplayed ids, and
    /// builds the scene key that lets identical refreshes be skipped (static/factory.js).
    /// </summary>
    public sealed class FactoryPlayback
    {
        private readonly HashSet<string> playedIds = new HashSet<string>();

        public IReadOnlyCollection<string> PlayedIds => playedIds;

        public string ReplayId { get; private set; } = string.Empty;

        public bool Replaying => ReplayId != string.Empty;

        public bool IsPlayed(string stepId) => playedIds.Contains(stepId);

        public void MarkPlayed(string stepId) => playedIds.Add(stepId);

        public FactorySplit Split(FactoryPlan plan)
        {
            var split = new FactorySplit();
            foreach (FactoryStep step in plan.Steps)
            {
                if (IsPlayed(step.Id)) split.Played.Add(step);
                else split.Fresh.Add(step);
            }
            return split;
        }

        /// <summary>Back to the live view: nothing replays and every known event counts as already played.</summary>
        public void ShowCurrentState(FactoryPlan full)
        {
            ReplayId = string.Empty;
            playedIds.Clear();
            foreach (FactoryStep step in full.Steps) playedIds.Add(step.Id);
        }

        public void StartReplay(string taskId)
        {
            ReplayId = taskId ?? string.Empty;
            playedIds.Clear();
        }

        /// <summary>Events of tasks hidden by the scope are never animated, so count them as played.</summary>
        public void MarkHiddenPlayed(FactoryPlan full, FactoryScope scope)
        {
            var visible = new HashSet<string>();
            foreach (FactoryBox box in full.Boxes)
            {
                if (scope.Shows(box, string.Empty)) visible.Add(box.TaskId);
            }
            foreach (FactoryStep step in full.Steps)
            {
                if (!visible.Contains(step.TaskId)) playedIds.Add(step.Id);
            }
        }

        /// <summary>A first load, or a mode change, rebuilds the scene from scratch.</summary>
        public static bool IsFirstLoad(FactoryPlan current, FactoryPlan incoming)
        {
            return current == null || current.Mode != incoming.Mode;
        }

        /// <summary>Whether the incoming plan looks identical to the current scene over the current step count (identical refreshes are skipped).</summary>
        public bool IsSameScene(FactoryPlan incoming, FactoryPlan current)
        {
            int count = current.Steps.Count;
            return SceneKey(incoming, ReplayId, count) == SceneKey(current, ReplayId, count);
        }

        /// <summary>Deterministic key over lanes, boxes and the first <paramref name="stepCount"/> steps.</summary>
        public static string SceneKey(FactoryPlan plan, string replayId, int stepCount)
        {
            bool replaying = !string.IsNullOrEmpty(replayId);
            var key = new StringBuilder("[[");
            for (int index = 0; index < plan.Lanes.Count; index++)
            {
                FactoryLane lane = plan.Lanes[index];
                AppendItem(key, index, Array(Quote(lane.SessionId), Quote(lane.Project),
                    Quote(FactoryAdvance.LaneActivity(lane, replaying)), Bool(lane.HasIncident)));
            }
            key.Append("],[");
            for (int index = 0; index < plan.Boxes.Count; index++)
            {
                FactoryBox box = plan.Boxes[index];
                AppendItem(key, index, Array(Quote(box.TaskId), Quote(box.LaneId), Bool(FactoryAdvance.ShowsBlockResolved(box, replaying)), Bool(!replaying && box.ReportedBlocked)));
            }
            key.Append("],[");
            int limit = System.Math.Min(System.Math.Max(0, stepCount), plan.Steps.Count);
            for (int index = 0; index < limit; index++)
            {
                FactoryStep step = plan.Steps[index];
                AppendItem(key, index, Array(Quote(step.Id), Quote(step.At), Quote(step.TaskId), Quote(step.Kind), Quote(step.Stage), Quote(step.Gate)));
            }
            return key.Append("]]").ToString();
        }

        private static void AppendItem(StringBuilder key, int index, string item)
        {
            if (index > 0) key.Append(',');
            key.Append(item);
        }

        private static string Array(params string[] parts) => "[" + string.Join(",", parts) + "]";

        private static string Quote(string text) => text == null ? "null" : MiniJson.Quote(text);

        private static string Bool(bool value) => value ? "true" : "false";
    }
}
