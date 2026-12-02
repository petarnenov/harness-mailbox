using System.Collections.Generic;
using UnityEngine;

namespace Factory.Robots
{
    /// <summary>Shared meshes: Unity primitive meshes plus generated rounded boxes, each built once.</summary>
    public static class RobotMeshes
    {
        const int RoundedBoxSegments = 4;

        static readonly Dictionary<PrimitiveType, Mesh> primitiveMeshes = new Dictionary<PrimitiveType, Mesh>();
        static readonly Dictionary<(int, int, int, int), Mesh> roundedBoxes = new Dictionary<(int, int, int, int), Mesh>();

        public static Mesh Sphere => Primitive(PrimitiveType.Sphere);

        /// <summary>Unit cylinder: radius 0.5, height 2 along Y.</summary>
        public static Mesh Cylinder => Primitive(PrimitiveType.Cylinder);

        /// <summary>Unit capsule: radius 0.5, height 2 along Y.</summary>
        public static Mesh Capsule => Primitive(PrimitiveType.Capsule);

        public static Mesh RoundedBox(Vector3 size, float radius)
        {
            var key = (Quantize(size.x), Quantize(size.y), Quantize(size.z), Quantize(radius));
            if (!roundedBoxes.TryGetValue(key, out Mesh mesh) || mesh == null)
            {
                mesh = CreateRoundedBox(size, radius, RoundedBoxSegments);
                roundedBoxes[key] = mesh;
            }
            return mesh;
        }

        public static Mesh CreateRoundedBox(Vector3 size, float radius, int segments)
        {
            Vector3 half = size * 0.5f;
            float maxRadius = Mathf.Min(half.x, Mathf.Min(half.y, half.z)) - 0.0005f;
            float corner = Mathf.Clamp(radius, 0.0005f, Mathf.Max(0.0005f, maxRadius));
            Vector3 inner = half - Vector3.one * corner;
            int cells = Mathf.Max(1, segments);
            var vertices = new List<Vector3>();
            var normals = new List<Vector3>();
            var uvs = new List<Vector2>();
            var triangles = new List<int>();

            foreach (Vector3 axis in new[] { Vector3.right, Vector3.left, Vector3.up, Vector3.down, Vector3.forward, Vector3.back })
            {
                AddFace(axis, half, inner, corner, cells, vertices, normals, uvs, triangles);
            }

            var mesh = new Mesh { name = "RobotRoundedBox", hideFlags = HideFlags.DontSave };
            mesh.SetVertices(vertices);
            mesh.SetNormals(normals);
            mesh.SetUVs(0, uvs);
            mesh.SetTriangles(triangles, 0);
            mesh.RecalculateBounds();
            return mesh;
        }

        static void AddFace(Vector3 axis, Vector3 half, Vector3 inner, float corner, int cells,
            List<Vector3> vertices, List<Vector3> normals, List<Vector2> uvs, List<int> triangles)
        {
            Vector3 uAxis = Mathf.Abs(axis.y) > 0.5f ? Vector3.forward : Vector3.up;
            Vector3 vAxis = Vector3.Cross(axis, uAxis);
            bool flip = Vector3.Dot(Vector3.Cross(uAxis, vAxis), axis) > 0f;
            int first = vertices.Count;

            for (int row = 0; row <= cells; row++)
            {
                for (int column = 0; column <= cells; column++)
                {
                    float u = column / (float)cells * 2f - 1f;
                    float v = row / (float)cells * 2f - 1f;
                    Vector3 onCube = Vector3.Scale(axis + uAxis * u + vAxis * v, half);
                    Vector3 core = new Vector3(
                        Mathf.Clamp(onCube.x, -inner.x, inner.x),
                        Mathf.Clamp(onCube.y, -inner.y, inner.y),
                        Mathf.Clamp(onCube.z, -inner.z, inner.z));
                    Vector3 direction = onCube - core;
                    Vector3 normal = direction.sqrMagnitude < 1e-10f ? axis : direction.normalized;
                    vertices.Add(core + normal * corner);
                    normals.Add(normal);
                    uvs.Add(new Vector2(column / (float)cells, row / (float)cells));
                }
            }

            for (int row = 0; row < cells; row++)
            {
                for (int column = 0; column < cells; column++)
                {
                    int a = first + row * (cells + 1) + column;
                    int b = a + 1;
                    int c = a + cells + 1;
                    int d = c + 1;
                    AddTriangle(triangles, a, c, b, flip);
                    AddTriangle(triangles, b, c, d, flip);
                }
            }
        }

        static void AddTriangle(List<int> triangles, int a, int b, int c, bool flip)
        {
            triangles.Add(a);
            triangles.Add(flip ? c : b);
            triangles.Add(flip ? b : c);
        }

        static int Quantize(float value)
        {
            return Mathf.RoundToInt(value * 10000f);
        }

        static Mesh Primitive(PrimitiveType type)
        {
            if (!primitiveMeshes.TryGetValue(type, out Mesh mesh) || mesh == null)
            {
                mesh = ExtractPrimitiveMesh(type);
                primitiveMeshes[type] = mesh;
            }
            return mesh;
        }

        static Mesh ExtractPrimitiveMesh(PrimitiveType type)
        {
            GameObject temporary = GameObject.CreatePrimitive(type);
            Mesh mesh = temporary.GetComponent<MeshFilter>().sharedMesh;
            temporary.SetActive(false);
            if (Application.isPlaying)
            {
                Object.Destroy(temporary);
            }
            else
            {
                Object.DestroyImmediate(temporary);
            }
            return mesh;
        }
    }
}
