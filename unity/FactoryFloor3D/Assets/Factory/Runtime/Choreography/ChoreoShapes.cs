using Factory.Robots;
using UnityEngine;
using UnityEngine.Rendering;

namespace Factory.Choreography
{
    /// <summary>Collider-free primitives on the shared robot meshes and cached robot materials.</summary>
    internal static class ChoreoShapes
    {
        static Mesh cube;

        public static Mesh Cube
        {
            get
            {
                if (cube == null)
                {
                    cube = RobotMeshes.RoundedBox(Vector3.one, 0.02f);
                }
                return cube;
            }
        }

        public static Material Prop(float red, float green, float blue)
        {
            return RobotMaterials.Prop(new Color(red, green, blue));
        }

        public static Material Glow(float red, float green, float blue)
        {
            return RobotMaterials.Emissive(new Color(red, green, blue));
        }

        public static Transform Block(Transform parent, string name, Material material, Vector3 localPosition, Vector3 size)
        {
            return Block(parent, name, material, localPosition, Quaternion.identity, size);
        }

        public static Transform Block(Transform parent, string name, Material material, Vector3 localPosition, Quaternion localRotation, Vector3 size)
        {
            return Add(parent, name, Cube, material, localPosition, localRotation, size);
        }

        /// <summary>A flat disc whose axis points along the local Z axis.</summary>
        public static Transform Disc(Transform parent, string name, Material material, Vector3 localPosition, float diameter, float thickness)
        {
            Vector3 scale = new Vector3(diameter, thickness * 0.5f, diameter);
            return Add(parent, name, RobotMeshes.Cylinder, material, localPosition, Quaternion.Euler(90f, 0f, 0f), scale);
        }

        public static Transform Add(Transform parent, string name, Mesh mesh, Material material, Vector3 localPosition, Quaternion localRotation, Vector3 localScale)
        {
            var part = new GameObject(name);
            Transform transform = part.transform;
            transform.SetParent(parent, false);
            transform.localPosition = localPosition;
            transform.localRotation = localRotation;
            transform.localScale = localScale;
            part.AddComponent<MeshFilter>().sharedMesh = mesh;
            MeshRenderer renderer = part.AddComponent<MeshRenderer>();
            renderer.sharedMaterial = material;
            renderer.shadowCastingMode = ShadowCastingMode.On;
            renderer.receiveShadows = true;
            return transform;
        }

        public static TextMesh Text(Transform parent, string name, string text, Vector3 localPosition, Quaternion localRotation, float characterSize, Color color)
        {
            var holder = new GameObject(name);
            holder.transform.SetParent(parent, false);
            holder.transform.localPosition = localPosition;
            holder.transform.localRotation = localRotation;

            Font font = Resources.GetBuiltinResource<Font>("LegacyRuntime.ttf");
            var mesh = holder.AddComponent<TextMesh>();
            mesh.font = font;
            mesh.text = text;
            mesh.fontSize = 64;
            mesh.characterSize = characterSize;
            mesh.anchor = TextAnchor.MiddleCenter;
            mesh.alignment = TextAlignment.Center;
            mesh.color = color;
            holder.GetComponent<MeshRenderer>().sharedMaterial = font.material;
            return mesh;
        }

        public static void Dispose(Object target)
        {
            if (target == null)
            {
                return;
            }
            if (Application.isPlaying)
            {
                Object.Destroy(target);
            }
            else
            {
                Object.DestroyImmediate(target);
            }
        }
    }
}
