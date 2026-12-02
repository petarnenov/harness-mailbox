using System.Collections.Generic;
using Factory.Audio;
using Factory.Data;
using Factory.Robots;
using UnityEngine;

namespace Factory.Choreography
{
    /// <summary>
    /// The office owner's kick tour on the scene's ambient timeline: up from the armchair, out of the office, behind
    /// each listed lane's worker for a footballer's kick, back to the armchair to rub its hands. Every walk goes around
    /// objects and the other robots. A step that starts meanwhile wins: the tour is called off and the owner is put back
    /// in its chair.
    /// </summary>
    internal sealed class BossPatrol
    {
        public const float StandUpSeconds = 0.4f;
        public const float TurnSeconds = 0.3f;
        public const float KickSeconds = 1f;
        public const float KickedSeconds = 1.2f;
        public const float RubSeconds = 3f;
        public const float KickSpotDistance = 0.7f;
        /// <summary>The owner storms along at twice the normal pace, so a tour fits well inside the minute between kicks.</summary>
        public const float WalkSpeed = 2f * RobotPoses.ReferenceWalkSpeed;
        public const string StandingKey = "boss-standing";
        public const string KickKey = "boss-kick";
        public const string RubKey = "boss-rub";
        public const string KickedKey = "kicked";

        readonly FactoryScene scene;
        readonly RobotActor boss;
        readonly List<RobotActor> victims = new List<RobotActor>();
        int tour;

        public BossPatrol(FactoryScene scene, RobotActor boss)
        {
            this.scene = scene;
            this.boss = boss;
            scene.Player.Started += step => Cancel();
        }

        public bool Busy { get; private set; }

        /// <summary>Starts one tour that kicks the worker of every listed lane in order.</summary>
        public void Start(IReadOnlyList<int> laneIndexes)
        {
            if (Busy || laneIndexes.Count == 0)
            {
                return;
            }
            Busy = true;
            tour++;
            int id = tour;
            victims.Clear();
            Timeline timeline = scene.Ambient;
            float at = timeline.Elapsed;

            timeline.Call(at, () => Run(id, () => boss.Stand(StandingKey, RobotPoses.Idle)));
            at += StandUpSeconds;

            foreach (int laneIndex in laneIndexes)
            {
                victims.Add(VictimOf(laneIndex));
            }
            List<Vector3[]> legs = PlanTour(victims);
            for (int index = 0; index < victims.Count; index++)
            {
                at = Walk(id, at, legs[index]);
                at = KickAt(id, at, victims[index]);
            }
            at = Walk(id, at, legs[legs.Count - 1]);
            timeline.Call(at, () => Run(id, () =>
            {
                boss.SnapHome();
                boss.Stand(RubKey, RobotPoses.SitRubHands);
            }));
            at += RubSeconds;
            timeline.Call(at, () => Run(id, Finish));
        }

        /// <summary>Calls off a running tour: the owner sits down at its desk and every kicked worker stops reeling.</summary>
        public void Cancel()
        {
            if (!Busy)
            {
                return;
            }
            tour++;
            foreach (RobotActor victim in victims)
            {
                victim.EndBriefPose();
            }
            boss.SnapHome();
            Finish();
        }

        void Finish()
        {
            Busy = false;
            victims.Clear();
            boss.StandIdle();
        }

        void Run(int id, System.Action action)
        {
            if (id == tour)
            {
                action();
            }
        }

        /// <summary>
        /// The walks of a tour: from the armchair to the kick spot behind the first victim, from there to the next, and
        /// finally back to the armchair. Each goes around objects and every robot's post but the owner's own.
        /// </summary>
        internal List<Vector3[]> PlanTour(IReadOnlyList<RobotActor> tourVictims)
        {
            var legs = new List<Vector3[]>();
            Vector3 position = boss.Home;
            foreach (RobotActor victim in tourVictims)
            {
                Vector3[] leg = scene.Walks.FindPath(position, BehindOf(victim), boss);
                legs.Add(leg);
                position = leg[leg.Length - 1];
            }
            Vector3[] home = scene.Walks.FindPath(position, boss.Home, boss);
            var homeLeg = new List<Vector3>(home) { boss.Home };
            legs.Add(homeLeg.ToArray());
            return legs;
        }

        float Walk(int id, float at, Vector3[] path)
        {
            float seconds = StepTiming.PathLength(path[0], path) / WalkSpeed;
            scene.Ambient.Call(at, () => Run(id, () => boss.WalkRoute(path, seconds, false)));
            return at + seconds;
        }

        float KickAt(int id, float at, RobotActor victim)
        {
            Timeline timeline = scene.Ambient;
            timeline.Call(at, () => Run(id, () => boss.FaceToward(victim.Home)));
            at += TurnSeconds;
            timeline.Call(at, () => Run(id, () => boss.Stand(KickKey, RobotPoses.Kick)));
            timeline.Call(at + RobotPoses.KickContactSeconds, () => Run(id, () =>
            {
                victim.StandBriefly(KickedKey, RobotPoses.Kicked, KickedSeconds);
                PlayKickSounds(scene);
            }));
            timeline.Call(at + KickSeconds, () => Run(id, () => boss.Stand(StandingKey, RobotPoses.Idle)));
            return at + KickSeconds;
        }

        /// <summary>The thud of the kick and the yelp of whoever got it.</summary>
        public static void PlayKickSounds(FactoryScene scene)
        {
            scene.Sound.Play(SoundCue.Kick);
            scene.Sound.Play(SoundCue.Yelp);
        }

        /// <summary>
        /// The point behind the worker, against the way it faces at its post. The owner walks to the free spot nearest
        /// to it, which is clear of the belt, the posts and the worker itself.
        /// </summary>
        public static Vector3 BehindOf(RobotActor victim)
        {
            Vector3 forward = victim.HomeRotation * Vector3.forward;
            forward.y = 0f;
            return victim.Home - forward.normalized * KickSpotDistance;
        }

        RobotActor VictimOf(int laneIndex)
        {
            return scene.Cast.Lanes[laneIndex].Lead(StationOf(laneIndex));
        }

        /// <summary>The station of the lane's first box on the belts, or the first station.</summary>
        int StationOf(int laneIndex)
        {
            string laneId = scene.Plan.Lanes[laneIndex].SessionId;
            foreach (FactoryBoxState entry in scene.Player.State)
            {
                if (entry.LaneId == laneId && entry.Station.HasValue && entry.Slot.HasValue)
                {
                    return entry.Station.Value;
                }
            }
            return 0;
        }
    }
}
