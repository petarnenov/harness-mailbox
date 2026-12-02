using System.Collections.Generic;
using Factory.Audio;
using Factory.Robots;
using UnityEngine;

namespace Factory.Choreography
{
    /// <summary>
    /// The secretary's visit on the scene's ambient timeline: she comes in through the office door with a can of machine
    /// oil, hands it to the seated owner, who oils its knee and elbow for better mobility, takes the can back and turns
    /// to go; the owner stands up and kicks her in the bottom, she jolts forward and walks out. A step that starts
    /// meanwhile wins: she is gone at once and the owner sits back down.
    /// </summary>
    internal sealed class SecretaryVisit
    {
        public const float WalkSpeed = RobotPoses.ReferenceWalkSpeed;
        public const float TurnSeconds = 0.4f;
        public const float HandOverSeconds = 0.8f;
        public const float OilSeconds = 2f * RobotPoses.OilKneeSeconds;
        public const float StandUpSeconds = 0.4f;
        public const float KickSeconds = 1f;
        public const float KickedSeconds = 1.2f;
        public const string OilKey = "boss-oil";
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

        /// <summary>Her walk in: from the office entrance to her spot beside the seated owner.</summary>
        internal Vector3[] PathIn()
        {
            return scene.Walks.FindPath(secretary.Home, scene.Floor.Office.Visitor.Position, secretary);
        }

        /// <summary>Her walk out: from where she stands back to the office entrance.</summary>
        internal Vector3[] PathOut(Vector3 from)
        {
            var path = new List<Vector3>(scene.Walks.FindPath(from, secretary.Home, secretary)) { secretary.Home };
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
            Timeline timeline = scene.Ambient;
            float at = timeline.Elapsed;
            Vector3[] pathIn = PathIn();
            Vector3 spot = pathIn[pathIn.Length - 1];
            Vector3 away = spot + (spot - boss.Home).normalized;
            Vector3[] pathOut = PathOut(spot);

            secretary.SnapHome();
            HoldCan(secretary);
            secretary.Root.gameObject.SetActive(true);
            at = Walk(id, at, pathIn);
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
                secretary.FaceToward(away);
            }));
            at += TurnSeconds;
            timeline.Call(at, () => Run(id, () =>
            {
                boss.Stand(BossPatrol.StandingKey, RobotPoses.Idle);
                boss.FaceToward(spot);
            }));
            at += StandUpSeconds;
            timeline.Call(at, () => Run(id, () => boss.Stand(BossPatrol.KickKey, RobotPoses.Kick)));
            timeline.Call(at + RobotPoses.KickContactSeconds, () => Run(id, () =>
            {
                secretary.StandBriefly(BossPatrol.KickedKey, RobotPoses.Kicked, KickedSeconds);
                BossPatrol.PlayKickSounds(scene);
            }));
            at += KickSeconds;
            timeline.Call(at, () => Run(id, () =>
            {
                boss.SnapHome();
                boss.Stand(BossPatrol.RubKey, RobotPoses.SitRubHands);
            }));
            at += KickedSeconds - (KickSeconds - RobotPoses.KickContactSeconds);
            at = Walk(id, at, pathOut);
            timeline.Call(at, () => Run(id, () =>
            {
                secretary.Root.gameObject.SetActive(false);
                Finish();
            }));
        }

        /// <summary>Calls off a running visit: she is gone at once and the owner sits back down.</summary>
        public void Cancel()
        {
            if (!Busy)
            {
                return;
            }
            visit++;
            secretary.EndBriefPose();
            secretary.SnapHome();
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

        float Walk(int id, float at, Vector3[] path)
        {
            float seconds = StepTiming.PathLength(path[0], path) / WalkSpeed;
            scene.Ambient.Call(at, () => Run(id, () => secretary.WalkRoute(path, seconds, false)));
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
