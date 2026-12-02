using System.Collections.Generic;
using UnityEngine;

namespace Factory.Audio
{
    /// <summary>
    /// Plays the synthesised clips through two AudioSources on the host object: one for effects, one looping the
    /// background music very quietly. Nothing is synthesised until sound is first needed.
    /// </summary>
    public sealed class UnityAudioOutput : IAudioOutput
    {
        public const float EffectsVolume = 0.5f;
        public const float MusicVolume = 0.06f;

        readonly GameObject host;
        readonly Dictionary<SoundCue, AudioClip> clips = new Dictionary<SoundCue, AudioClip>();
        AudioSource effects;
        AudioSource music;

        public UnityAudioOutput(GameObject host)
        {
            this.host = host;
        }

        internal AudioSource Effects => effects;
        internal AudioSource Music => music;

        public void PlayOnce(SoundCue cue)
        {
            EnsureSources();
            effects.PlayOneShot(ClipFor(cue));
        }

        public void SetMusic(bool playing)
        {
            if (!playing)
            {
                if (music != null)
                {
                    music.Pause();
                }
                return;
            }
            EnsureSources();
            if (music.clip == null)
            {
                music.clip = Clip("Muzak", SoundSynth.MusicLoop());
            }
            music.UnPause();
            if (!music.isPlaying)
            {
                music.Play();
            }
        }

        internal AudioClip ClipFor(SoundCue cue)
        {
            if (!clips.TryGetValue(cue, out AudioClip clip))
            {
                clip = Clip(cue.ToString(), SoundSynth.Effect(cue));
                clips[cue] = clip;
            }
            return clip;
        }

        void EnsureSources()
        {
            if (effects != null)
            {
                return;
            }
            effects = NewSource(EffectsVolume, false);
            music = NewSource(MusicVolume, true);
        }

        AudioSource NewSource(float volume, bool loop)
        {
            AudioSource source = host.AddComponent<AudioSource>();
            source.playOnAwake = false;
            source.spatialBlend = 0f;
            source.volume = volume;
            source.loop = loop;
            return source;
        }

        // WebGL cannot stream generated audio, so every clip is created whole (stream: false) and filled at once.
        static AudioClip Clip(string name, float[] samples)
        {
            AudioClip clip = AudioClip.Create(name, samples.Length, 1, SoundSynth.SampleRate, false);
            clip.SetData(samples, 0);
            return clip;
        }
    }
}
