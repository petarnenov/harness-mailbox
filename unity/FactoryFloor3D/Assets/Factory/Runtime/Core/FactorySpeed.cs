using System.Globalization;

namespace Factory.Core
{
    public static class FactorySpeed
    {
        public const float Default = 0.5f;
        private static readonly float[] Allowed = { Default, 1f, 2f, 4f };

        /// <summary>Returns one of 0.5, 1, 2, 4; anything else falls back to 0.5.</summary>
        public static float Parse(string value)
        {
            bool parsed = double.TryParse(value, NumberStyles.Float, CultureInfo.InvariantCulture, out double number);
            if (!parsed) return Default;
            foreach (float speed in Allowed)
            {
                if (number == speed) return speed;
            }
            return Default;
        }

        /// <summary>Seconds one event step takes at the given speed.</summary>
        public static float StepDuration(float speed)
        {
            return FactoryConstants.StepSeconds / (speed > 0f ? speed : Default);
        }
    }
}
