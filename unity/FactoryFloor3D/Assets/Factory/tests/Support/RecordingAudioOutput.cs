using System.Collections.Generic;
using Factory.Audio;

namespace Factory.Tests
{
    /// <summary>An audio output that only remembers what it was asked to play.</summary>
    public sealed class RecordingAudioOutput : IAudioOutput
    {
        public List<SoundCue> Played { get; } = new List<SoundCue>();
        public List<bool> Music { get; } = new List<bool>();
        public bool MusicPlaying => Music.Count > 0 && Music[Music.Count - 1];

        public void PlayOnce(SoundCue cue)
        {
            Played.Add(cue);
        }

        public void SetMusic(bool playing)
        {
            Music.Add(playing);
        }
    }
}
