using System;
using System.Collections.Generic;
using Factory.Audio;
using Factory.Data;
using Factory.Floor;
using UnityEngine;

namespace Factory.Choreography
{
    /// <summary>Everything built for one visible plan: floor, lighting, cast, boxes, props and the step player. Disposed on rebuild.</summary>
    internal sealed class FactoryScene : IDisposable
    {
        const float MarkerLift = 1.1f;

        readonly FloorLightingRig lighting;
        readonly GameObject castRoot;
        readonly Dictionary<string, BoxActor> boxes = new Dictionary<string, BoxActor>();
        readonly Dictionary<string, FactoryBox> records = new Dictionary<string, FactoryBox>();
        readonly Dictionary<string, int> laneIndexes = new Dictionary<string, int>();

        FactoryScene(FactoryPlan plan, Transform root, FloorLayoutResult floor, FloorLightingRig lighting, bool replaying)
        {
            Plan = plan;
            Floor = floor;
            this.lighting = lighting;
            Replaying = replaying;

            castRoot = new GameObject("Cast");
            castRoot.transform.SetParent(root, false);
            Cast = CastBuilder.Build(plan.Lanes, floor, castRoot.transform);
            IndexPlan(plan);
            ColourLaneSigns(plan, floor, replaying);
            Marker = RefuseMarker.Create(castRoot.transform);
            RedMoney = MoneyBurst.Create(castRoot.transform, "RedMoney", new Color(1f, 0.2f, 0.15f));
            GreenMoney = MoneyBurst.Create(castRoot.transform, "GreenMoney", new Color(0.2f, 0.9f, 0.3f));

            Status = new StatusPresenter(this);
            Player = new StepPlayer(this);
            Player.Started += step => Status.Refresh(Player.State, step.TaskId);
            Player.Finished += HandleStepFinished;
            Walks = BuildWalks(floor, Cast);
            Boss = Cast.OfficeOwner != null ? new BossPatrol(this, Cast.OfficeOwner) : null;
            Door = floor.Office != null ? new OfficeDoor(floor.Office) : null;
            if (Door != null)
            {
                Door.Sliding += () => Sound.Play(SoundCue.Door);
            }
            Visit = Cast.Secretary != null ? new SecretaryVisit(this, Cast.OfficeOwner, Cast.Secretary) : null;
        }

        static WalkGrid BuildWalks(FloorLayoutResult floor, FactoryCast cast)
        {
            WalkGrid walks = WalkGrid.Build(floor);
            foreach (RobotActor robot in cast.Posted())
            {
                walks.AddPost(robot, robot.Home);
            }
            return walks;
        }

        public FactoryPlan Plan { get; set; }
        public bool Replaying { get; }
        public FloorLayoutResult Floor { get; }
        public FactoryCast Cast { get; }
        public StatusPresenter Status { get; }
        public StepPlayer Player { get; }
        /// <summary>The office owner's kick tours; null when the floor has no lanes.</summary>
        public BossPatrol Boss { get; }
        /// <summary>Where everyone may walk: around the floor's objects and every robot's post.</summary>
        public WalkGrid Walks { get; }
        /// <summary>The office's sliding door; null when the floor has no lanes.</summary>
        public OfficeDoor Door { get; }
        /// <summary>The secretary's visits to the office owner; null when the floor has no lanes.</summary>
        public SecretaryVisit Visit { get; }
        public Timeline Ambient { get; } = new Timeline(0f);
        /// <summary>Where the animation's sound cues go; silent until the director plugs in its sound.</summary>
        public ISoundSink Sound { get; set; } = NoSound.Instance;
        public RefuseMarker Marker { get; }
        public MoneyBurst RedMoney { get; }
        public MoneyBurst GreenMoney { get; }
        public Transform CastRoot => castRoot.transform;

        /// <summary>The money box the shared office owner guards.</summary>
        public Vector3 MoneyBox => Floor.Office.MoneyBox;

        public event Action<FactoryStep> StepFinished;

        public static FactoryScene Build(FactoryPlan plan, Transform root, FloorTheme theme, bool replaying)
        {
            var specs = new List<LaneSpec>();
            foreach (FactoryLane lane in plan.Lanes)
            {
                specs.Add(new LaneSpec(lane.SessionId, CastRoles.LaneLabel(lane)));
            }
            FloorLayoutResult floor = FloorBuilder.Build(new FloorLayout(specs, theme), root);
            FloorLightingRig lighting = FloorLighting.Build(floor, root);
            try
            {
                return new FactoryScene(plan, root, floor, lighting, replaying);
            }
            catch
            {
                lighting.Dispose();
                floor.Dispose();
                throw;
            }
        }

        static void ColourLaneSigns(FactoryPlan plan, FloorLayoutResult floor, bool replaying)
        {
            for (int index = 0; index < plan.Lanes.Count; index++)
            {
                floor.Lanes[index].SetBusy(FactoryAdvance.LaneBusy(plan.Lanes[index], replaying));
            }
        }

        void IndexPlan(FactoryPlan plan)
        {
            for (int index = 0; index < plan.Lanes.Count; index++)
            {
                laneIndexes[plan.Lanes[index].SessionId] = index;
            }
            foreach (FactoryBox record in plan.Boxes)
            {
                if (!laneIndexes.TryGetValue(record.LaneId, out int laneIndex))
                {
                    continue;
                }
                records[record.TaskId] = record;
                boxes[record.TaskId] = BoxActor.Create(record, CastRoles.LaneLabel(plan.Lanes[laneIndex]), castRoot.transform);
            }
        }

        public BoxActor Box(string taskId)
        {
            return boxes.TryGetValue(taskId, out BoxActor box) ? box : null;
        }

        public FactoryBox Record(string taskId)
        {
            return records.TryGetValue(taskId, out FactoryBox record) ? record : null;
        }

        public int LaneIndex(string laneId)
        {
            return laneIndexes.TryGetValue(laneId, out int index) ? index : -1;
        }

        public Vector3 SpotFor(int laneIndex, int station, int stackIndex)
        {
            Vector3 surface = Floor.GetSlotPosition(laneIndex, FloorMetrics.StationSlot(station));
            return BoxSpots.At(surface, Floor.Root.right, stackIndex);
        }

        public Vector3 GateSpot(GateAnchors gate)
        {
            return BoxSpots.At(gate.Position, Floor.Root.right, 0);
        }

        public Vector3 MarkerSpot(GateAnchors gate)
        {
            return GateSpot(gate) + Vector3.up * MarkerLift;
        }

        /// <summary>Puts every box that is on the belts at its resting spot and hides the others.</summary>
        public void PlaceBoxes(IReadOnlyList<FactoryBoxState> state)
        {
            foreach (FactoryBoxState entry in state)
            {
                BoxActor box = Box(entry.TaskId);
                if (box == null)
                {
                    continue;
                }
                bool onBelt = entry.Station.HasValue && entry.Slot.HasValue;
                box.Show(onBelt);
                if (onBelt)
                {
                    box.SetWorld(SpotFor(LaneIndex(entry.LaneId), entry.Station.Value, entry.Slot.Value));
                }
            }
        }

        public void ApplyTheme(FloorTheme theme)
        {
            Floor.ApplyTheme(theme);
            lighting.ApplyTheme(theme);
        }

        public void ApplyClock(float speed, bool running)
        {
            Cast.SetClock(speed, running);
            foreach (LaneAnchors lane in Floor.Lanes)
            {
                if (lane.Scroller != null)
                {
                    lane.Scroller.TimeScale = running ? speed : 0f;
                }
            }
        }

        /// <summary>Advances everything by choreography seconds.</summary>
        public void Tick(float deltaSeconds, float cameraYawDegrees)
        {
            Player.Tick(deltaSeconds);
            Ambient.Tick(deltaSeconds);
            Cast.Tick(deltaSeconds);
            Door?.Tick(deltaSeconds, DoorWalkers());
            Status.Tick(deltaSeconds, cameraYawDegrees);
        }

        /// <summary>Who may come through the office door: the owner, and the secretary while she is visiting.</summary>
        IEnumerable<Vector3> DoorWalkers()
        {
            yield return Cast.OfficeOwner.Root.position;
            if (Visit.Present)
            {
                yield return Cast.Secretary.Root.position;
            }
        }

        /// <summary>Shows the state before the unplayed steps and queues those steps.</summary>
        public void Start(List<FactoryBoxState> state, IEnumerable<FactoryStep> freshSteps, int alreadyPlayed)
        {
            PlaceBoxes(state);
            Player.Reset(state, alreadyPlayed);
            Player.Enqueue(freshSteps);
            Status.Refresh(state, null);
        }

        void HandleStepFinished(FactoryStep step)
        {
            Status.Refresh(Player.State, null);
            StepFinished?.Invoke(step);
        }

        public void Dispose()
        {
            Status.Dispose();
            castRoot.SetActive(false);
            ChoreoShapes.Dispose(castRoot);
            lighting.Dispose();
            Floor.Dispose();
        }
    }
}
