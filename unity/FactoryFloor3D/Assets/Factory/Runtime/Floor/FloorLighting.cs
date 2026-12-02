using System;
using System.Collections.Generic;
using UnityEngine;
using UnityEngine.Rendering;
using UnityEngine.Rendering.Universal;

namespace Factory.Floor
{
    /// <summary>Everything FloorLighting created, with the theme switch and disposal.</summary>
    public sealed class FloorLightingRig : IDisposable
    {
        readonly GameObject container;
        readonly VolumeProfile profile;

        internal FloorLightingRig(GameObject container, Light keyLight, IReadOnlyList<Light> fillLights, ReflectionProbe probe, Volume volume, VolumeProfile profile)
        {
            this.container = container;
            this.profile = profile;
            KeyLight = keyLight;
            FillLights = fillLights;
            Probe = probe;
            Volume = volume;
        }

        public Light KeyLight { get; }
        public IReadOnlyList<Light> FillLights { get; }
        public ReflectionProbe Probe { get; }
        public Volume Volume { get; }
        public FloorTheme Theme { get; private set; }

        public void ApplyTheme(FloorTheme theme)
        {
            Theme = theme;
            FloorLighting.ApplyTheme(this, theme);
        }

        public void Dispose()
        {
            Destroyer.Dispose(container);
            Destroyer.Dispose(profile);
        }
    }

    /// <summary>Key light, station fill lights, reflection probe and the global post-processing volume.</summary>
    public static class FloorLighting
    {
        public const float KeyShadowStrength = 0.85f;
        public const float BloomThreshold = 1f;
        public const float BloomIntensity = 0.6f;
        public const float PostExposure = 0.8f;
        public const float Contrast = 4f;
        public const float VignetteIntensity = 0.2f;

        const float FillHeight = 3.2f;
        const float FillRange = 9f;
        const float FillIntensity = 4.5f;
        const int ProbeResolution = 128;

        static readonly Color FillColor = new Color(1f, 0.78f, 0.55f);

        public static FloorLightingRig Build(FloorLayoutResult floor, Transform root)
        {
            if (floor == null)
            {
                throw new ArgumentNullException(nameof(floor));
            }
            if (root == null)
            {
                throw new ArgumentNullException(nameof(root));
            }

            var container = new GameObject("FloorLighting");
            container.transform.SetParent(root, false);

            Light key = CreateKeyLight(container.transform);
            List<Light> fills = CreateFillLights(container.transform, floor);
            ReflectionProbe probe = CreateProbe(container.transform, floor.Bounds);
            VolumeProfile profile = CreateProfile();
            Volume volume = CreateVolume(container.transform, profile);

            var rig = new FloorLightingRig(container, key, fills, probe, volume, profile);
            rig.ApplyTheme(floor.Theme);
            return rig;
        }

        public static VolumeProfile CreateProfile()
        {
            VolumeProfile profile = ScriptableObject.CreateInstance<VolumeProfile>();
            profile.name = "FactoryVolumeProfile";

            profile.Add<Tonemapping>(false).mode.Override(TonemappingMode.ACES);

            var bloom = profile.Add<Bloom>(false);
            bloom.threshold.Override(BloomThreshold);
            bloom.intensity.Override(BloomIntensity);

            var adjustments = profile.Add<ColorAdjustments>(false);
            adjustments.postExposure.Override(PostExposure);
            adjustments.contrast.Override(Contrast);

            profile.Add<Vignette>(false).intensity.Override(VignetteIntensity);
            return profile;
        }

        internal static void ApplyTheme(FloorLightingRig rig, FloorTheme theme)
        {
            bool dark = theme == FloorTheme.Dark;
            rig.KeyLight.intensity = dark ? 1.0f : 1.5f;
            rig.KeyLight.color = dark ? new Color(0.78f, 0.84f, 1f) : new Color(1f, 0.93f, 0.82f);

            RenderSettings.ambientMode = AmbientMode.Trilight;
            RenderSettings.ambientSkyColor = dark ? new Color(0.26f, 0.30f, 0.38f) : new Color(0.42f, 0.47f, 0.54f);
            RenderSettings.ambientEquatorColor = dark ? new Color(0.22f, 0.25f, 0.31f) : new Color(0.38f, 0.41f, 0.46f);
            RenderSettings.ambientGroundColor = dark ? new Color(0.14f, 0.15f, 0.18f) : new Color(0.30f, 0.31f, 0.33f);

            rig.Probe.backgroundColor = dark ? new Color(0.14f, 0.17f, 0.22f) : new Color(0.8f, 0.83f, 0.87f);
            RefreshProbe(rig.Probe);
        }

        static Light CreateKeyLight(Transform parent)
        {
            var holder = new GameObject("KeyLight");
            holder.transform.SetParent(parent, false);
            holder.transform.rotation = Quaternion.Euler(50f, -30f, 0f);
            var light = holder.AddComponent<Light>();
            light.type = LightType.Directional;
            light.shadows = LightShadows.Soft;
            light.shadowStrength = KeyShadowStrength;
            return light;
        }

        static List<Light> CreateFillLights(Transform parent, FloorLayoutResult floor)
        {
            var lights = new List<Light>();
            foreach (LaneAnchors lane in floor.Lanes)
            {
                foreach (FloorAnchor station in lane.StationAnchors)
                {
                    bool castsShadow = lights.Count == 0;
                    lights.Add(CreateFillLight(parent, station.Position + Vector3.up * FillHeight, castsShadow));
                }
            }
            return lights;
        }

        static Light CreateFillLight(Transform parent, Vector3 position, bool castsShadow)
        {
            var holder = new GameObject("FillLight");
            holder.transform.SetParent(parent, false);
            holder.transform.position = position;
            var light = holder.AddComponent<Light>();
            light.type = LightType.Point;
            light.color = FillColor;
            light.range = FillRange;
            light.intensity = FillIntensity;
            light.shadows = castsShadow ? LightShadows.Soft : LightShadows.None;
            return light;
        }

        static ReflectionProbe CreateProbe(Transform parent, Bounds worldBounds)
        {
            var holder = new GameObject("ReflectionProbe");
            holder.transform.SetParent(parent, false);
            holder.transform.position = worldBounds.center;

            var probe = holder.AddComponent<ReflectionProbe>();
            probe.mode = UnityEngine.Rendering.ReflectionProbeMode.Realtime;
            probe.refreshMode = ReflectionProbeRefreshMode.ViaScripting;
            probe.timeSlicingMode = ReflectionProbeTimeSlicingMode.NoTimeSlicing;
            probe.resolution = ProbeResolution;
            probe.size = worldBounds.size;
            probe.boxProjection = true;
            probe.hdr = true;
            probe.clearFlags = ReflectionProbeClearFlags.SolidColor;
            holder.AddComponent<ReflectionProbeRefresher>();
            return probe;
        }

        static Volume CreateVolume(Transform parent, VolumeProfile profile)
        {
            var holder = new GameObject("PostProcessVolume");
            holder.transform.SetParent(parent, false);
            var volume = holder.AddComponent<Volume>();
            volume.isGlobal = true;
            volume.weight = 1f;
            volume.sharedProfile = profile;
            return volume;
        }

        static void RefreshProbe(ReflectionProbe probe)
        {
            if (Application.isPlaying)
            {
                probe.GetComponent<ReflectionProbeRefresher>().Refresh();
            }
        }
    }
}
