using System;
using System.Collections.Generic;
using UnityEngine;
using UnityEngine.Rendering;
using Object = UnityEngine.Object;

namespace Factory.Floor
{
    /// <summary>URP/Lit PBR materials and their generated textures. Owns and destroys everything it creates.</summary>
    internal sealed class FloorMaterials : IDisposable
    {
        const string LitShaderName = "Universal Render Pipeline/Lit";
        const string FallbackShaderName = "Universal Render Pipeline/Unlit";
        const int TextureSize = 256;
        const float BeltTileMetres = 0.5f;

        static readonly Color[] PadColors =
        {
            Rgb(0x5b8def), Rgb(0x4fb286), Rgb(0x9a7bd8), Rgb(0xe28a4f)
        };

        readonly List<Object> owned = new List<Object>();
        readonly Shader lit;

        public FloorMaterials(FloorTheme theme)
        {
            lit = Shader.Find(LitShaderName);
            if (lit == null)
            {
                lit = Shader.Find(FallbackShaderName);
            }
            if (lit == null)
            {
                throw new InvalidOperationException("URP Lit shader is not available");
            }

            Concrete = CreateConcrete();
            WallPaint = CreateLit("Wall", Color.white, 0f, 0.25f);
            Steel = CreateBrushedSteel();
            DarkMetal = CreateLit("DarkMetal", Rgb(0x2b3138), 0.8f, 0.45f);
            SafetyYellow = CreateLit("SafetyYellow", Rgb(0xffc800), 0f, 0.35f);
            Hazard = CreateHazard();
            Glass = CreateGlass("Glass", new Color(0.7f, 0.85f, 0.95f, 0.18f));
            TintedGlass = CreateGlass("TintedGlass", new Color(0.1f, 0.14f, 0.18f, 0.55f));
            Plastic = CreateLit("Plastic", Rgb(0x1d2127), 0f, 0.6f);
            Wood = CreateLit("Wood", Rgb(0x9b7a52), 0f, 0.3f);
            Screen = CreateEmissive("Screen", Rgb(0x2a4a63), Rgb(0x59c0d4), 1.6f);
            ScannerBeam = CreateEmissive("ScannerBeam", Rgb(0x103018), Rgb(0x3dff7a), 2.5f);
            Asphalt = CreateLit("Asphalt", Rgb(0x2a2c30), 0f, 0.15f);
            RoadPaint = CreateLit("RoadPaint", Rgb(0xe8e8e0), 0f, 0.3f);
            Rubber = CreateLit("Rubber", Rgb(0x121212), 0f, 0.15f);
            CarPaint = CreateLit("CarPaint", Rgb(0x4f7fd6), 0.6f, 0.8f);
            MoneyGreen = CreateLit("MoneyBox", Rgb(0x2f8f5b), 0f, 0.4f);
            BoothFloor = CreateLit("BoothFloor", Rgb(0xd8dde3), 0f, 0.5f);

            ApplyTheme(theme);
        }

        public Material Concrete { get; }
        public Material WallPaint { get; }
        public Material Steel { get; }
        public Material DarkMetal { get; }
        public Material SafetyYellow { get; }
        public Material Hazard { get; }
        public Material Glass { get; }
        public Material TintedGlass { get; }
        public Material Plastic { get; }
        public Material Wood { get; }
        public Material Screen { get; }
        public Material ScannerBeam { get; }
        public Material Asphalt { get; }
        public Material RoadPaint { get; }
        public Material Rubber { get; }
        public Material CarPaint { get; }
        public Material MoneyGreen { get; }
        public Material BoothFloor { get; }

        public Material PadFor(int stationIndex)
        {
            return CreateLit("Pad" + stationIndex, PadColors[stationIndex], 0f, 0.3f);
        }

        public static float BeltTilesPerMetre => 1f / BeltTileMetres;

        public void ApplyTheme(FloorTheme theme)
        {
            bool dark = theme == FloorTheme.Dark;
            Concrete.SetColor("_BaseColor", dark ? new Color(0.55f, 0.56f, 0.60f) : new Color(0.80f, 0.80f, 0.78f));
            WallPaint.SetColor("_BaseColor", dark ? new Color(0.30f, 0.34f, 0.40f) : new Color(0.86f, 0.88f, 0.90f));
        }

        /// <summary>A rubber belt material of its own, so each lane scrolls independently.</summary>
        public Material CreateBelt()
        {
            Material belt = CreateLit("Belt", Color.white, 0f, 0.15f);
            Texture2D albedo = Track(ProceduralTextures.ToTexture(ProceduralTextures.CreateBeltPixels(64, 11), 64, false, "BeltAlbedo"));
            SetBaseMap(belt, albedo, new Vector2(FloorMetrics.BeltLength / BeltTileMetres, 1f));
            return belt;
        }

        public Material CreateLit(string name, Color color, float metallic, float smoothness)
        {
            var material = new Material(lit) { name = "Factory_" + name };
            SetIfPresent(material, "_BaseColor", color);
            SetIfPresent(material, "_Metallic", metallic);
            SetIfPresent(material, "_Smoothness", smoothness);
            return Track(material);
        }

        public Material CreateEmissive(string name, Color baseColor, Color glow, float intensity)
        {
            Material material = CreateLit(name, baseColor, 0f, 0.5f);
            SetEmission(material, glow * intensity);
            return material;
        }

        public static void SetEmission(Material material, Color emission)
        {
            material.EnableKeyword("_EMISSION");
            material.globalIlluminationFlags = MaterialGlobalIlluminationFlags.RealtimeEmissive;
            SetIfPresent(material, "_EmissionColor", emission);
        }

        public static void ClearEmission(Material material)
        {
            SetIfPresent(material, "_EmissionColor", Color.black);
        }

        public static Color Rgb(int hex)
        {
            return new Color(((hex >> 16) & 0xff) / 255f, ((hex >> 8) & 0xff) / 255f, (hex & 0xff) / 255f, 1f);
        }

        public void Dispose()
        {
            foreach (Object item in owned)
            {
                Destroyer.Dispose(item);
            }
            owned.Clear();
        }

        Material CreateConcrete()
        {
            Material material = CreateLit("Concrete", Color.white, 0f, 0.35f);
            float[] height = ProceduralTextures.CreateHeightField(TextureSize, 3);
            Texture2D albedo = Track(ProceduralTextures.ToTexture(ProceduralTextures.CreateConcreteAlbedoPixels(height), TextureSize, false, "ConcreteAlbedo"));
            Texture2D normal = Track(ProceduralTextures.ToTexture(ProceduralTextures.CreateNormalPixels(height, TextureSize, 3f), TextureSize, true, "ConcreteNormal"));
            SetBaseMap(material, albedo, Vector2.one);
            material.SetTexture("_BumpMap", normal);
            SetIfPresent(material, "_BumpScale", 1f);
            material.EnableKeyword("_NORMALMAP");
            return material;
        }

        Material CreateBrushedSteel()
        {
            Material material = CreateLit("BrushedSteel", Color.white, 1f, 0.6f);
            Texture2D albedo = Track(ProceduralTextures.ToTexture(ProceduralTextures.CreateBrushedSteelPixels(TextureSize, 5), TextureSize, false, "SteelAlbedo"));
            SetBaseMap(material, albedo, new Vector2(2f, 2f));
            return material;
        }

        Material CreateHazard()
        {
            Material material = CreateLit("Hazard", Color.white, 0f, 0.35f);
            Texture2D albedo = Track(ProceduralTextures.ToTexture(ProceduralTextures.CreateHazardStripePixels(64), 64, false, "HazardAlbedo"));
            SetBaseMap(material, albedo, new Vector2(1f, 4f));
            return material;
        }

        Material CreateGlass(string name, Color tint)
        {
            Material material = CreateLit(name, tint, 0f, 0.95f);
            SetIfPresent(material, "_Surface", 1f);
            SetIfPresent(material, "_Blend", 0f);
            SetIfPresent(material, "_SrcBlend", (float)BlendMode.SrcAlpha);
            SetIfPresent(material, "_DstBlend", (float)BlendMode.OneMinusSrcAlpha);
            SetIfPresent(material, "_SrcBlendAlpha", (float)BlendMode.One);
            SetIfPresent(material, "_DstBlendAlpha", (float)BlendMode.OneMinusSrcAlpha);
            SetIfPresent(material, "_ZWrite", 0f);
            material.EnableKeyword("_SURFACE_TYPE_TRANSPARENT");
            material.DisableKeyword("_ALPHAPREMULTIPLY_ON");
            material.SetOverrideTag("RenderType", "Transparent");
            material.renderQueue = (int)RenderQueue.Transparent;
            material.SetShaderPassEnabled("ShadowCaster", false);
            material.SetShaderPassEnabled("DepthOnly", false);
            material.SetShaderPassEnabled("DepthNormals", false);
            return material;
        }

        static void SetBaseMap(Material material, Texture texture, Vector2 tiling)
        {
            material.SetTexture("_BaseMap", texture);
            material.SetTextureScale("_BaseMap", tiling);
        }

        static void SetIfPresent(Material material, string property, Color value)
        {
            if (material.HasProperty(property))
            {
                material.SetColor(property, value);
            }
        }

        static void SetIfPresent(Material material, string property, float value)
        {
            if (material.HasProperty(property))
            {
                material.SetFloat(property, value);
            }
        }

        T Track<T>(T item) where T : Object
        {
            owned.Add(item);
            return item;
        }
    }
}
