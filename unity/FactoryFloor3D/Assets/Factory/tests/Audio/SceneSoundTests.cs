using System.Linq;
using Factory.Audio;
using Factory.Choreography;
using Factory.Robots;
using Factory.Tests.Choreography;
using NUnit.Framework;

namespace Factory.Tests.Audio
{
    /// <summary>The animation's events make their sounds, and the page's sound switch and the view's clock silence them.</summary>
    public sealed class SceneSoundTests
    {
        const float FrameSeconds = 0.05f;

        DirectorHarness harness;
        RecordingAudioOutput output;

        [TearDown]
        public void DestroyDirector()
        {
            if (harness != null)
            {
                harness.Dispose();
                harness = null;
            }
        }

        static string Lanes => TestData.LaneJson("s1", "alpha", "Ada", TestData.StatusJson("working"), "[]", "false");

        static string Payload(params string[] events)
        {
            return TestData.PayloadJson(Lanes, TestData.BoxJson("t1", "s1"), string.Join(",", events));
        }

        static string Climb => TestData.EventJson("e1", "t1", "enter", "investigating") + "," + TestData.EventJson("e2", "t1", "move", "implementation");

        void Start(string payload, bool soundOn)
        {
            harness = new DirectorHarness();
            harness.Bridge.SetSpeed("4");
            output = new RecordingAudioOutput();
            harness.Director.Sound = new FactorySound(output);
            DirectorHarness.Invoke(harness.Director, "Subscribe");
            harness.Bridge.SetSound(soundOn ? "1" : "0");
            harness.ApplyClock();
            harness.Adopt(payload);
        }

        bool FramesUntil(System.Func<bool> condition, float budgetSeconds)
        {
            for (float played = 0f; played < budgetSeconds; played += FrameSeconds)
            {
                DirectorHarness.Invoke(harness.Director, "Tick", FrameSeconds);
                foreach (RobotActor robot in harness.Scene.Cast.All())
                {
                    robot.Root.GetComponent<RobotMotor>().Tick(FrameSeconds);
                }
                if (condition())
                {
                    return true;
                }
            }
            return false;
        }

        [Test]
        public void EveryDeliveryStepPlaysItsCue()
        {
            Start(Payload(
                TestData.EventJson("e1", "t1", "enter", "investigating"),
                TestData.EventJson("e2", "t1", "refuse", "investigating", "g1"),
                TestData.EventJson("e3", "t1", "move", "implementation"),
                TestData.EventJson("e4", "t1", "exit", "verification")), true);
            harness.Replay("t1");

            Assert.IsTrue(harness.PumpUntil(() => harness.FinishedSteps == 4, 60f));

            CollectionAssert.IsSubsetOf(
                new[] { SoundCue.BoxEnter, SoundCue.Alarm, SoundCue.BoxMove, SoundCue.CarArrive, SoundCue.CarLeave, SoundCue.Cheer },
                output.Played);
            Assert.Less(output.Played.IndexOf(SoundCue.BoxEnter), output.Played.IndexOf(SoundCue.Alarm), "in the order of the steps");
            Assert.Less(output.Played.IndexOf(SoundCue.Alarm), output.Played.IndexOf(SoundCue.BoxMove));
            Assert.Less(output.Played.IndexOf(SoundCue.CarArrive), output.Played.IndexOf(SoundCue.CarLeave));
        }

        [Test]
        public void TheSecretarysVisitSoundsTheDoorTheOilAndTheKick()
        {
            Start(Payload(Climb), true);

            harness.Bridge.CallSecretary(string.Empty);
            Assert.IsTrue(FramesUntil(() => !harness.Scene.Visit.Busy && output.Played.Count > 0, 90f));

            CollectionAssert.IsSubsetOf(new[] { SoundCue.Door, SoundCue.Oil, SoundCue.Kick, SoundCue.Yelp }, output.Played);
            Assert.AreEqual(output.Played.IndexOf(SoundCue.Kick) + 1, output.Played.IndexOf(SoundCue.Yelp), "the yelp follows the thud");
            Assert.Less(output.Played.IndexOf(SoundCue.Oil), output.Played.IndexOf(SoundCue.Kick));
        }

        [Test]
        public void TheBossKickSoundsTheThudAndTheYelp()
        {
            Start(Payload(Climb), true);
            harness.Director.PickLane = count => 0;

            harness.Bridge.KickWorker(string.Empty);
            Assert.IsTrue(FramesUntil(() => output.Played.Contains(SoundCue.Yelp), 60f));

            Assert.AreEqual(1, output.Played.Count(cue => cue == SoundCue.Kick));
            Assert.Contains(SoundCue.Door, output.Played, "the door slides for the boss");
        }

        [Test]
        public void AQuietFloorMakesNoEffectsButPlaysTheMusic()
        {
            Start(Payload(Climb), true);

            FramesUntil(() => false, 3f);

            CollectionAssert.IsEmpty(output.Played);
            Assert.IsTrue(output.MusicPlaying);
        }

        [Test]
        public void WithSoundOffNothingIsHeard()
        {
            Start(Payload(Climb), false);

            harness.Bridge.CallSecretary(string.Empty);
            Assert.IsTrue(FramesUntil(() => harness.Scene.Visit.Busy, 1f));
            FramesUntil(() => !harness.Scene.Visit.Busy, 90f);

            CollectionAssert.IsEmpty(output.Played);
            Assert.IsFalse(output.MusicPlaying);
        }

        [Test]
        public void PausingOrHidingTheViewStopsTheMusic()
        {
            Start(Payload(Climb), true);
            Assert.IsTrue(output.MusicPlaying);

            harness.Bridge.Pause("1");
            Assert.IsFalse(output.MusicPlaying, "paused");

            harness.Bridge.Pause("0");
            Assert.IsTrue(output.MusicPlaying);

            harness.Bridge.SetShown("0");
            Assert.IsFalse(output.MusicPlaying, "hidden");
        }
    }
}
