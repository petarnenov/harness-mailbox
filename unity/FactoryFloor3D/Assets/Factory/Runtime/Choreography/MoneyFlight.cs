using UnityEngine;

namespace Factory.Choreography
{
    /// <summary>Pure paths of the money quads that fly out of or into the money box.</summary>
    public static class MoneyFlight
    {
        public const int Count = 6;
        public const float ArcHeight = 0.5f;
        const float FlightShare = 0.45f;
        const float GoldenAngle = 2.39996f;

        /// <summary>The flight window of one quad inside the burst window; later quads start later and all end with the burst.</summary>
        public static TimeWindow Schedule(TimeWindow burst, int index)
        {
            float flight = burst.Duration * FlightShare;
            float stagger = (burst.Duration - flight) / (Count - 1);
            float start = burst.Start + Mathf.Clamp(index, 0, Count - 1) * stagger;
            return new TimeWindow(start, start + flight);
        }

        /// <summary>The resting point of a quad outside the money box.</summary>
        public static Vector3 Scatter(Vector3 moneyBox, int index)
        {
            float angle = index * GoldenAngle;
            return moneyBox + new Vector3(Mathf.Cos(angle) * 0.8f, 0.6f + 0.06f * index, Mathf.Sin(angle) * 0.8f);
        }

        public static Vector3 Position(Vector3 from, Vector3 to, float progress)
        {
            float clamped = Mathf.Clamp01(progress);
            return Vector3.Lerp(from, to, clamped) + Vector3.up * (ArcHeight * Mathf.Sin(Mathf.PI * clamped));
        }
    }
}
