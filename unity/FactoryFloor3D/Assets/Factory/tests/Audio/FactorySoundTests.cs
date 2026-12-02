using Factory.Audio;
using NUnit.Framework;
using UnityEngine;

namespace Factory.Tests.Audio
{
    /// <summary>Sound is heard only while the page has it on and the view runs.</summary>
    public sealed class FactorySoundTests
    {
        [Test]
        public void MusicPlaysOnlyWhenOnAndRunning()
        {
            var output = new RecordingAudioOutput();
            var sound = new FactorySound(output);

            sound.SetRunning(true);
            Assert.IsFalse(sound.Audible, "sound starts off");
            Assert.IsFalse(output.MusicPlaying);

            sound.SetOn(true);
            Assert.IsTrue(sound.Audible);
            Assert.IsTrue(output.MusicPlaying, "on and running");

            sound.SetRunning(false);
            Assert.IsFalse(output.MusicPlaying, "paused or hidden");

            sound.SetRunning(true);
            sound.SetOn(false);
            Assert.IsFalse(output.MusicPlaying, "switched off");
        }

        [Test]
        public void EffectsReachTheOutputOnlyWhileAudible()
        {
            var output = new RecordingAudioOutput();
            var sound = new FactorySound(output);

            sound.Play(SoundCue.Kick);
            sound.SetOn(true);
            sound.Play(SoundCue.Door);
            sound.SetRunning(true);
            sound.Play(SoundCue.Yelp);

            CollectionAssert.AreEqual(new[] { SoundCue.Yelp }, output.Played);
        }

        [Test]
        public void NoSoundSwallowsEveryCue()
        {
            Assert.DoesNotThrow(() => NoSound.Instance.Play(SoundCue.Cheer));
        }
    }

    /// <summary>The Unity output plays the synthesised clips through two sources and synthesises nothing before it must.</summary>
    public sealed class UnityAudioOutputTests
    {
        GameObject host;

        [SetUp]
        public void CreateHost()
        {
            host = new GameObject("SoundHost");
        }

        [TearDown]
        public void DestroyHost()
        {
            Object.DestroyImmediate(host);
        }

        [Test]
        public void NothingIsBuiltWhileTheMusicStaysOff()
        {
            var output = new UnityAudioOutput(host);

            output.SetMusic(false);

            Assert.IsNull(output.Music);
            Assert.IsNull(host.GetComponent<AudioSource>());
        }

        [Test]
        public void AnEffectIsPlayedFromItsCachedClipAtEffectsVolume()
        {
            var output = new UnityAudioOutput(host);

            output.PlayOnce(SoundCue.Kick);

            AudioClip clip = output.ClipFor(SoundCue.Kick);
            Assert.AreSame(clip, output.ClipFor(SoundCue.Kick), "made once");
            Assert.AreEqual(SoundSynth.Effect(SoundCue.Kick).Length, clip.samples);
            Assert.AreEqual(SoundSynth.SampleRate, clip.frequency);
            Assert.AreEqual(1, clip.channels);
            Assert.AreEqual(UnityAudioOutput.EffectsVolume, output.Effects.volume, 1e-4f);
            Assert.IsFalse(output.Effects.loop);
            Assert.IsFalse(output.Effects.playOnAwake);
        }

        [Test]
        public void TheMusicLoopsQuietlyAndIsMadeOnce()
        {
            var output = new UnityAudioOutput(host);

            output.SetMusic(true);
            AudioClip loop = output.Music.clip;
            output.SetMusic(false);
            output.SetMusic(true);

            Assert.IsNotNull(loop);
            Assert.AreSame(loop, output.Music.clip);
            Assert.AreEqual(SoundSynth.MusicLoop().Length, loop.samples);
            Assert.IsTrue(output.Music.loop);
            Assert.AreEqual(UnityAudioOutput.MusicVolume, output.Music.volume, 1e-4f);
            Assert.AreEqual(0f, output.Music.spatialBlend);
            Assert.AreEqual(2, host.GetComponents<AudioSource>().Length, "one source for effects, one for music");
        }
    }
}
