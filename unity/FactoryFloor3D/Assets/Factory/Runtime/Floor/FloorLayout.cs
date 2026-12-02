using System;
using System.Collections.Generic;

namespace Factory.Floor
{
    public enum FloorTheme
    {
        Light,
        Dark
    }

    /// <summary>Which aisle beside the belt. Values are the sign of the aisle offset on the Z axis.</summary>
    public enum AisleSide
    {
        South = -1,
        North = 1
    }

    public enum BeltEnd
    {
        Start,
        End
    }

    public sealed class LaneSpec
    {
        public LaneSpec(string id, string label)
        {
            Id = id ?? string.Empty;
            Label = label ?? string.Empty;
        }

        public string Id { get; }
        public string Label { get; }
    }

    /// <summary>Input of <see cref="FloorBuilder.Build"/>: the lanes in display order and the colour theme.</summary>
    public sealed class FloorLayout
    {
        public FloorLayout(IReadOnlyList<LaneSpec> lanes, FloorTheme theme)
        {
            Lanes = lanes ?? throw new ArgumentNullException(nameof(lanes));
            Theme = theme;
        }

        public IReadOnlyList<LaneSpec> Lanes { get; }
        public FloorTheme Theme { get; }

        public static FloorTheme ParseTheme(string value)
        {
            return value == "dark" ? FloorTheme.Dark : FloorTheme.Light;
        }
    }
}
