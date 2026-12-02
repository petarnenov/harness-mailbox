namespace Factory.Audio
{
    /// <summary>What actually makes the noise; tests replace the Unity-backed one.</summary>
    public interface IAudioOutput
    {
        void PlayOnce(SoundCue cue);
        void SetMusic(bool playing);
    }

    /// <summary>
    /// The factory's sound switch: effects and the background music are heard only while the page has sound on and
    /// the view is running (shown and not paused).
    /// </summary>
    public sealed class FactorySound : ISoundSink
    {
        readonly IAudioOutput output;
        bool on;
        bool running;

        public FactorySound(IAudioOutput output)
        {
            this.output = output;
        }

        public bool Audible => on && running;

        public void SetOn(bool value)
        {
            on = value;
            output.SetMusic(Audible);
        }

        public void SetRunning(bool value)
        {
            running = value;
            output.SetMusic(Audible);
        }

        public void Play(SoundCue cue)
        {
            if (Audible)
            {
                output.PlayOnce(cue);
            }
        }
    }
}
