namespace Factory.Audio
{
    /// <summary>The moments of the animation that make a sound.</summary>
    public enum SoundCue
    {
        BoxEnter,
        BoxMove,
        Alarm,
        CarArrive,
        CarLeave,
        Cheer,
        Door,
        Kick,
        Yelp,
        Oil
    }

    /// <summary>Where the animation sends its sound cues.</summary>
    public interface ISoundSink
    {
        void Play(SoundCue cue);
    }

    /// <summary>The sink of a scene nobody listens to.</summary>
    public sealed class NoSound : ISoundSink
    {
        public static readonly NoSound Instance = new NoSound();

        NoSound()
        {
        }

        public void Play(SoundCue cue)
        {
        }
    }
}
