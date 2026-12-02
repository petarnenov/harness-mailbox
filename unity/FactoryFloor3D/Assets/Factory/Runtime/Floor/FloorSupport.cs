using UnityEngine;
using UnityEngine.Rendering;

namespace Factory.Floor
{
    internal enum CylinderAxis
    {
        X,
        Y,
        Z
    }

    internal static class Destroyer
    {
        public static void Dispose(Object target)
        {
            Dispose(target, Application.isPlaying, Object.Destroy);
        }

        internal static void Dispose(Object target, bool playing, System.Action<Object> destroyDeferred)
        {
            if (target == null)
            {
                return;
            }
            if (playing)
            {
                destroyDeferred(target);
            }
            else
            {
                Object.DestroyImmediate(target);
            }
        }
    }

    /// <summary>Converts floor-root local points to world space without exposing the root transform.</summary>
    internal sealed class AnchorSpace
    {
        readonly Transform root;

        public AnchorSpace(Transform root)
        {
            this.root = root;
        }

        public Vector3 Point(Vector3 local)
        {
            return root.TransformPoint(local);
        }

        public FloorAnchor Anchor(Vector3 local, float yawDegrees)
        {
            return new FloorAnchor(root.TransformPoint(local), root.eulerAngles.y + yawDegrees);
        }
    }

    /// <summary>Everything a lane part builder needs. Lane-local Z is relative to the belt axis.</summary>
    internal sealed class LaneContext
    {
        public LaneContext(Transform root, AnchorSpace space, FloorMaterials materials, int index)
        {
            Root = root;
            Space = space;
            Materials = materials;
            Index = index;
        }

        public Transform Root { get; }
        public AnchorSpace Space { get; }
        public FloorMaterials Materials { get; }
        public int Index { get; }
        public float Z => FloorMetrics.LaneZ(Index);

        public Vector3 Point(float x, float y, float localZ)
        {
            return Space.Point(new Vector3(x, y, Z + localZ));
        }

        public FloorAnchor Anchor(float x, float localZ, float yawDegrees)
        {
            return Space.Anchor(new Vector3(x, 0f, Z + localZ), yawDegrees);
        }
    }

    /// <summary>Collider-free primitives built from shared meshes.</summary>
    internal static class Shapes
    {
        static Mesh cube;
        static Mesh cylinder;
        static Mesh sphere;
        static Mesh horizontalQuad;

        public static Transform Box(Transform parent, string name, Vector3 center, Vector3 size, Material material)
        {
            return Box(parent, name, center, Quaternion.identity, size, material);
        }

        public static Transform Box(Transform parent, string name, Vector3 center, Quaternion rotation, Vector3 size, Material material)
        {
            return Create(parent, name, CubeMesh(), center, rotation, size, material);
        }

        public static Transform Cylinder(Transform parent, string name, Vector3 center, float diameter, float length, CylinderAxis axis, Material material)
        {
            Quaternion rotation = Quaternion.identity;
            if (axis == CylinderAxis.Z)
            {
                rotation = Quaternion.Euler(90f, 0f, 0f);
            }
            else if (axis == CylinderAxis.X)
            {
                rotation = Quaternion.Euler(0f, 0f, 90f);
            }
            return Create(parent, name, CylinderMesh(), center, rotation, new Vector3(diameter, length * 0.5f, diameter), material);
        }

        public static Transform Sphere(Transform parent, string name, Vector3 center, float diameter, Material material)
        {
            return Create(parent, name, SphereMesh(), center, Quaternion.identity, Vector3.one * diameter, material);
        }

        /// <summary>Upward-facing quad of the given size; u runs along +X, v along +Z.</summary>
        public static Transform FlatQuad(Transform parent, string name, Vector3 center, float sizeX, float sizeZ, Material material)
        {
            return Create(parent, name, HorizontalQuadMesh(), center, Quaternion.identity, new Vector3(sizeX, 1f, sizeZ), material);
        }

        public static void DisableShadows(Transform shape)
        {
            shape.GetComponent<MeshRenderer>().shadowCastingMode = ShadowCastingMode.Off;
        }

        static Transform Create(Transform parent, string name, Mesh mesh, Vector3 center, Quaternion rotation, Vector3 scale, Material material)
        {
            var shape = new GameObject(name);
            Transform transform = shape.transform;
            transform.SetParent(parent, false);
            transform.localPosition = center;
            transform.localRotation = rotation;
            transform.localScale = scale;
            shape.AddComponent<MeshFilter>().sharedMesh = mesh;
            shape.AddComponent<MeshRenderer>().sharedMaterial = material;
            return transform;
        }

        static Mesh CubeMesh()
        {
            if (cube == null)
            {
                cube = PrimitiveMesh(PrimitiveType.Cube);
            }
            return cube;
        }

        static Mesh CylinderMesh()
        {
            if (cylinder == null)
            {
                cylinder = PrimitiveMesh(PrimitiveType.Cylinder);
            }
            return cylinder;
        }

        static Mesh SphereMesh()
        {
            if (sphere == null)
            {
                sphere = PrimitiveMesh(PrimitiveType.Sphere);
            }
            return sphere;
        }

        static Mesh HorizontalQuadMesh()
        {
            if (horizontalQuad == null)
            {
                horizontalQuad = CreateHorizontalQuad();
            }
            return horizontalQuad;
        }

        static Mesh PrimitiveMesh(PrimitiveType type)
        {
            GameObject temporary = GameObject.CreatePrimitive(type);
            Mesh mesh = temporary.GetComponent<MeshFilter>().sharedMesh;
            Object.DestroyImmediate(temporary);
            return mesh;
        }

        static Mesh CreateHorizontalQuad()
        {
            var mesh = new Mesh { name = "FactoryFlatQuad" };
            mesh.vertices = new[]
            {
                new Vector3(-0.5f, 0f, -0.5f), new Vector3(-0.5f, 0f, 0.5f),
                new Vector3(0.5f, 0f, 0.5f), new Vector3(0.5f, 0f, -0.5f)
            };
            mesh.normals = new[] { Vector3.up, Vector3.up, Vector3.up, Vector3.up };
            var tangent = new Vector4(1f, 0f, 0f, -1f);
            mesh.tangents = new[] { tangent, tangent, tangent, tangent };
            mesh.uv = new[] { new Vector2(0f, 0f), new Vector2(0f, 1f), new Vector2(1f, 1f), new Vector2(1f, 0f) };
            mesh.triangles = new[] { 0, 1, 2, 0, 2, 3 };
            mesh.RecalculateBounds();
            return mesh;
        }
    }

    /// <summary>3D text through the legacy TextMesh component (no TextMeshPro dependency).</summary>
    internal static class Labels
    {
        const int FontSize = 64;

        public static TextMesh Create(Transform parent, string name, string text, Vector3 localPosition, float characterSize, Color color)
        {
            var holder = new GameObject(name);
            holder.transform.SetParent(parent, false);
            holder.transform.localPosition = localPosition;

            Font font = Resources.GetBuiltinResource<Font>("LegacyRuntime.ttf");
            var mesh = holder.AddComponent<TextMesh>();
            mesh.font = font;
            mesh.text = text;
            mesh.fontSize = FontSize;
            mesh.characterSize = characterSize;
            mesh.anchor = TextAnchor.MiddleCenter;
            mesh.alignment = TextAlignment.Center;
            mesh.color = color;
            holder.GetComponent<MeshRenderer>().sharedMaterial = font.material;
            return mesh;
        }

        public static string Trim(string label, int maxLength)
        {
            string text = label ?? string.Empty;
            if (text.Length <= maxLength)
            {
                return text;
            }
            return text.Substring(0, maxLength - 3) + "...";
        }
    }
}
