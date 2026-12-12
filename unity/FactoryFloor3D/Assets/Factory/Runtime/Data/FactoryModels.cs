using System.Collections.Generic;

namespace Factory.Data
{
    public sealed class FactoryLastStatus
    {
        public readonly string Status;
        public readonly string At;

        public FactoryLastStatus(string status, string at)
        {
            Status = status;
            At = at;
        }
    }

    public sealed class FactoryLane
    {
        public readonly string SessionId;
        public readonly string Project;
        public readonly string Name;
        public readonly FactoryLastStatus LastStatus;
        public readonly bool HasIncident;
        /// <summary>The lane has an open worker_unresponsive incident: the office owner comes to kick its worker.</summary>
        public readonly bool Unresponsive;

        public FactoryLane(string sessionId, string project, string name, FactoryLastStatus lastStatus, bool hasIncident, bool unresponsive = false)
        {
            SessionId = sessionId;
            Project = project;
            Name = name;
            LastStatus = lastStatus;
            HasIncident = hasIncident;
            Unresponsive = unresponsive;
        }
    }

    public sealed class FactoryBox
    {
        public readonly string TaskId;
        public readonly string Title;
        public readonly string Project;
        public readonly string LaneId;
        public readonly string Stage;
        public readonly bool BlockResolved;
        /// <summary>True when the lane's newest status report is blocked and names this box's task.</summary>
        public readonly bool ReportedBlocked;
        /// <summary>The ticket keys the task record names, sorted; empty when it names none.</summary>
        public readonly IReadOnlyList<string> IssueKeys;

        public FactoryBox(string taskId, string title, string project, string laneId, string stage, bool blockResolved)
            : this(taskId, title, project, laneId, stage, blockResolved, new string[0])
        {
        }

        public FactoryBox(string taskId, string title, string project, string laneId, string stage, bool blockResolved, IReadOnlyList<string> issueKeys)
            : this(taskId, title, project, laneId, stage, blockResolved, issueKeys, false)
        {
        }

        public FactoryBox(string taskId, string title, string project, string laneId, string stage, bool blockResolved, IReadOnlyList<string> issueKeys, bool reportedBlocked)
        {
            ReportedBlocked = reportedBlocked;
            IssueKeys = issueKeys ?? new string[0];
            TaskId = taskId;
            Title = title;
            Project = project;
            LaneId = laneId;
            Stage = stage;
            BlockResolved = blockResolved;
        }
    }

    public sealed class FactoryStep
    {
        public readonly string Id;
        public readonly string At;
        public readonly string TaskId;
        public readonly string Kind;
        public readonly string Stage;
        /// <summary>g1, g2 or report for a refusal; null for every other kind.</summary>
        public readonly string Gate;

        public FactoryStep(string id, string at, string taskId, string kind, string stage, string gate)
        {
            Id = id;
            At = at;
            TaskId = taskId;
            Kind = kind;
            Stage = stage;
            Gate = gate;
        }
    }

    /// <summary>Immutable per-task position on the floor. Station and Slot are null while the task is off the belts.</summary>
    public sealed class FactoryBoxState
    {
        public readonly string TaskId;
        public readonly string LaneId;
        public readonly int? Station;
        public readonly int? Slot;
        public readonly bool Gone;

        public FactoryBoxState(string taskId, string laneId, int? station, int? slot, bool gone)
        {
            TaskId = taskId;
            LaneId = laneId;
            Station = station;
            Slot = slot;
            Gone = gone;
        }
    }

    public sealed class FactoryPlanResult
    {
        public readonly FactoryPlan Plan;
        public readonly string FailureKey;
        public bool Ok => Plan != null;

        private FactoryPlanResult(FactoryPlan plan, string failureKey)
        {
            Plan = plan;
            FailureKey = failureKey;
        }

        public static FactoryPlanResult Success(FactoryPlan plan) => new FactoryPlanResult(plan, null);

        public static FactoryPlanResult Failure(string failureKey) => new FactoryPlanResult(null, failureKey);
    }
}
