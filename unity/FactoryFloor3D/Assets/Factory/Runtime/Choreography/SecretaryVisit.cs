using System.Collections.Generic;
using Factory.Audio;
using Factory.Floor;
using Factory.Robots;
using UnityEngine;

namespace Factory.Choreography
{
    /// <summary>
    /// The secretary's visit on the scene's ambient timeline: she comes from the far east end of the office aisle, in
    /// through the office door with a can of machine oil, hands it to the seated owner, who oils its knee and elbow for
    /// better mobility, takes the can back and walks out to the kick spot on the aisle in front of the office; the owner
    /// stands up, follows her out and kicks her in the bottom where the workers see it, she jolts forward and walks back
    /// to the far end while the owner returns to its armchair and rubs its hands. A step that starts meanwhile wins: she
    /// is gone at once and the owner sits back down.
    /// </summary>
    internal sealed class SecretaryVisit
    {
        public const float WalkSpeed = RobotPoses.ReferenceWalkSpeed;
        public const float TurnSeconds = 0.4f;
        public const float HandOverSeconds = 0.8f;
        public const float OilSeconds = 2f * RobotPoses.OilKneeSeconds;
        public const float StandUpSeconds = 0.4f;
        public const float KickSeconds = 1f;
        public const float OwnerWalkSpeed = BossPatrol.WalkSpeed;
        public const float LieSeconds = 2f;
        public const string OilKey = "boss-oil";
        public const string FlyingKey = "secretary-flying";
        public const string LyingKey = "secretary-lying";
        public const string GettingUpKey = "secretary-getting-up";
        public const string OilCanName = "OilCan";

        static readonly Vector3 CanInHand = new Vector3(0f, -0.05f, 0f);

        readonly FactoryScene scene;
        readonly RobotActor boss;
        readonly RobotActor secretary;
        readonly Transform can;
        int visit;

        public SecretaryVisit(FactoryScene scene, RobotActor boss, RobotActor secretary)
        {
            this.scene = scene;
            this.boss = boss;
            this.secretary = secretary;
            can = BuildCan(scene.CastRoot);
            HoldCan(secretary);
            secretary.Root.gameObject.SetActive(false);
            scene.Player.Started += step => Cancel();
        }

        public bool Busy { get; private set; }
        public bool Present => secretary.Root.gameObject.activeSelf;
        public Transform Can => can;

        FloorAnchor KickSpot => scene.Floor.Office.KickSpot;

        /// <summary>Where she lands after the kick: FlightMetres ahead of the kick spot, along the aisle away from the office.</summary>
        internal Vector3 Landing => KickSpot.Position + KickSpot.Rotation * Vector3.forward * RobotPoses.FlightMetres;

        /// <summary>Everyone on the lanes who turns to watch her fall: every lane robot but the car drivers.</summary>
        internal IEnumerable<RobotActor> Watchers()
        {
            foreach (LaneCast lane in scene.Cast.Lanes)
            {
                foreach (RobotActor robot in lane.All())
                {
                    if (robot != lane.Driver)
                    {
                        yield return robot;
                    }
                }
            }
        }

        /// <summary>Where the owner stands to kick her: behind her at the kick spot, against the way she faces.</summary>
        internal Vector3 OwnerKickStand => KickSpot.Position - KickSpot.Rotation * Vector3.forward * BossPatrol.KickSpotDistance;

        /// <summary>Her walk in: from the far east end of the aisle to her spot beside the seated owner.</summary>
        internal Vector3[] PathIn()
        {
            return scene.Walks.FindPath(secretary.Home, scene.Floor.Office.Visitor.Position, secretary);
        }

        /// <summary>Her walk from beside the owner out through the door to the kick spot.</summary>
        internal Vector3[] PathToKickSpot(Vector3 from)
        {
            return WalkEndingAt(secretary, from, KickSpot.Position);
        }

        /// <summary>Her walk away: from where she was kicked back to the far east end of the aisle.</summary>
        internal Vector3[] PathOut(Vector3 from)
        {
            return WalkEndingAt(secretary, from, secretary.Home);
        }

        /// <summary>The owner's walk from its armchair out to the spot behind her.</summary>
        internal Vector3[] OwnerPathOut()
        {
            return scene.Walks.FindPath(boss.Home, OwnerKickStand, boss);
        }

        /// <summary>The owner's walk back to its armchair.</summary>
        internal Vector3[] OwnerPathBack(Vector3 from)
        {
            return WalkEndingAt(boss, from, boss.Home);
        }

        Vector3[] WalkEndingAt(RobotActor walker, Vector3 from, Vector3 to)
        {
            var path = new List<Vector3>(scene.Walks.FindPath(from, to, walker)) { to };
            return path.ToArray();
        }

        public void Start()
        {
            if (Busy)
            {
                return;
            }
            Busy = true;
            visit++;
            int id = visit;
            secretary.SnapHome();
            secretary.RestAtOnce();
            HoldCan(secretary);
            secretary.Root.gameObject.SetActive(true);

            float at = BringTheOil(id, scene.Ambient.Elapsed);
            at = KickHerOutside(id, at);
            scene.Ambient.Call(at, () => Run(id, Finish));
        }

        /// <summary>She walks in from far away, hands the owner the oil, it oils its joints and gives the can back.</summary>
        float BringTheOil(int id, float at)
        {
            Timeline timeline = scene.Ambient;
            at = Walk(id, at, secretary, PathIn(), WalkSpeed);
            timeline.Call(at, () => Run(id, () => secretary.FaceToward(boss.Home)));
            at += TurnSeconds;
            timeline.Call(at, () => Run(id, () => HoldCan(boss)));
            at += HandOverSeconds;
            timeline.Call(at, () => Run(id, () =>
            {
                boss.Stand(OilKey, RobotPoses.OilJoints);
                scene.Sound.Play(SoundCue.Oil);
            }));
            at += OilSeconds;
            timeline.Call(at, () => Run(id, () =>
            {
                HoldCan(secretary);
                boss.StandIdle();
            }));
            return at;
        }

        /// <summary>
        /// She walks out to the kick spot and stands facing away; the owner follows her out and kicks her there: she flies
        /// ahead, falls flat and gets up while every worker turns to watch, then both go back: she to the far end where
        /// she disappears, the owner to its armchair to rub its hands.
        /// </summary>
        float KickHerOutside(int id, float at)
        {
            Timeline timeline = scene.Ambient;
            Vector3[] toKickSpot = PathToKickSpot(scene.Floor.Office.Visitor.Position);
            Vector3[] ownerOut = OwnerPathOut();
            Vector3 ownerStand = ownerOut[ownerOut.Length - 1];
            Vector3 facingAway = KickSpot.Position + KickSpot.Rotation * Vector3.forward;

            at = Walk(id, at, secretary, toKickSpot, WalkSpeed);
            timeline.Call(at, () => Run(id, () =>
            {
                secretary.FaceToward(facingAway);
                boss.Stand(BossPatrol.StandingKey, RobotPoses.Idle);
            }));
            at += StandUpSeconds;
            at = Walk(id, at, boss, ownerOut, OwnerWalkSpeed);
            timeline.Call(at, () => Run(id, () => boss.FaceToward(KickSpot.Position)));
            at += TurnSeconds;
            timeline.Call(at, () => Run(id, () => boss.Stand(BossPatrol.KickKey, RobotPoses.Kick)));
            float contact = at + RobotPoses.KickContactSeconds;
            float herWalkStarts = FlyAndFall(id, contact);
            float kickEnds = at + KickSeconds;
            float herWalkEnds = Walk(id, herWalkStarts, secretary, PathOut(Landing), WalkSpeed);
            timeline.Call(herWalkEnds, () => Run(id, () => secretary.Root.gameObject.SetActive(false)));

            float ownerHome = Walk(id, kickEnds, boss, OwnerPathBack(ownerStand), OwnerWalkSpeed);
            timeline.Call(ownerHome, () => Run(id, () =>
            {
                boss.SnapHome();
                boss.Stand(BossPatrol.RubKey, RobotPoses.SitRubHands);
            }));
            float rubEnds = ownerHome + BossPatrol.RubSeconds;
            timeline.Call(rubEnds, () => Run(id, () => boss.StandIdle()));
            return Mathf.Max(herWalkEnds, rubEnds);
        }

        /// <summary>Kicked off her feet she flies ahead and falls flat while the workers watch, then gets up; returns when she can walk.</summary>
        float FlyAndFall(int id, float contact)
        {
            Timeline timeline = scene.Ambient;
            Vector3 landing = Landing;
            timeline.Call(contact, () => Run(id, () =>
            {
                secretary.StandExactly(FlyingKey, RobotPoses.Flying);
                BossPatrol.PlayKickSounds(scene);
                foreach (RobotActor watcher in Watchers())
                {
                    watcher.Watch(landing);
                }
            }));
            float landed = contact + RobotPoses.FlightSeconds;
            timeline.Call(landed, () => Run(id, () => secretary.PlaceAt(landing, LyingKey, RobotPoses.Lying)));
            float risesAt = landed + LieSeconds;
            timeline.Call(risesAt, () => Run(id, () => secretary.Stand(GettingUpKey, RobotPoses.GettingUp)));
            float upAt = risesAt + RobotPoses.GetUpSeconds;
            timeline.Call(upAt, () => Run(id, () =>
            {
                StopWatching();
                secretary.StandIdle();
            }));
            return upAt;
        }

        void StopWatching()
        {
            foreach (RobotActor watcher in Watchers())
            {
                watcher.StopWatching();
            }
        }

        /// <summary>Calls off a running visit: she is gone at once and the owner sits back down.</summary>
        public void Cancel()
        {
            if (!Busy)
            {
                return;
            }
            visit++;
            StopWatching();
            secretary.EndBriefPose();
            secretary.SnapHome();
            secretary.RestAtOnce();
            HoldCan(secretary);
            secretary.Root.gameObject.SetActive(false);
            boss.SnapHome();
            Finish();
        }

        void Finish()
        {
            Busy = false;
            boss.StandIdle();
        }

        void Run(int id, System.Action action)
        {
            if (id == visit)
            {
                action();
            }
        }

        float Walk(int id, float at, RobotActor walker, Vector3[] path, float speed)
        {
            float seconds = StepTiming.PathLength(path[0], path) / speed;
            scene.Ambient.Call(at, () => Run(id, () => walker.WalkRoute(path, seconds, false)));
            return at + seconds;
        }

        void HoldCan(RobotActor holder)
        {
            can.SetParent(holder.RightGrip, false);
            can.localPosition = CanInHand;
            can.localRotation = Quaternion.identity;
        }

        static Transform BuildCan(Transform parent)
        {
            var can = new GameObject(OilCanName).transform;
            can.SetParent(parent, false);
            ChoreoShapes.Add(can, "CanBody", RobotMeshes.Cylinder, RobotMaterials.Paint(new Color(0.85f, 0.15f, 0.12f)), Vector3.zero, Quaternion.identity, new Vector3(0.09f, 0.06f, 0.09f));
            ChoreoShapes.Add(can, "CanSpout", RobotMeshes.Cylinder, RobotMaterials.Joint(), new Vector3(0f, 0.09f, 0.03f), Quaternion.Euler(35f, 0f, 0f), new Vector3(0.015f, 0.05f, 0.015f));
            ChoreoShapes.Text(can, "CanLabel", "OIL", new Vector3(0f, 0f, 0.047f), Quaternion.Euler(0f, 180f, 0f), 0.01f, Color.white);
            return can;
        }
    }
}
