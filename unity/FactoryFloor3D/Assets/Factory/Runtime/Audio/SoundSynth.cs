using System;

namespace Factory.Audio
{
    /// <summary>
    /// Synthesises every sound of the factory as mono samples, so the page loads no audio files: short effects for the
    /// animation's events and a calm store-style loop (soft electric piano on I-vi-IV-V, bass, brushes and a little
    /// melody) that keeps the workers busy. The same input always gives the same samples.
    /// </summary>
    public static class SoundSynth
    {
        public const int SampleRate = 22050;
        public const float Peak = 0.9f;
        public const float Bpm = 100f;
        public const int Bars = 8;
        public const float EdgeFadeSeconds = 0.01f;
        /// <summary>The sliding door hisses at half the loudness of the other effects.</summary>
        public const float DoorLoudness = 0.5f;

        const float TwoPi = 2f * (float)Math.PI;
        const int Seed = 1717;

        static readonly int[][] Chords =
        {
            new[] { 60, 64, 67 },
            new[] { 57, 60, 64 },
            new[] { 53, 57, 60 },
            new[] { 55, 59, 62 }
        };
        static readonly int[] Melody = { 72, 74, 76, 79, 76, 74, 72, 69, 72, 74, 76, 74, 72, 69, 67, 69 };

        public static float BeatSeconds => 60f / Bpm;
        public static float LoopSeconds => Bars * 4f * BeatSeconds;

        public static float[] Effect(SoundCue cue)
        {
            switch (cue)
            {
                case SoundCue.BoxEnter: return Finish(Clunk());
                case SoundCue.BoxMove: return Finish(Whirr());
                case SoundCue.Alarm: return Finish(Buzzer());
                case SoundCue.CarArrive: return Finish(Engine(70f, 110f, true));
                case SoundCue.CarLeave: return Finish(Engine(110f, 70f, false));
                case SoundCue.Cheer: return Finish(Arpeggio());
                case SoundCue.Door: return Scaled(Finish(Swish()), DoorLoudness);
                case SoundCue.Kick: return Finish(Thud());
                case SoundCue.Yelp: return Finish(Ouch());
                default: return Finish(Squirt());
            }
        }

        public static float[] MusicLoop()
        {
            var samples = new float[Samples(LoopSeconds)];
            var noise = new Random(Seed);
            float bar = 4f * BeatSeconds;
            for (int index = 0; index < Bars; index++)
            {
                float start = index * bar;
                int[] chord = Chords[index / 2 % Chords.Length];
                AddPianoChord(samples, start, chord, bar * 0.5f);
                AddPianoChord(samples, start + bar * 0.5f, chord, bar * 0.5f);
                AddBass(samples, start, chord[0] - 24, bar);
                AddBrushes(samples, start, bar, noise);
            }
            AddMelody(samples);
            return Finish(samples);
        }

        public static float Frequency(int midiNote)
        {
            return 440f * (float)Math.Pow(2.0, (midiNote - 69) / 12.0);
        }

        // ---- music parts ----

        static void AddPianoChord(float[] samples, float start, int[] chord, float seconds)
        {
            foreach (int note in chord)
            {
                AddPianoNote(samples, start, Frequency(note), seconds, 0.12f);
            }
        }

        static void AddPianoNote(float[] samples, float start, float frequency, float seconds, float level)
        {
            int from = Samples(start);
            int count = Math.Min(Samples(seconds), samples.Length - from);
            for (int index = 0; index < count; index++)
            {
                float time = index / (float)SampleRate;
                float envelope = Attack(time, 0.01f) * (float)Math.Exp(-2.5f * time);
                float tremolo = 1f + 0.15f * (float)Math.Sin(TwoPi * 5f * time);
                float tone = Sine(frequency, time) + 0.3f * Sine(2f * frequency, time) + 0.1f * Sine(3f * frequency, time);
                samples[from + index] += level * envelope * tremolo * tone;
            }
        }

        static void AddBass(float[] samples, float start, int note, float bar)
        {
            float frequency = Frequency(note);
            AddTone(samples, start, frequency, BeatSeconds * 1.5f, 0.22f, 3f);
            AddTone(samples, start + 2f * BeatSeconds, frequency * 1.5f, BeatSeconds * 1.5f, 0.18f, 3f);
        }

        static void AddBrushes(float[] samples, float start, float bar, Random noise)
        {
            float step = BeatSeconds * 0.5f;
            for (int index = 0; index < 8; index++)
            {
                float level = index % 2 == 0 ? 0.03f : 0.05f;
                AddNoise(samples, start + index * step, 0.09f, level, 30f, noise);
            }
        }

        static void AddMelody(float[] samples)
        {
            float step = LoopSeconds / Melody.Length;
            for (int index = 0; index < Melody.Length; index++)
            {
                AddPianoNote(samples, index * step + BeatSeconds, Frequency(Melody[index]), step, 0.07f);
            }
        }

        // ---- effects ----

        static float[] Clunk()
        {
            var samples = new float[Samples(0.25f)];
            AddTone(samples, 0f, 120f, 0.25f, 0.8f, 18f);
            AddNoise(samples, 0f, 0.03f, 0.3f, 80f, new Random(Seed));
            return samples;
        }

        static float[] Whirr()
        {
            var samples = new float[Samples(0.6f)];
            var noise = new Random(Seed);
            for (int index = 0; index < samples.Length; index++)
            {
                float time = index / (float)SampleRate;
                float shape = (float)Math.Sin(Math.PI * time / 0.6f);
                samples[index] = shape * (0.3f * Sine(60f, time) + 0.15f * Sine(180f, time) + 0.08f * Noise(noise));
            }
            return samples;
        }

        static float[] Buzzer()
        {
            var samples = new float[Samples(0.6f)];
            for (int index = 0; index < samples.Length; index++)
            {
                float time = index / (float)SampleRate;
                float frequency = (int)(time / 0.15f) % 2 == 0 ? 440f : 330f;
                samples[index] = 0.35f * Math.Sign(Sine(frequency, time)) * Attack(time, 0.005f);
            }
            return samples;
        }

        static float[] Engine(float fromHz, float toHz, bool arriving)
        {
            const float seconds = 1.2f;
            var samples = new float[Samples(seconds)];
            float phase = 0f;
            for (int index = 0; index < samples.Length; index++)
            {
                float progress = index / (float)samples.Length;
                float frequency = fromHz + (toHz - fromHz) * progress;
                phase = (phase + frequency / SampleRate) % 1f;
                float level = arriving ? progress : 1f - progress;
                samples[index] = 0.4f * level * (2f * phase - 1f);
            }
            return samples;
        }

        static float[] Arpeggio()
        {
            var samples = new float[Samples(0.9f)];
            int[] notes = { 72, 76, 79, 84 };
            for (int index = 0; index < notes.Length; index++)
            {
                AddTone(samples, index * 0.12f, Frequency(notes[index]), 0.5f, 0.35f, 5f);
            }
            return samples;
        }

        static float[] Swish()
        {
            var samples = new float[Samples(0.4f)];
            AddNoise(samples, 0f, 0.4f, 0.25f, 0f, new Random(Seed));
            for (int index = 0; index < samples.Length; index++)
            {
                samples[index] *= (float)Math.Sin(Math.PI * index / samples.Length);
            }
            return samples;
        }

        static float[] Thud()
        {
            var samples = new float[Samples(0.25f)];
            for (int index = 0; index < samples.Length; index++)
            {
                float time = index / (float)SampleRate;
                float frequency = 90f * (float)Math.Exp(-6f * time) + 40f;
                samples[index] = 0.9f * (float)Math.Exp(-14f * time) * Sine(frequency, time);
            }
            AddNoise(samples, 0f, 0.02f, 0.5f, 120f, new Random(Seed));
            return samples;
        }

        static float[] Ouch()
        {
            var samples = new float[Samples(0.35f)];
            for (int index = 0; index < samples.Length; index++)
            {
                float time = index / (float)SampleRate;
                float progress = index / (float)samples.Length;
                float frequency = 900f - 450f * progress + 25f * Sine(12f, time);
                samples[index] = 0.4f * (float)Math.Sin(Math.PI * progress) * Sine(frequency, time);
            }
            return samples;
        }

        static float[] Squirt()
        {
            var samples = new float[Samples(0.3f)];
            var noise = new Random(Seed);
            AddNoise(samples, 0f, 0.08f, 0.35f, 25f, noise);
            AddNoise(samples, 0.14f, 0.08f, 0.35f, 25f, noise);
            for (int index = samples.Length - 1; index > 0; index--)
            {
                samples[index] -= samples[index - 1];
            }
            return samples;
        }

        // ---- building blocks ----

        static void AddTone(float[] samples, float start, float frequency, float seconds, float level, float decay)
        {
            int from = Samples(start);
            int count = Math.Min(Samples(seconds), samples.Length - from);
            for (int index = 0; index < count; index++)
            {
                float time = index / (float)SampleRate;
                samples[from + index] += level * Attack(time, 0.005f) * (float)Math.Exp(-decay * time) * Sine(frequency, time);
            }
        }

        static void AddNoise(float[] samples, float start, float seconds, float level, float decay, Random noise)
        {
            int from = Samples(start);
            int count = Math.Min(Samples(seconds), samples.Length - from);
            for (int index = 0; index < count; index++)
            {
                float time = index / (float)SampleRate;
                samples[from + index] += level * (float)Math.Exp(-decay * time) * Noise(noise);
            }
        }

        static float[] Finish(float[] samples)
        {
            FadeEdges(samples);
            Normalize(samples);
            return samples;
        }

        static float[] Scaled(float[] samples, float gain)
        {
            for (int index = 0; index < samples.Length; index++)
            {
                samples[index] *= gain;
            }
            return samples;
        }

        static void Normalize(float[] samples)
        {
            float loudest = 0f;
            foreach (float sample in samples)
            {
                loudest = Math.Max(loudest, Math.Abs(sample));
            }
            if (loudest <= 0f)
            {
                return;
            }
            float gain = Peak / loudest;
            for (int index = 0; index < samples.Length; index++)
            {
                samples[index] *= gain;
            }
        }

        static void FadeEdges(float[] samples)
        {
            int fade = Math.Min(Samples(EdgeFadeSeconds), samples.Length / 2);
            for (int index = 0; index < fade; index++)
            {
                float gain = index / (float)fade;
                samples[index] *= gain;
                samples[samples.Length - 1 - index] *= gain;
            }
        }

        static int Samples(float seconds)
        {
            return (int)(seconds * SampleRate);
        }

        static float Sine(float frequency, float time)
        {
            return (float)Math.Sin(TwoPi * frequency * time);
        }

        static float Attack(float time, float seconds)
        {
            return Math.Min(1f, time / seconds);
        }

        static float Noise(Random noise)
        {
            return (float)(noise.NextDouble() * 2.0 - 1.0);
        }
    }
}
