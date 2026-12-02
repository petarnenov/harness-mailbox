using System.Collections.Generic;
using System.Linq;
using NUnit.Framework;
using UnityEngine;

namespace Factory.Tests
{
    /// <summary>
    /// Checks that a walk keeps clear of standing objects and of other robots' posts, sampled every few centimetres.
    /// The objects are gathered here independently of the planner: every visible renderer that is neither flat on the
    /// floor nor above a robot's head, except the armchair and the sliding office door leaves.
    /// </summary>
    internal static class Clearance
    {
        public const float ObjectMargin = 0.3f;
        public const float RobotMargin = 0.6f;
        const float SampleStep = 0.05f;

        public static List<Bounds> StandingObjects(Transform root)
        {
            return root.GetComponentsInChildren<Renderer>(false)
                .Where(renderer => renderer.enabled && renderer.bounds.max.y > 0.1f && renderer.bounds.min.y < 1.7f)
                .Where(renderer => !UnderPassablePart(renderer.transform, root))
                .Select(renderer => renderer.bounds)
                .ToList();
        }

        static bool UnderPassablePart(Transform part, Transform root)
        {
            for (Transform node = part; node != null && node != root; node = node.parent)
            {
                if (node.name == "Armchair" || node.name == "OfficeDoorLeaf")
                {
                    return true;
                }
            }
            return false;
        }

        public static void AssertWalkIsClear(IReadOnlyList<Vector3> walk, IReadOnlyList<Bounds> objects, IEnumerable<Vector3> otherPosts, string what)
        {
            List<Vector3> posts = otherPosts.ToList();
            List<Bounds> near = objects.Where(bounds => NearWalk(bounds, walk)).ToList();
            for (int index = 1; index < walk.Count; index++)
            {
                Vector3 from = walk[index - 1];
                Vector3 to = walk[index];
                int samples = Mathf.Max(1, Mathf.CeilToInt(Flat(to - from).magnitude / SampleStep));
                for (int sample = 0; sample <= samples; sample++)
                {
                    Vector3 point = Vector3.Lerp(from, to, sample / (float)samples);
                    foreach (Bounds bounds in near)
                    {
                        Assert.GreaterOrEqual(DistanceToObject(point, bounds), ObjectMargin, what + " touches an object at " + point + " (object " + bounds + ")");
                    }
                    foreach (Vector3 post in posts)
                    {
                        Assert.GreaterOrEqual(Flat(point - post).magnitude, RobotMargin, what + " walks into the robot at " + post + " (at " + point + ")");
                    }
                }
            }
        }

        public static float DistanceToObject(Vector3 point, Bounds bounds)
        {
            float dx = Mathf.Max(bounds.min.x - point.x, 0f, point.x - bounds.max.x);
            float dz = Mathf.Max(bounds.min.z - point.z, 0f, point.z - bounds.max.z);
            return Mathf.Sqrt(dx * dx + dz * dz);
        }

        static bool NearWalk(Bounds bounds, IReadOnlyList<Vector3> walk)
        {
            float minX = walk.Min(point => point.x) - 1f;
            float maxX = walk.Max(point => point.x) + 1f;
            float minZ = walk.Min(point => point.z) - 1f;
            float maxZ = walk.Max(point => point.z) + 1f;
            return bounds.max.x > minX && bounds.min.x < maxX && bounds.max.z > minZ && bounds.min.z < maxZ;
        }

        static Vector3 Flat(Vector3 vector)
        {
            return new Vector3(vector.x, 0f, vector.z);
        }
    }
}
