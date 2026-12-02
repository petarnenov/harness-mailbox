using System.Collections.Generic;
using Factory.Data;
using Factory.Floor;
using Factory.Robots;
using UnityEngine;

namespace Factory.Choreography
{
    /// <summary>The robots of one lane.</summary>
    internal sealed class LaneCast
    {
        public LaneCast(int index, LaneAnchors anchors)
        {
            Index = index;
            Anchors = anchors;
        }

        public int Index { get; }
        public LaneAnchors Anchors { get; }
        public RobotActor[][] StationRobots { get; set; }
        public RobotActor InspectorG1 { get; set; }
        public RobotActor InspectorG2 { get; set; }
        public RobotActor ProductOwner { get; set; }
        public RobotActor Driver { get; set; }

        public RobotActor Lead(int station)
        {
            return StationRobots[station][0];
        }

        public IEnumerable<RobotActor> All()
        {
            foreach (RobotActor[] crew in StationRobots)
            {
                foreach (RobotActor robot in crew)
                {
                    yield return robot;
                }
            }
            yield return InspectorG1;
            yield return InspectorG2;
            yield return ProductOwner;
            yield return Driver;
        }
    }

    /// <summary>Everyone on the floor: one cast per lane, the shared office owner and its secretary.</summary>
    internal sealed class FactoryCast
    {
        /// <summary>Pose key of the office owner resting in its armchair.</summary>
        public const string SeatedKey = "seated";

        public List<LaneCast> Lanes { get; } = new List<LaneCast>();
        public RobotActor OfficeOwner { get; set; }
        /// <summary>The owner's human secretary; she has no post and is only on the floor during a visit.</summary>
        public RobotActor Secretary { get; set; }

        /// <summary>Everyone who stands at a post when not walking: all but the secretary.</summary>
        public IEnumerable<RobotActor> Posted()
        {
            foreach (RobotActor robot in All())
            {
                if (robot != Secretary)
                {
                    yield return robot;
                }
            }
        }

        public IEnumerable<RobotActor> All()
        {
            foreach (LaneCast lane in Lanes)
            {
                foreach (RobotActor robot in lane.All())
                {
                    yield return robot;
                }
            }
            if (OfficeOwner != null)
            {
                yield return OfficeOwner;
            }
            if (Secretary != null)
            {
                yield return Secretary;
            }
        }

        public void SetClock(float speed, bool running)
        {
            foreach (RobotActor robot in All())
            {
                robot.SetClock(speed, running);
            }
        }

        public void Tick(float deltaSeconds)
        {
            foreach (RobotActor robot in All())
            {
                robot.Tick(deltaSeconds);
            }
        }
    }

    internal static class CastBuilder
    {
        static readonly Vector3 DriverSeat = new Vector3(-0.28f, 0.45f, 0.05f);
        const float DriverScale = 0.6f;
        const string OfficeDetail = "Office";

        public static FactoryCast Build(IReadOnlyList<FactoryLane> lanes, FloorLayoutResult floor, Transform parent)
        {
            var cast = new FactoryCast();
            for (int index = 0; index < lanes.Count; index++)
            {
                cast.Lanes.Add(BuildLane(index, CastRoles.LaneLabel(lanes[index]), floor, parent));
            }
            if (floor.Office != null)
            {
                FloorAnchor desk = floor.Office.Desk;
                cast.OfficeOwner = RobotActor.Create(RobotRole.OfficeOwner, parent, desk.Position, desk.YawDegrees, OfficeDetail);
                cast.OfficeOwner.SetRestPose(FactoryCast.SeatedKey, RobotPoses.Sit);
                FloorAnchor entrance = floor.Office.Entrance;
                cast.Secretary = RobotActor.Create(RobotRole.Secretary, parent, entrance.Position, entrance.YawDegrees, OfficeDetail);
            }
            return cast;
        }

        static LaneCast BuildLane(int index, string label, FloorLayoutResult floor, Transform parent)
        {
            LaneAnchors anchors = floor.Lanes[index];
            var lane = new LaneCast(index, anchors);
            lane.StationRobots = BuildStations(anchors, label, floor, parent);
            lane.InspectorG1 = Spawn(RobotRole.Inspector, anchors.G1.Inspector, Vector3.zero, parent, label);
            lane.InspectorG2 = Spawn(RobotRole.Inspector, anchors.G2.Inspector, Vector3.zero, parent, label);
            lane.ProductOwner = Spawn(RobotRole.ProductOwner, anchors.InGate.Stand, Vector3.zero, parent, label);
            lane.ProductOwner.Stand("fidget", time => RobotPoses.Idle(time * 2.5f));
            lane.Driver = Spawn(RobotRole.Driver, anchors.Car.Parked, Vector3.zero, parent, label);
            lane.Driver.MountOn(anchors.Car.Car, DriverSeat, DriverScale);
            return lane;
        }

        static RobotActor[][] BuildStations(LaneAnchors anchors, string label, FloorLayoutResult floor, Transform parent)
        {
            var stations = new RobotActor[FloorMetrics.StationCount][];
            for (int station = 0; station < stations.Length; station++)
            {
                IReadOnlyList<RobotRole> roles = CastRoles.StationRoles(station);
                float[] offsets = CastRoles.StationOffsets(roles.Count);
                stations[station] = new RobotActor[roles.Count];
                for (int crew = 0; crew < roles.Count; crew++)
                {
                    Vector3 along = floor.Root.right * offsets[crew];
                    stations[station][crew] = Spawn(roles[crew], anchors.GetStationAnchor(station), along, parent, label);
                }
            }
            return stations;
        }

        static RobotActor Spawn(RobotRole role, FloorAnchor anchor, Vector3 offset, Transform parent, string detail)
        {
            return RobotActor.Create(role, parent, anchor.Position + offset, anchor.YawDegrees, detail);
        }
    }
}
