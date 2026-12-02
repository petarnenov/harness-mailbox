using System;
using System.Collections.Generic;
using UnityEngine;

namespace Factory.Robots
{
    /// <summary>URP/Lit PBR materials, cached per kind and colour so robots of one role share them.</summary>
    public static class RobotMaterials
    {
        public const string LitShaderName = "Universal Render Pipeline/Lit";
        public const float PaintMetallic = 0.7f;
        public const float PaintSmoothness = 0.55f;
        public const float JointMetallic = 1f;
        public const float JointSmoothness = 0.7f;
        const float EmissionIntensity = 2.5f;

        static readonly int BaseColorId = Shader.PropertyToID("_BaseColor");
        static readonly int MetallicId = Shader.PropertyToID("_Metallic");
        static readonly int SmoothnessId = Shader.PropertyToID("_Smoothness");
        static readonly int EmissionColorId = Shader.PropertyToID("_EmissionColor");

        static readonly Dictionary<(MaterialKind, int), Material> cache = new Dictionary<(MaterialKind, int), Material>();

        enum MaterialKind
        {
            Paint,
            Joint,
            Rubber,
            Glass,
            Emissive,
            Prop
        }

        public static Material Paint(Color color)
        {
            return Cached(MaterialKind.Paint, color, () => Create("RobotPaint", color, PaintMetallic, PaintSmoothness));
        }

        public static Material Joint()
        {
            return Cached(MaterialKind.Joint, new Color(0.16f, 0.17f, 0.19f), () =>
                Create("RobotJoint", new Color(0.16f, 0.17f, 0.19f), JointMetallic, JointSmoothness));
        }

        public static Material Rubber()
        {
            return Cached(MaterialKind.Rubber, Color.black, () => Create("RobotRubber", new Color(0.02f, 0.02f, 0.02f), 0f, 0.25f));
        }

        public static Material VisorGlass()
        {
            return Cached(MaterialKind.Glass, Color.black, () => Create("RobotVisor", new Color(0.02f, 0.03f, 0.04f), 0.9f, 0.9f));
        }

        public static Material Emissive(Color emission)
        {
            return Cached(MaterialKind.Emissive, emission, () =>
            {
                Material material = Create("RobotEmissive", new Color(emission.r * 0.3f, emission.g * 0.3f, emission.b * 0.3f, 1f), 0f, 0.6f);
                material.EnableKeyword("_EMISSION");
                material.SetColor(EmissionColorId, emission * EmissionIntensity);
                material.globalIlluminationFlags = MaterialGlobalIlluminationFlags.RealtimeEmissive;
                return material;
            });
        }

        public static Material Prop(Color color)
        {
            return Cached(MaterialKind.Prop, color, () => Create("RobotProp", color, 0f, 0.3f));
        }

        static Material Cached(MaterialKind kind, Color color, Func<Material> create)
        {
            var key = (kind, Pack(color));
            if (!cache.TryGetValue(key, out Material material) || material == null)
            {
                material = create();
                cache[key] = material;
            }
            return material;
        }

        static int Pack(Color color)
        {
            Color32 c = color;
            return (c.r << 24) | (c.g << 16) | (c.b << 8) | c.a;
        }

        static Material Create(string name, Color baseColor, float metallic, float smoothness)
        {
            var material = new Material(FindLitShader())
            {
                name = name,
                hideFlags = HideFlags.DontSave
            };
            material.SetColor(BaseColorId, baseColor);
            material.SetFloat(MetallicId, metallic);
            material.SetFloat(SmoothnessId, smoothness);
            return material;
        }

        static Shader FindLitShader()
        {
            Shader shader = Shader.Find(LitShaderName);
            if (shader != null)
            {
                return shader;
            }
            Debug.LogWarning("RobotMaterials: URP/Lit shader not found; using the error shader.");
            shader = Shader.Find("Hidden/InternalErrorShader");
            if (shader == null)
            {
                throw new InvalidOperationException("No usable shader for robot materials.");
            }
            return shader;
        }
    }
}
