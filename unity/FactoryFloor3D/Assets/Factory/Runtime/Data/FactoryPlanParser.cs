using System;
using System.Collections.Generic;
using Factory.Core;

namespace Factory.Data
{
    /// <summary>Validating port of factoryPlan and its helpers (static/factory.js).</summary>
    public static class FactoryPlanParser
    {
        public static FactoryPlanResult FromJson(string json)
        {
            bool parsed = MiniJson.TryParse(json, out object root);
            if (!parsed || !(root is Dictionary<string, object>)) return FactoryPlanResult.Failure(FactoryStatusKeys.Invalid);
            return FactoryPlanResult.Success(FromRoot(root));
        }

        private static FactoryPlan FromRoot(object root)
        {
            List<FactoryLane> lanes = UniqueBy(Collect(MiniJson.Field(root, "lanes"), ParseLane), lane => lane.SessionId);
            var laneIds = new HashSet<string>(Select(lanes, lane => lane.SessionId));
            List<FactoryBox> boxes = UniqueBy(Collect(MiniJson.Field(root, "boxes"), item => ParseBox(item, laneIds)), box => box.TaskId);
            var taskIds = new HashSet<string>(Select(boxes, box => box.TaskId));
            List<FactoryStep> candidates = UniqueBy(Collect(MiniJson.Field(root, "events"), item => ParseStep(item, taskIds)), step => step.Id);
            List<FactoryStep> steps = FactoryAdvance.ConsistentSteps(candidates, boxes);
            return new FactoryPlan(MiniJson.Text(MiniJson.Field(root, "mode")) ?? string.Empty, FactoryConstants.Stations, lanes, boxes, steps);
        }

        public static FactoryLane ParseLane(object item)
        {
            if (!(item is Dictionary<string, object>)) return null;
            string sessionId = MiniJson.Text(MiniJson.Field(item, "session_id"));
            string project = MiniJson.Text(MiniJson.Field(item, "project"));
            if (sessionId == null || project == null) return null;
            string name = MiniJson.Text(MiniJson.Field(item, "session_name")) ?? sessionId;
            bool hasIncident = MiniJson.Field(item, "incidents") is List<object> incidents && incidents.Count > 0;
            bool unresponsive = MiniJson.Field(item, "unresponsive") as bool? == true;
            return new FactoryLane(sessionId, project, name, ParseLastStatus(MiniJson.Field(item, "last_status")), hasIncident, unresponsive);
        }

        public static FactoryLastStatus ParseLastStatus(object value)
        {
            if (!(value is Dictionary<string, object>)) return null;
            string status = MiniJson.Field(value, "status") as string;
            string at = MiniJson.Text(MiniJson.Field(value, "at"));
            bool known = status != null && ContainsOrdinal(FactoryConstants.LastStatuses, status);
            return known && at != null ? new FactoryLastStatus(status, at) : null;
        }

        public static FactoryBox ParseBox(object item, ISet<string> laneIds)
        {
            if (!(item is Dictionary<string, object>)) return null;
            string taskId = MiniJson.Text(MiniJson.Field(item, "task_id"));
            string title = MiniJson.Text(MiniJson.Field(item, "title"));
            string project = MiniJson.Text(MiniJson.Field(item, "project"));
            string laneId = MiniJson.Text(MiniJson.Field(item, "session_id"));
            if (taskId == null || title == null || project == null || laneId == null || !laneIds.Contains(laneId)) return null;
            string stage = MiniJson.Text(MiniJson.Field(item, "stage")) ?? string.Empty;
            bool blockResolved = MiniJson.Field(item, "block_resolved") as bool? == true;
            bool reportedBlocked = MiniJson.Field(item, "reported_blocked") as bool? == true;
            return new FactoryBox(taskId, title, project, laneId, stage, blockResolved, ParseIssueKeys(MiniJson.Field(item, "issue_keys")), reportedBlocked);
        }

        /// <summary>The string items of the issue_keys list; a missing or wrong-typed field gives no keys.</summary>
        private static List<string> ParseIssueKeys(object value)
        {
            var keys = new List<string>();
            foreach (object item in MiniJson.List(value))
            {
                if (item is string key && key.Length > 0)
                {
                    keys.Add(key);
                }
            }
            return keys;
        }

        public static FactoryStep ParseStep(object item, ISet<string> taskIds)
        {
            if (!(item is Dictionary<string, object>)) return null;
            string id = MiniJson.Text(MiniJson.Field(item, "id"));
            string at = MiniJson.Text(MiniJson.Field(item, "at"));
            string taskId = MiniJson.Text(MiniJson.Field(item, "task_id"));
            string kind = MiniJson.Field(item, "kind") as string;
            string stage = MiniJson.Field(item, "stage") as string;
            if (id == null || at == null || taskId == null || !taskIds.Contains(taskId)) return null;
            if (kind == null || !ContainsOrdinal(FactoryConstants.Kinds, kind)) return null;
            if (stage == null || !ContainsOrdinal(FactoryConstants.Stations, stage)) return null;
            string gate = kind == FactoryConstants.KindRefuse ? MiniJson.Field(item, "gate") as string : null;
            if (kind == FactoryConstants.KindRefuse && (gate == null || !ContainsOrdinal(FactoryConstants.Gates, gate))) return null;
            return new FactoryStep(id, at, taskId, kind, stage, gate);
        }

        private static List<T> Collect<T>(object list, Func<object, T> parse) where T : class
        {
            var result = new List<T>();
            foreach (object item in MiniJson.List(list))
            {
                T parsed = parse(item);
                if (parsed != null) result.Add(parsed);
            }
            return result;
        }

        private static List<T> UniqueBy<T>(List<T> items, Func<T, string> keyOf)
        {
            var seen = new HashSet<string>();
            var result = new List<T>();
            foreach (T item in items)
            {
                if (seen.Add(keyOf(item))) result.Add(item);
            }
            return result;
        }

        private static List<string> Select<T>(List<T> items, Func<T, string> project)
        {
            var result = new List<string>(items.Count);
            foreach (T item in items) result.Add(project(item));
            return result;
        }

        private static bool ContainsOrdinal(IReadOnlyList<string> values, string candidate)
        {
            foreach (string value in values)
            {
                if (string.Equals(value, candidate, StringComparison.Ordinal)) return true;
            }
            return false;
        }
    }
}
