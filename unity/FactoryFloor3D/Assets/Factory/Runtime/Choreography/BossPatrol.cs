using System.Collections.Generic;
using Factory.Data;
using Factory.Floor;
using Factory.Robots;
using UnityEngine;

namespace Factory.Choreography
{
    /// <summary>
    /// The office owner's kick tour on the scene's ambient timeline: up from the armchair, out of the office, behind
    /// each listed lane's worker for a footballer's kick, back to the armchair to rub its hands. A step that starts
    /// meanwhile wins: the tour is called off and the owner is put back in its chair.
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

            Vector3 position = boss.Home;
            var leave = new List<Vector3>(OfficePath());
            Vector3[] previousLeg = null;
            foreach (int laneIndex in laneIndexes)
            {
                RobotActor victim = VictimOf(laneIndex);
                victims.Add(victim);
                Vector3[] leg = LegTo(laneIndex, victim);
                var route = new List<Vector3>();
                if (previousLeg == null)
                {
                    route.AddRange(leave);
                }
                else
                {
                    route.AddRange(Reversed(previousLeg, 1));
                }
                route.AddRange(leg);
                at = Walk(id, at, position, route);
                at = KickAt(id, at, victim);
                position = leg[leg.Length - 1];
                previousLeg = leg;
            }

            var home = new List<Vector3>(Reversed(previousLeg, 1));
            home.AddRange(Reversed(OfficePath(), 0));
            home.Add(boss.Home);
            at = Walk(id, at, position, home);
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

        float Walk(int id, float at, Vector3 from, List<Vector3> route)
        {
            Vector3[] path = route.ToArray();
            float seconds = StepTiming.PathLength(from, path) / WalkSpeed;
            scene.Ambient.Call(at, () => Run(id, () => boss.WalkRoute(path, seconds, false)));
            return at + seconds;
        }

        float KickAt(int id, float at, RobotActor victim)
        {
            Timeline timeline = scene.Ambient;
            timeline.Call(at, () => Run(id, () => boss.FaceToward(victim.Home)));
            at += TurnSeconds;
            timeline.Call(at, () => Run(id, () => boss.Stand(KickKey, RobotPoses.Kick)));
            timeline.Call(at + RobotPoses.KickContactSeconds, () => Run(id, () => victim.StandBriefly(KickedKey, RobotPoses.Kicked, KickedSeconds)));
            timeline.Call(at + KickSeconds, () => Run(id, () => boss.Stand(StandingKey, RobotPoses.Idle)));
            return at + KickSeconds;
        }

        Vector3[] OfficePath()
        {
            return scene.Floor.Lanes[0].Office.DeskToEntrance;
        }

        /// <summary>From the lane's belt-start crossing along the north aisle to the kick spot behind its worker.</summary>
        Vector3[] LegTo(int laneIndex, RobotActor victim)
        {
            FloorLayoutResult floor = scene.Floor;
            int station = StationOf(laneIndex);
            Vector3 crossing = floor.GetCrossingPoints(laneIndex, BeltEnd.Start)[1];
            Vector3[] aisle = floor.GetAisleRoute(laneIndex, 0, FloorMetrics.StationSlot(station), AisleSide.North);
            var leg = new List<Vector3> { crossing };
            leg.AddRange(aisle);
            leg.Add(KickSpot(victim));
            return leg.ToArray();
        }

        /// <summary>Where the kicker stands: behind the worker, against the way it faces at its post.</summary>
        public static Vector3 KickSpot(RobotActor victim)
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

        static IEnumerable<Vector3> Reversed(IReadOnlyList<Vector3> points, int skipLast)
        {
            for (int index = points.Count - 1 - skipLast; index >= 0; index--)
            {
                yield return points[index];
            }
        }
    }
}
