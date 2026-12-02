using System;
using System.Linq;
using Factory.Audio;
using NUnit.Framework;

namespace Factory.Tests.Audio
{
    /// <summary>Every sound is made in code: short effects for the events and a quiet store-style music loop.</summary>
    public sealed class SoundSynthTests
    {
        const float EdgeLimit = 0.05f;

        static float Loudest(float[] samples)
        {
            return samples.Max(sample => Math.Abs(sample));
        }

        [Test]
        public void EveryCueIsAShortNonSilentClipThatStartsAndEndsQuietly()
        {
            foreach (SoundCue cue in Enum.GetValues(typeof(SoundCue)))
            {
                float[] samples = SoundSynth.Effect(cue);
                float seconds = samples.Length / (float)SoundSynth.SampleRate;

                Assert.That(seconds, Is.InRange(0.1f, 1.5f), cue + " is short");
                float peak = cue == SoundCue.Door ? SoundSynth.Peak * SoundSynth.DoorLoudness : SoundSynth.Peak;
                Assert.AreEqual(peak, Loudest(samples), 1e-3f, cue + " is normalised");
                Assert.Less(Math.Abs(samples[0]), EdgeLimit, cue + " starts without a click");
                Assert.Less(Math.Abs(samples[samples.Length - 1]), EdgeLimit, cue + " ends without a click");
            }
        }

        [Test]
        public void TheDoorIsHalfAsLoudAsTheOtherEffects()
        {
            Assert.AreEqual(0.5f, SoundSynth.DoorLoudness);
            Assert.AreEqual(Loudest(SoundSynth.Effect(SoundCue.Kick)) / 2f, Loudest(SoundSynth.Effect(SoundCue.Door)), 1e-3f);
        }

        [Test]
        public void TheCuesSoundDifferent()
        {
            var clips = Enum.GetValues(typeof(SoundCue)).Cast<SoundCue>().Select(SoundSynth.Effect).ToList();

            for (int first = 0; first < clips.Count; first++)
            {
                for (int second = first + 1; second < clips.Count; second++)
                {
                    Assert.IsFalse(clips[first].SequenceEqual(clips[second]), "cues " + first + " and " + second);
                }
            }
        }

        [Test]
        public void TheMusicLoopIsWholeBarsSeamlessAndDeterministic()
        {
            float[] loop = SoundSynth.MusicLoop();

            Assert.AreEqual((int)(SoundSynth.LoopSeconds * SoundSynth.SampleRate), loop.Length);
            Assert.AreEqual(SoundSynth.Bars * 4 * 60f / SoundSynth.Bpm, SoundSynth.LoopSeconds, 1e-4f);
            Assert.Less(Math.Abs(loop[0]), EdgeLimit);
            Assert.Less(Math.Abs(loop[loop.Length - 1]), EdgeLimit);
            Assert.AreEqual(SoundSynth.Peak, Loudest(loop), 1e-3f);
            CollectionAssert.AreEqual(loop, SoundSynth.MusicLoop(), "the same loop every time");
        }

        [Test]
        public void TheMusicIsKeptVeryQuietUnderTheEffects()
        {
            Assert.LessOrEqual(UnityAudioOutput.MusicVolume, 0.1f);
            Assert.Less(UnityAudioOutput.MusicVolume, UnityAudioOutput.EffectsVolume);
        }

        [TestCase(69, 440f)]
        [TestCase(81, 880f)]
        [TestCase(60, 261.63f)]
        public void NotesAreTunedToA440(int note, float hertz)
        {
            Assert.AreEqual(hertz, SoundSynth.Frequency(note), 0.01f);
        }
    }
}
