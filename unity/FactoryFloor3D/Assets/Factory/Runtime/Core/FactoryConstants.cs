using System.Collections.Generic;

namespace Factory.Core
{
    /// <summary>Fixed vocabulary shared with the dashboard contract (static/factory.js).</summary>
    public static class FactoryConstants
    {
        public const string ModeLive = "live";
        public const string ModeDemo = "demo";
        public const string ThemeLight = "light";
        public const string ThemeDark = "dark";
        public const string TaskComplete = "complete";
        public const string GateOne = "g1";
        public const string GateTwo = "g2";
        public const string GateReport = "report";
        public const string KindEnter = "enter";
        public const string KindMove = "move";
        public const string KindRefuse = "refuse";
        public const string KindExit = "exit";
        public const string StatusIdle = "idle";
        public const float StepSeconds = 1f;
        public const int SlotsPerBelt = 6;

        public static readonly IReadOnlyList<string> Stations = new[] { "investigating", "implementation", "review", "verification" };
        public static readonly IReadOnlyList<string> Kinds = new[] { KindEnter, KindMove, KindRefuse, KindExit };
        public static readonly IReadOnlyList<string> Gates = new[] { GateOne, GateTwo, GateReport };
        public static readonly IReadOnlyList<string> LastStatuses = new[] { "working", StatusIdle, "waiting", "blocked" };
    }

    /// <summary>Fixed status keys reported to the host; never raw error text.</summary>
    public static class FactoryStatusKeys
    {
        public const string Ok = "factory.ok";
        public const string Unavailable = "factory.unavailable";
        public const string Invalid = "factory.invalid";
    }
}
