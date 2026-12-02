using System;
using System.Collections.Generic;
using Factory.Data;
using Factory.Floor;
using UnityEngine;

namespace Factory.Choreography
{
    /// <summary>
    /// Lane status loops: working stations animate their robots and a bobbing glyph, waiting shows an envelope,
    /// blocked shows a padlock. Refresh follows the box state; Tick animates.
    /// </summary>
    internal sealed class StatusPresenter : IDisposable
    {
        sealed class LoopVisual
        {
            public string Key;
            public LoopKind Kind;
            public GameObject Root;
            public Vector3 Post;
            public Vector3 Spot;
            public float Time;
        }

        readonly FactoryScene scene;
        readonly Dictionary<string, LoopVisual> visuals = new Dictionary<string, LoopVisual>();

        public StatusPresenter(FactoryScene scene)
        {
            this.scene = scene;
        }

        /// <summary>Rebuilds the loops for the boxes on the belts, leaving out the box a running step handles itself.</summary>
        public void Refresh(IReadOnlyList<FactoryBoxState> state, string excludedTaskId)
        {
            var wanted = new HashSet<string>();
            var working = new HashSet<int>();
            var facing = new Dictionary<int, Vector3>();

            foreach (FactoryBoxState entry in state)
            {
                if (!entry.Station.HasValue || !entry.Slot.HasValue || entry.TaskId == excludedTaskId)
                {
                    continue;
                }
                int laneIndex = scene.LaneIndex(entry.LaneId);
                FactoryBox record = scene.Record(entry.TaskId);
                if (laneIndex < 0 || record == null)
                {
                    continue;
                }

                int station = entry.Station.Value;
                int stationKey = laneIndex * FloorMetrics.StationCount + station;
                Vector3 spot = scene.SpotFor(laneIndex, station, entry.Slot.Value);
                if (!facing.ContainsKey(stationKey))
                {
                    facing[stationKey] = spot;
                }

                LoopKind kind = StatusLoops.Select(scene.Plan.Lanes[laneIndex], record, scene.Replaying);
                if (kind == LoopKind.None)
                {
                    continue;
                }
                if (kind == LoopKind.Work)
                {
                    working.Add(stationKey);
                }
                wanted.Add(entry.TaskId);
                Ensure(entry.TaskId, kind, laneIndex, station, spot);
            }

            RemoveUnwanted(wanted);
            PoseRobots(working, facing);
        }

        public void Tick(float deltaSeconds, float cameraYawDegrees)
        {
            Quaternion toCamera = Quaternion.Euler(0f, cameraYawDegrees, 0f);
            foreach (LoopVisual visual in visuals.Values)
            {
                visual.Time += deltaSeconds;
                Transform transform = visual.Root.transform;
                transform.position = StatusLoops.GlyphPosition(visual.Kind, visual.Time, visual.Post, visual.Spot);
                transform.rotation = toCamera;
                transform.localScale = visual.Kind == LoopKind.Waiting ? Vector3.one * StatusLoops.PulseScale(visual.Time) : Vector3.one;
            }
        }

        public void Dispose()
        {
            foreach (LoopVisual visual in visuals.Values)
            {
                ChoreoShapes.Dispose(visual.Root);
            }
            visuals.Clear();
        }

        void Ensure(string taskId, LoopKind kind, int laneIndex, int station, Vector3 spot)
        {
            string key = kind + ":" + station + ":" + spot.x.ToString("F2") + ":" + spot.y.ToString("F2") + ":" + spot.z.ToString("F2");
            if (visuals.TryGetValue(taskId, out LoopVisual existing))
            {
                if (existing.Key == key)
                {
                    return;
                }
                ChoreoShapes.Dispose(existing.Root);
            }
            Vector3 post = scene.Cast.Lanes[laneIndex].Lead(station).Home + Vector3.up * StatusLoops.WorkerPostHeight;
            visuals[taskId] = new LoopVisual
            {
                Key = key,
                Kind = kind,
                Root = GlyphFactory.Build(kind, station, scene.CastRoot),
                Post = post,
                Spot = spot
            };
        }

        void RemoveUnwanted(HashSet<string> wanted)
        {
            var stale = new List<string>();
            foreach (string taskId in visuals.Keys)
            {
                if (!wanted.Contains(taskId))
                {
                    stale.Add(taskId);
                }
            }
            foreach (string taskId in stale)
            {
                ChoreoShapes.Dispose(visuals[taskId].Root);
                visuals.Remove(taskId);
            }
        }

        void PoseRobots(HashSet<int> working, Dictionary<int, Vector3> facing)
        {
            foreach (LaneCast lane in scene.Cast.Lanes)
            {
                for (int station = 0; station < lane.StationRobots.Length; station++)
                {
                    int stationKey = lane.Index * FloorMetrics.StationCount + station;
                    foreach (RobotActor robot in lane.StationRobots[station])
                    {
                        PoseRobot(robot, station, working.Contains(stationKey), facing, stationKey);
                    }
                }
            }
        }

        static void PoseRobot(RobotActor robot, int station, bool isWorking, Dictionary<int, Vector3> facing, int stationKey)
        {
            if (isWorking)
            {
                robot.StandWork(StatusLoops.WorkStation(station));
            }
            else
            {
                robot.StandIdle();
            }
            if (facing.TryGetValue(stationKey, out Vector3 spot))
            {
                robot.FaceToward(spot);
            }
            else
            {
                robot.FaceHome();
            }
        }
    }
}
