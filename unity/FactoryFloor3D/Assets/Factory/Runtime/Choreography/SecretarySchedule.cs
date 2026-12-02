using System;
using UnityEngine;

namespace Factory.Choreography
{
    /// <summary>When the secretary drops by next: after a random wait between MinSeconds and MaxSeconds of real time.</summary>
    internal sealed class SecretarySchedule
    {
        public const float MinSeconds = 180f;
        public const float MaxSeconds = 480f;

        readonly Func<float> random01;

        /// <param name="random01">A source of random numbers in [0, 1]; the wait is drawn from it.</param>
        public SecretarySchedule(Func<float> random01)
        {
            this.random01 = random01;
            Draw();
        }

        /// <summary>Real seconds until the next visit is due.</summary>
        public float SecondsLeft { get; private set; }

        public void Advance(float seconds)
        {
            if (seconds > 0f)
            {
                SecondsLeft -= seconds;
            }
        }

        /// <summary>Whether a visit is due now; when it is, the wait for the one after is drawn.</summary>
        public bool TakeDue()
        {
            if (SecondsLeft > 0f)
            {
                return false;
            }
            Draw();
            return true;
        }

        void Draw()
        {
            SecondsLeft = Mathf.Lerp(MinSeconds, MaxSeconds, Mathf.Clamp01(random01()));
        }
    }
}
