using System.Collections.Generic;
using Factory.Data;
using NUnit.Framework;

namespace Factory.Tests
{
    /// <summary>Synthetic /api/factory payloads and model objects. JSON is written with single quotes for readability.</summary>
    internal static class TestData
    {
        public const string At = "2026-11-28T09:00:00Z";

        public static string Q(string json)
        {
            return json.Replace('\'', '"');
        }

        public static string LaneJson(string id, string project = "alpha", string name = null, string lastStatus = null, string incidents = null, string unresponsive = null)
        {
            var parts = new List<string> { "'session_id':'" + id + "'", "'project':'" + project + "'" };
            if (name != null) parts.Add("'session_name':'" + name + "'");
            if (lastStatus != null) parts.Add("'last_status':" + lastStatus);
            if (incidents != null) parts.Add("'incidents':" + incidents);
            if (unresponsive != null) parts.Add("'unresponsive':" + unresponsive);
            return "{" + string.Join(",", parts) + "}";
        }

        public static string StatusJson(string status)
        {
            return "{'status':'" + status + "','at':'" + At + "'}";
        }

        public static string BoxJson(string taskId, string laneId, string extra = null)
        {
            string tail = extra == null ? string.Empty : "," + extra;
            return "{'task_id':'" + taskId + "','title':'Title " + taskId + "','project':'alpha','session_id':'" + laneId + "'" + tail + "}";
        }

        public static string EventJson(string id, string taskId, string kind, string stage, string gate = null)
        {
            string tail = gate == null ? string.Empty : ",'gate':'" + gate + "'";
            return "{'id':'" + id + "','at':'" + At + "','task_id':'" + taskId + "','kind':'" + kind + "','stage':'" + stage + "'" + tail + "}";
        }

        public static string PayloadJson(string lanes, string boxes, string events, string mode = "demo")
        {
            return Q("{'mode':'" + mode + "','lanes':[" + lanes + "],'boxes':[" + boxes + "],'events':[" + events + "]}");
        }

        public static string ValidLanes
        {
            get { return LaneJson("s1", "alpha", "Ada", StatusJson("working")) + "," + LaneJson("s2", "beta"); }
        }

        public static string ValidBoxes
        {
            get { return BoxJson("t1", "s1") + "," + BoxJson("t2", "s1") + "," + BoxJson("t3", "s2"); }
        }

        public static readonly string[] ValidEventIds = { "e1", "e2", "e3", "e4", "e5", "e6" };

        public static string ValidEvents
        {
            get
            {
                return string.Join(",", new[]
                {
                    EventJson("e1", "t1", "enter", "investigating"),
                    EventJson("e2", "t1", "move", "implementation"),
                    EventJson("e3", "t2", "enter", "investigating"),
                    EventJson("e4", "t3", "enter", "investigating"),
                    EventJson("e5", "t3", "refuse", "investigating", "g1"),
                    EventJson("e6", "t2", "exit", "verification")
                });
            }
        }

        public static string SamplePayload()
        {
            return PayloadJson(ValidLanes, ValidBoxes, ValidEvents);
        }

        public static FactoryPlan Plan(string json)
        {
            FactoryPlanResult result = FactoryPlan.FromJson(Q(json));
            Assert.IsTrue(result.Ok, "payload was rejected: " + result.FailureKey);
            return result.Plan;
        }

        public static FactoryPlan SamplePlan()
        {
            return Plan(SamplePayload());
        }

        public static FactoryBox Box(string taskId, string laneId, bool blockResolved = false, bool reportedBlocked = false)
        {
            return new FactoryBox(taskId, "Title " + taskId, "alpha", laneId, string.Empty, blockResolved, null, reportedBlocked);
        }

        public static FactoryLane Lane(string id, string status = null, bool incident = false, bool unresponsive = false)
        {
            FactoryLastStatus last = status == null ? null : new FactoryLastStatus(status, At);
            return new FactoryLane(id, "alpha", id, last, incident, unresponsive);
        }

        public static FactoryStep Step(string taskId, string kind, string stage, string gate = null)
        {
            return new FactoryStep(taskId + "/" + kind + "/" + stage + "/" + gate, At, taskId, kind, stage, gate);
        }

        public static List<FactoryBoxState> StateAfter(IReadOnlyList<FactoryBox> boxes, params FactoryStep[] steps)
        {
            return FactoryAdvance.StateAfter(boxes, steps, steps.Length);
        }
    }
}
