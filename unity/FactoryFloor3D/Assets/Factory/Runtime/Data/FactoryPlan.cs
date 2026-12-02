using System.Collections.Generic;

namespace Factory.Data
{
    public sealed class FactoryPlan
    {
        public readonly string Mode;
        public readonly IReadOnlyList<string> Stations;
        public readonly IReadOnlyList<FactoryLane> Lanes;
        public readonly IReadOnlyList<FactoryBox> Boxes;
        public readonly IReadOnlyList<FactoryStep> Steps;

        public FactoryPlan(string mode, IReadOnlyList<string> stations, IReadOnlyList<FactoryLane> lanes,
            IReadOnlyList<FactoryBox> boxes, IReadOnlyList<FactoryStep> steps)
        {
            Mode = mode;
            Stations = stations;
            Lanes = lanes;
            Boxes = boxes;
            Steps = steps;
        }

        /// <summary>Parses and validates a /api/factory body, or returns a fixed failure key.</summary>
        public static FactoryPlanResult FromJson(string json) => FactoryPlanParser.FromJson(json);
    }
}
