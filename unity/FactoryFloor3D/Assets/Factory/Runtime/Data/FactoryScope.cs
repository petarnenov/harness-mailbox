using System.Collections.Generic;
using Factory.Core;

namespace Factory.Data
{
    /// <summary>Host-selected task scope (SetScope) and the visible-plan filtering of static/factory.js.</summary>
    public sealed class FactoryScope
    {
        public const string OpenKey = "open";

        public static readonly FactoryScope Open = new FactoryScope(false, new HashSet<string>(), OpenKey);

        public readonly bool Limited;
        public readonly IReadOnlyCollection<string> TaskIds;
        public readonly string Key;

        private readonly HashSet<string> taskIdSet;

        public FactoryScope(bool limited, IEnumerable<string> taskIds, string key)
        {
            Limited = limited;
            taskIdSet = new HashSet<string>(taskIds);
            TaskIds = taskIdSet;
            Key = key;
        }

        /// <summary>Parses {"limited":bool,"taskIds":[string],"key":string}; false when malformed.</summary>
        public static bool TryParse(string json, out FactoryScope scope)
        {
            scope = null;
            bool parsed = MiniJson.TryParse(json, out object root);
            if (!parsed || !(root is Dictionary<string, object>)) return false;
            var taskIds = new List<string>();
            foreach (object item in MiniJson.List(MiniJson.Field(root, "taskIds")))
            {
                string taskId = MiniJson.Text(item);
                if (taskId != null) taskIds.Add(taskId);
            }
            bool limited = MiniJson.Field(root, "limited") as bool? == true;
            string key = MiniJson.Field(root, "key") as string ?? (limited ? string.Empty : OpenKey);
            scope = new FactoryScope(limited, taskIds, key);
            return true;
        }

        /// <summary>A replay shows only its task; otherwise an open scope shows all and a limited one its task ids.</summary>
        public bool Shows(FactoryBox box, string replayId)
        {
            if (!string.IsNullOrEmpty(replayId)) return box.TaskId == replayId;
            return !Limited || taskIdSet.Contains(box.TaskId);
        }

        /// <summary>Boxes, lanes and steps visible under this scope or a single-task replay.</summary>
        public FactoryPlan VisiblePlan(FactoryPlan full, string replayId)
        {
            string replay = replayId ?? string.Empty;
            var boxes = new List<FactoryBox>();
            var taskIds = new HashSet<string>();
            var laneIds = new HashSet<string>();
            foreach (FactoryBox box in full.Boxes)
            {
                if (!Shows(box, replay)) continue;
                boxes.Add(box);
                taskIds.Add(box.TaskId);
                laneIds.Add(box.LaneId);
            }
            bool narrowed = Limited || replay != string.Empty;
            var lanes = new List<FactoryLane>();
            foreach (FactoryLane lane in full.Lanes)
            {
                if (!narrowed || laneIds.Contains(lane.SessionId)) lanes.Add(lane);
            }
            var steps = new List<FactoryStep>();
            foreach (FactoryStep step in full.Steps)
            {
                if (taskIds.Contains(step.TaskId)) steps.Add(step);
            }
            return new FactoryPlan(full.Mode, full.Stations, lanes, boxes, steps);
        }
    }
}
