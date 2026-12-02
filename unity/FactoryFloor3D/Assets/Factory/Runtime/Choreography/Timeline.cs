using System;
using System.Collections.Generic;
using UnityEngine;

namespace Factory.Choreography
{
    /// <summary>Tweens and calls sequenced on a clock the caller advances; no Unity update loop is involved.</summary>
    public sealed class Timeline
    {
        sealed class Entry
        {
            public float Start;
            public float Duration;
            public Action<float> Apply;
            public bool Done;
        }

        readonly List<Entry> entries = new List<Entry>();

        public Timeline(float length)
        {
            Length = Mathf.Max(0f, length);
        }

        public float Length { get; }
        public float Elapsed { get; private set; }
        public bool IsComplete => Elapsed >= Length;
        public int PendingCount => entries.Count;

        /// <summary>Runs apply(progress 0..1) on every tick from start until start + duration; progress 1 is delivered exactly once at the end.</summary>
        public void Add(float start, float duration, Action<float> apply)
        {
            entries.Add(new Entry { Start = start, Duration = Mathf.Max(0f, duration), Apply = apply });
        }

        /// <summary>Like <see cref="Add"/> but starting at the current elapsed time (for open-ended timelines).</summary>
        public void AddNow(float duration, Action<float> apply)
        {
            Add(Elapsed, duration, apply);
        }

        public void Call(float at, Action action)
        {
            Add(at, 0f, progress => action());
        }

        /// <summary>Advances the clock and evaluates everything that has started. A zero delta still evaluates entries due at the current time.</summary>
        public void Tick(float deltaSeconds)
        {
            Elapsed += Mathf.Max(0f, deltaSeconds);
            Evaluate();
        }

        /// <summary>Jumps to the end of the length and of every entry, running each one to progress 1 in insertion order.</summary>
        public void Finish()
        {
            float end = Length;
            foreach (Entry entry in entries)
            {
                end = Mathf.Max(end, entry.Start + entry.Duration);
            }
            Elapsed = Mathf.Max(Elapsed, end);
            Evaluate();
        }

        void Evaluate()
        {
            for (int index = 0; index < entries.Count; index++)
            {
                Entry entry = entries[index];
                if (entry.Done || Elapsed < entry.Start)
                {
                    continue;
                }
                float progress = entry.Duration <= 0f ? 1f : Mathf.Clamp01((Elapsed - entry.Start) / entry.Duration);
                entry.Apply(progress);
                entry.Done = progress >= 1f;
            }
            entries.RemoveAll(entry => entry.Done);
        }
    }
}
