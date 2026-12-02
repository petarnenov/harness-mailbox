using System.Collections.Generic;
using System.Linq;
using Factory.Core;
using Factory.Data;

namespace Factory.Choreography
{
    /// <summary>The fixed status keys reported to the host.</summary>
    public static class ChoreoStatus
    {
        public const string Ok = FactoryStatusKeys.Ok;
        public const string Loading = "factory.loading";
        public const string Unavailable = FactoryStatusKeys.Unavailable;
        public const string Invalid = FactoryStatusKeys.Invalid;
        public const string Empty = "factory.empty";
        public const string Replaying = "factory.replaying";
    }

    /// <summary>Which tasks can be replayed and listed for the host (static/factory.js factoryReplayOptions).</summary>
    public static class ReplayRules
    {
        public static bool IsAvailable(FactoryPlan full, FactoryScope scope, string taskId)
        {
            if (string.IsNullOrEmpty(taskId))
            {
                return false;
            }
            return full.Boxes.Any(box => box.TaskId == taskId && scope.Shows(box, string.Empty));
        }

        /// <summary>Visible tasks, most recently active first.</summary>
        public static List<FactoryTaskRef> Tasks(FactoryPlan full, FactoryScope scope)
        {
            return full.Boxes
                .Where(box => scope.Shows(box, string.Empty))
                .OrderByDescending(box => LastStepIndex(full, box.TaskId))
                .Select(box => new FactoryTaskRef(box.TaskId, box.Title))
                .ToList();
        }

        public static int LastStepIndex(FactoryPlan plan, string taskId)
        {
            for (int index = plan.Steps.Count - 1; index >= 0; index--)
            {
                if (plan.Steps[index].TaskId == taskId)
                {
                    return index;
                }
            }
            return -1;
        }

        public static string StatusKey(bool replaying)
        {
            return replaying ? ChoreoStatus.Replaying : ChoreoStatus.Ok;
        }
    }
}
