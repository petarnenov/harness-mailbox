using System;
using Factory.Audio;
using Factory.Core;
using Factory.Data;
using Factory.Floor;
using Factory.Robots;
using UnityEngine;

namespace Factory.Choreography
{
    /// <summary>One step to play with everything it touches resolved.</summary>
    internal sealed class StepJob
    {
        public StepJob(FactoryScene scene, FactoryStep step, int laneIndex, FactoryBoxState from, FactoryBoxState to)
        {
            Scene = scene;
            Step = step;
            LaneIndex = laneIndex;
            From = from;
            To = to;
            Lane = scene.Cast.Lanes[laneIndex];
            Box = scene.Box(step.TaskId);
        }

        public FactoryScene Scene { get; }
        public FactoryStep Step { get; }
        public int LaneIndex { get; }
        public FactoryBoxState From { get; }
        public FactoryBoxState To { get; }
        public LaneCast Lane { get; }
        public BoxActor Box { get; }
        public FloorLayoutResult Floor => Scene.Floor;
    }

    /// <summary>
    /// Builds the one-step timeline of an event (static/factory.js factoryEnterStep and siblings) for the 3D floor.
    /// Walks are compressed to their windows and every timeline ends by snapping actors and the box to their final places.
    /// </summary>
    internal static class StepChoreographer
    {
        static readonly Vector3 CarCargoLocal = new Vector3(0f, 0.775f + BoxSpots.BoxSize.y * 0.5f, -1.05f);

        public static Timeline Build(StepJob job)
        {
            var timeline = new Timeline(StepTiming.StepLength);
            switch (job.Step.Kind)
            {
                case FactoryConstants.KindEnter: BuildEnter(job, timeline); break;
                case FactoryConstants.KindMove: BuildMove(job, timeline); break;
                case FactoryConstants.KindRefuse: BuildRefuse(job, timeline); break;
                case FactoryConstants.KindExit: BuildExit(job, timeline); break;
            }
            return timeline;
        }

        static void BuildEnter(StepJob job, Timeline timeline)
        {
            int station = job.To.Station.Value;
            RobotActor owner = job.Lane.ProductOwner;
            BoxActor box = job.Box;
            Vector3[] route = ChoreoRoutes.Walk(job.Scene.Walks, owner.Home, ChoreoRoutes.StationPost(job.Floor, job.LaneIndex, station), owner);
            Vector3[] back = ChoreoRoutes.Back(route, owner.Home);
            Vector3 gateSpot = BoxSpots.At(job.Lane.Anchors.InGate.Position, job.Floor.Root.right, 0);
            Vector3 spot = job.Scene.SpotFor(job.LaneIndex, station, job.To.Slot.Value);

            timeline.Call(0f, () =>
            {
                box.Show(true);
                box.SetWorld(gateSpot);
                box.AttachTo(owner.CarryAnchor);
                owner.WalkRoute(route, ChoreographyPhases.EnterCarry.Duration, true);
            });
            timeline.Call(ChoreographyPhases.EnterPlace.Start, () =>
            {
                owner.FaceToward(spot);
                job.Scene.Sound.Play(SoundCue.BoxEnter);
            });
            ReleaseAndRide(timeline, box, () => spot, ChoreographyPhases.EnterPlace, () => owner.SetCarrying(false));
            timeline.Call(ChoreographyPhases.EnterReturn.Start, () => owner.WalkRoute(back, ChoreographyPhases.EnterReturn.Duration, false));
            timeline.Call(StepTiming.StepLength, () =>
            {
                owner.SnapHome();
                box.Detach();
                box.SetWorld(spot);
            });
        }

        static void BuildMove(StepJob job, Timeline timeline)
        {
            int from = job.From.Station.Value;
            int to = job.To.Station.Value;
            RobotActor lead = job.Lane.Lead(from);
            BoxActor box = job.Box;
            Vector3[] route = ChoreoRoutes.Walk(job.Scene.Walks, lead.Home, ChoreoRoutes.StationPost(job.Floor, job.LaneIndex, to), lead);
            Vector3[] back = ChoreoRoutes.Back(route, lead.Home);
            Vector3 target = job.Scene.SpotFor(job.LaneIndex, to, job.To.Slot.Value);

            timeline.Call(0f, () =>
            {
                lead.WalkRoute(route, ChoreographyPhases.MoveRide.Duration, false);
                job.Scene.Sound.Play(SoundCue.BoxMove);
            });
            RideBox(timeline, box, target, ChoreographyPhases.MoveRide);
            timeline.Call(ChoreographyPhases.MoveRide.End, () =>
            {
                foreach (RobotActor robot in job.Lane.StationRobots[to])
                {
                    robot.FaceToward(target);
                }
            });
            timeline.Call(ChoreographyPhases.MoveHome.Start, () => lead.WalkRoute(back, ChoreographyPhases.MoveHome.Duration, false));
            timeline.Call(StepTiming.StepLength, () =>
            {
                lead.SnapHome();
                box.SetWorld(target);
            });
        }

        static void BuildRefuse(StepJob job, Timeline timeline)
        {
            int station = job.From.Station.Value;
            bool firstGate = FactoryAdvance.RefusalCheckpoint(job.Step.Gate, station) == FactoryConstants.GateOne;
            GateAnchors gate = firstGate ? job.Lane.Anchors.G1 : job.Lane.Anchors.G2;
            RobotActor inspector = firstGate ? job.Lane.InspectorG1 : job.Lane.InspectorG2;
            RobotActor owner = job.Scene.Cast.OfficeOwner;
            BoxActor box = job.Box;
            RefuseMarker marker = job.Scene.Marker;
            Vector3 checkpoint = job.Scene.GateSpot(gate);
            Vector3 resting = job.Scene.SpotFor(job.LaneIndex, station, job.From.Slot.Value);

            RideBox(timeline, box, checkpoint, ChoreographyPhases.RefuseToGate);
            timeline.Call(ChoreographyPhases.RefuseInspect.Start, () =>
            {
                inspector.Stand("inspect", RobotPoses.Inspect);
                owner.Stand("rage", RobotPoses.Rage);
                gate.SetAlarm(true);
                marker.Show(job.Scene.MarkerSpot(gate));
                job.Scene.Sound.Play(SoundCue.Alarm);
            });
            timeline.Call(ChoreographyPhases.RefuseShake.Start, () => inspector.Stand("shake", RobotPoses.RefuseShake));
            timeline.Add(ChoreographyPhases.RefuseRage.Start, ChoreographyPhases.RefuseRage.Duration, marker.Pulse);
            job.Scene.RedMoney.Schedule(timeline, ChoreographyPhases.RefuseMoney, job.Scene.MoneyBox, true);
            RideBox(timeline, box, resting, ChoreographyPhases.RefuseBack);
            timeline.Call(ChoreographyPhases.RefuseRage.End, () => EndRefusal(gate, marker, inspector, owner));
            timeline.Call(StepTiming.StepLength, () =>
            {
                EndRefusal(gate, marker, inspector, owner);
                box.SetWorld(resting);
            });
        }

        static void EndRefusal(GateAnchors gate, RefuseMarker marker, RobotActor inspector, RobotActor owner)
        {
            gate.SetAlarm(false);
            marker.Hide();
            inspector.StandIdle();
            owner.StandIdle();
        }

        static void BuildExit(StepJob job, Timeline timeline)
        {
            int station = job.From.Station.Value;
            RobotActor robot = job.Lane.Lead(station);
            RobotActor owner = job.Scene.Cast.OfficeOwner;
            CarAnchors car = job.Lane.Anchors.Car;
            BoxActor box = job.Box;
            Vector3[] route = ChoreoRoutes.Walk(job.Scene.Walks, robot.Home, job.Lane.Anchors.OutDoor.Stand.Position, robot);
            Vector3[] back = ChoreoRoutes.Back(route, robot.Home);
            Vector3 parked = car.Parked.Position;

            timeline.Call(0f, () =>
            {
                ShowCarAt(car, car.Arrive.Position);
                job.Scene.Sound.Play(SoundCue.CarArrive);
                robot.WalkRoute(route, ChoreographyPhases.ExitWalk.Duration, true);
            });
            timeline.Add(ChoreographyPhases.ExitCarCome.Start, ChoreographyPhases.ExitCarCome.Duration,
                progress => MoveCar(car.Car, car.Arrive.Position, parked, progress));
            PickUp(timeline, box, robot.CarryAnchor, ChoreographyPhases.ExitPick);
            ReleaseAndRide(timeline, box, () => car.Car.TransformPoint(CarCargoLocal), ChoreographyPhases.ExitHandoff, () => robot.SetCarrying(false));
            timeline.Call(ChoreographyPhases.ExitHandoff.End, () => box.AttachTo(car.Car, CarCargoLocal));
            timeline.Call(ChoreographyPhases.ExitReturn.Start, () => robot.WalkRoute(back, ChoreographyPhases.ExitReturn.Duration, false));
            timeline.Call(ChoreographyPhases.ExitCarLeave.Start, () => job.Scene.Sound.Play(SoundCue.CarLeave));
            timeline.Add(ChoreographyPhases.ExitCarLeave.Start, ChoreographyPhases.ExitCarLeave.Duration,
                progress => MoveCar(car.Car, parked, car.Depart.Position, progress));
            timeline.Call(ChoreographyPhases.ExitCheer.Start, () =>
            {
                owner.Stand("cheer", RobotPoses.Cheer);
                job.Scene.Sound.Play(SoundCue.Cheer);
            });
            job.Scene.GreenMoney.Schedule(timeline, ChoreographyPhases.ExitMoney, job.Scene.MoneyBox, false);
            timeline.Call(ChoreographyPhases.ExitCheer.End, owner.StandIdle);
            timeline.Call(StepTiming.StepLength, () =>
            {
                owner.StandIdle();
                robot.SnapHome();
                box.Detach();
                box.Show(false);
                car.Car.position = car.Depart.Position;
                car.Car.gameObject.SetActive(false);
            });
        }

        static void ShowCarAt(CarAnchors car, Vector3 position)
        {
            car.Car.position = position;
            car.Car.gameObject.SetActive(true);
        }

        static void MoveCar(Transform car, Vector3 from, Vector3 to, float progress)
        {
            car.position = Vector3.Lerp(from, to, StepTiming.Ease(progress));
        }

        /// <summary>The box rides from where it is to the target over the window.</summary>
        static void RideBox(Timeline timeline, BoxActor box, Vector3 target, TimeWindow window)
        {
            Vector3 origin = Vector3.zero;
            timeline.Call(window.Start, () => origin = box.WorldPosition);
            timeline.Add(window.Start, window.Duration, progress => box.SetWorld(Vector3.Lerp(origin, target, StepTiming.Ease(progress))));
        }

        /// <summary>The box leaves whatever carries it and flies to a (possibly moving) target.</summary>
        static void ReleaseAndRide(Timeline timeline, BoxActor box, Func<Vector3> target, TimeWindow window, Action released)
        {
            Vector3 origin = Vector3.zero;
            timeline.Call(window.Start, () =>
            {
                origin = box.WorldPosition;
                box.Detach();
                released();
            });
            timeline.Add(window.Start, window.Duration, progress => box.SetWorld(Vector3.Lerp(origin, target(), StepTiming.Ease(progress))));
        }

        /// <summary>The box flies to a robot's carry anchor and is parented there.</summary>
        static void PickUp(Timeline timeline, BoxActor box, Transform anchor, TimeWindow window)
        {
            Vector3 origin = Vector3.zero;
            timeline.Call(window.Start, () => origin = box.WorldPosition);
            timeline.Add(window.Start, window.Duration, progress => box.SetWorld(Vector3.Lerp(origin, anchor.position, StepTiming.Ease(progress))));
            timeline.Call(window.End, () => box.AttachTo(anchor));
        }
    }
}
