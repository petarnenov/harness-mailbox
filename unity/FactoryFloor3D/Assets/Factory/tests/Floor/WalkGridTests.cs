using System.Collections.Generic;
using System.Linq;
using Factory.Floor;
using NUnit.Framework;
using UnityEngine;

namespace Factory.Tests.Floor
{
    public sealed class WalkGridTests
    {
        static readonly Bounds Area = new Bounds(new Vector3(5f, 1f, 5f), new Vector3(10f, 2f, 10f));
        static readonly Bounds Pillar = new Bounds(new Vector3(5f, 1f, 5f), new Vector3(1f, 2f, 4f));
        readonly List<GameObject> created = new List<GameObject>();

        [TearDown]
        public void DestroyCreated()
        {
            foreach (GameObject item in created)
            {
                Object.DestroyImmediate(item);
            }
            created.Clear();
        }

        static float Length(IReadOnlyList<Vector3> path)
        {
            float length = 0f;
            for (int index = 1; index < path.Count; index++)
            {
                length += Vector3.Distance(path[index - 1], path[index]);
            }
            return length;
        }

        [Test]
        public void AWalkGoesAroundAStandingObjectAndKeepsTheBodyRadiusFromIt()
        {
            WalkGrid grid = WalkGrid.Build(Area, new[] { Pillar });
            var from = new Vector3(1f, 0f, 5f);
            var to = new Vector3(9f, 0f, 5f);

            Vector3[] path = grid.FindPath(from, to, null);

            Assert.AreEqual(from, path[0]);
            Assert.Less(Vector3.Distance(to, path[path.Length - 1]), WalkGrid.CellSize);
            Assert.Greater(path.Length, 2, "it has to turn round the pillar");
            Clearance.AssertWalkIsClear(path, new[] { Pillar }, new Vector3[0], "the walk");
            Assert.Less(Length(path), 14f, "the detour is short");
        }

        [Test]
        public void AFreeStraightLineIsWalkedWithoutTurns()
        {
            WalkGrid grid = WalkGrid.Build(Area, new Bounds[0]);

            Vector3[] path = grid.FindPath(new Vector3(1f, 0f, 1f), new Vector3(8f, 0f, 1f), null);

            Assert.LessOrEqual(path.Length, 3);
        }

        [Test]
        public void AWalkerKeepsAwayFromOtherPostsButMayLeaveItsOwn()
        {
            WalkGrid grid = WalkGrid.Build(Area, new Bounds[0]);
            var me = new object();
            var other = new object();
            var myPost = new Vector3(1f, 0f, 5f);
            var otherPost = new Vector3(5f, 0f, 5f);
            grid.AddPost(me, myPost);
            grid.AddPost(other, otherPost);

            Vector3[] path = grid.FindPath(myPost, new Vector3(9f, 0f, 5f), me);

            Assert.IsTrue(grid.IsFree(myPost, me), "its own post does not block it");
            Assert.IsFalse(grid.IsFree(myPost, other), "but blocks everyone else");
            Clearance.AssertWalkIsClear(path, new Bounds[0], new[] { otherPost }, "the walk");
        }

        [Test]
        public void AWalkToAnotherRobotsPostEndsBesideIt()
        {
            WalkGrid grid = WalkGrid.Build(Area, new Bounds[0]);
            var post = new Vector3(5f, 0f, 5f);
            grid.AddPost("crew", post);

            Vector3[] path = grid.FindPath(new Vector3(1f, 0f, 5f), post, "visitor");
            Vector3 end = path[path.Length - 1];

            Assert.GreaterOrEqual(Vector3.Distance(end, post), WalkGrid.PostRadius);
            Assert.Less(Vector3.Distance(end, post), WalkGrid.PostRadius + 2f * WalkGrid.CellSize);
        }

        [Test]
        public void ATargetInsideAnObjectGivesTheNearestFreeSpot()
        {
            WalkGrid grid = WalkGrid.Build(Area, new[] { Pillar });

            Vector3[] path = grid.FindPath(new Vector3(1f, 0f, 5f), Pillar.center, null);
            Vector3 end = path[path.Length - 1];

            Assert.GreaterOrEqual(Clearance.DistanceToObject(end, Pillar), WalkGrid.BodyRadius);
            Assert.Less(Clearance.DistanceToObject(end, Pillar), WalkGrid.BodyRadius + 2f * WalkGrid.CellSize);
            Assert.Less(end.x, Pillar.center.x, "on the side it came from");
        }

        [Test]
        public void AStartInsideAnObjectStepsOutFirst()
        {
            WalkGrid grid = WalkGrid.Build(Area, new[] { Pillar });
            var from = new Vector3(4.6f, 0f, 5f);

            Vector3[] path = grid.FindPath(from, new Vector3(1f, 0f, 5f), null);

            Assert.AreEqual(from, path[0]);
            Assert.IsTrue(grid.IsFree(path[1], null));
        }

        [Test]
        public void AWalledOffTargetGivesTheNearestReachableSpot()
        {
            var walls = new[]
            {
                new Bounds(new Vector3(7f, 1f, 5f), new Vector3(0.2f, 2f, 10f))
            };
            WalkGrid grid = WalkGrid.Build(Area, walls);

            Vector3[] path = grid.FindPath(new Vector3(1f, 0f, 5f), new Vector3(9f, 0f, 5f), null);
            Vector3 end = path[path.Length - 1];

            Assert.Less(end.x, 7f, "it stays on its side of the wall");
            Assert.Greater(end.x, 7f - 0.1f - WalkGrid.BodyRadius - 2f * WalkGrid.CellSize, "as close as it gets");
        }

        [Test]
        public void WithoutAnyFreeCellTheWalkIsTheStraightLine()
        {
            WalkGrid grid = WalkGrid.Build(Area, new[] { new Bounds(Area.center, Area.size * 2f) });
            var from = new Vector3(1f, 0f, 1f);
            var to = new Vector3(9f, 0f, 9f);

            Assert.AreEqual(new[] { from, to }, grid.FindPath(from, to, null));
        }

        GameObject Box(Transform parent, string name, Vector3 centre, Vector3 size)
        {
            GameObject box = GameObject.CreatePrimitive(PrimitiveType.Cube);
            box.name = name;
            box.transform.SetParent(parent, false);
            box.transform.localPosition = centre;
            box.transform.localScale = size;
            return box;
        }

        [Test]
        public void StandingObjectsAreTheRenderersBetweenTheFloorAndHeadHeightExceptTheArmchairAndTheDoor()
        {
            var root = new GameObject("Root");
            created.Add(root);
            Box(root.transform, "Desk", new Vector3(0f, 0.4f, 0f), new Vector3(1f, 0.8f, 1f));
            Box(root.transform, "FloorLine", new Vector3(2f, 0.01f, 0f), new Vector3(1f, 0.02f, 1f));
            Box(root.transform, "HighSign", new Vector3(4f, 2.5f, 0f), new Vector3(1f, 0.5f, 1f));
            Box(new GameObject(OfficeParts.Armchair).transform, "Seat", Vector3.zero, Vector3.one).transform.parent.SetParent(root.transform, false);
            Box(new GameObject(OfficeParts.DoorLeaf).transform, "Glass", Vector3.zero, Vector3.one).transform.parent.SetParent(root.transform, false);
            Box(root.transform, "Hidden", new Vector3(6f, 0.5f, 0f), Vector3.one).SetActive(false);

            List<Bounds> found = WalkGrid.StandingObjects(root.transform).ToList();

            Assert.AreEqual(1, found.Count);
            Assert.AreEqual(0f, Vector3.Distance(new Vector3(0f, 0.4f, 0f), found[0].center), 1e-4f);
        }
    }
}
