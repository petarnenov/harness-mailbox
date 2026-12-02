using System.Linq;
using Factory.Editor;
using Factory.Floor;
using NUnit.Framework;
using UnityEditor;
using UnityEngine;
using UnityEngine.Rendering;
using UnityEngine.Rendering.Universal;

namespace Factory.Tests.Floor
{
    public sealed class RenderSettingsTests
    {
        FloorFixture fixture;
        FloorLightingRig rig;
        UnityEngine.Rendering.AmbientMode originalAmbientMode;
        Color originalAmbientLight;

        [SetUp]
        public void RememberGlobalRenderSettings()
        {
            originalAmbientMode = RenderSettings.ambientMode;
            originalAmbientLight = RenderSettings.ambientLight;
        }

        [TearDown]
        public void RestoreAndDestroy()
        {
            if (rig != null)
            {
                rig.Dispose();
                rig = null;
            }
            if (fixture != null)
            {
                fixture.Dispose();
                fixture = null;
            }
            RenderSettings.ambientMode = originalAmbientMode;
            RenderSettings.ambientLight = originalAmbientLight;
        }

        void BuildLighting(int laneCount, FloorTheme theme = FloorTheme.Light)
        {
            fixture = new FloorFixture(laneCount, theme);
            rig = FloorLighting.Build(fixture.Floor, fixture.Root);
        }

        [Test]
        public void UrpHasShadowsSsaoBloomAcesReflectionProbe()
        {
            BuildLighting(2);

            AssertKeyLightCastsSoftShadows();
            AssertReflectionProbe();
            AssertPostProcessingProfile();
            AssertAmbientOcclusionConfiguredByTheSetup();
        }

        void AssertKeyLightCastsSoftShadows()
        {
            Assert.AreEqual(LightType.Directional, rig.KeyLight.type);
            Assert.AreEqual(LightShadows.Soft, rig.KeyLight.shadows);
            Assert.AreEqual(FloorLighting.KeyShadowStrength, rig.KeyLight.shadowStrength, 1e-4f);
        }

        void AssertReflectionProbe()
        {
            ReflectionProbe probe = rig.Probe;
            Assert.IsNotNull(probe);
            Assert.AreEqual(UnityEngine.Rendering.ReflectionProbeMode.Realtime, probe.mode);
            Assert.AreEqual(ReflectionProbeRefreshMode.ViaScripting, probe.refreshMode);
            Assert.IsTrue(probe.boxProjection);
            Assert.IsTrue(probe.hdr);
            Assert.AreEqual(128, probe.resolution);
            Assert.AreEqual(fixture.Floor.Bounds.size.x, probe.size.x, 1e-3f, "the probe box covers the floor");
            Assert.AreEqual(fixture.Floor.Bounds.center.x, probe.transform.position.x, 1e-3f);
            Assert.IsNotNull(probe.GetComponent<ReflectionProbeRefresher>());
        }

        void AssertPostProcessingProfile()
        {
            Assert.IsTrue(rig.Volume.isGlobal);
            Assert.AreEqual(1f, rig.Volume.weight);
            VolumeProfile profile = rig.Volume.sharedProfile;

            Assert.IsTrue(profile.TryGet(out Tonemapping tonemapping), "tonemapping override");
            Assert.IsTrue(tonemapping.mode.overrideState);
            Assert.AreEqual(TonemappingMode.ACES, tonemapping.mode.value);

            Assert.IsTrue(profile.TryGet(out Bloom bloom), "bloom override");
            Assert.AreEqual(FloorLighting.BloomThreshold, bloom.threshold.value, 1e-4f);
            Assert.AreEqual(FloorLighting.BloomIntensity, bloom.intensity.value, 1e-4f);

            Assert.IsTrue(profile.TryGet(out ColorAdjustments adjustments), "colour adjustments override");
            Assert.AreEqual(FloorLighting.PostExposure, adjustments.postExposure.value, 1e-4f);
            Assert.AreEqual(FloorLighting.Contrast, adjustments.contrast.value, 1e-4f);

            Assert.IsTrue(profile.TryGet(out Vignette vignette), "vignette override");
            Assert.AreEqual(FloorLighting.VignetteIntensity, vignette.intensity.value, 1e-4f);
        }

        /// <summary>
        /// The pipeline asset and its SSAO renderer feature are created by Factory.Editor.FactorySetup.Run (batch -executeMethod).
        /// They are checked whenever the project already holds them.
        /// </summary>
        static bool TryLoadSetupAssets(out UniversalRendererData rendererData, out UniversalRenderPipelineAsset pipeline)
        {
            rendererData = AssetDatabase.LoadAssetAtPath<UniversalRendererData>(FactorySetup.RendererDataPath);
            pipeline = AssetDatabase.LoadAssetAtPath<UniversalRenderPipelineAsset>(FactorySetup.PipelineAssetPath);
            return rendererData != null && pipeline != null;
        }

        static void AssertAmbientOcclusionConfiguredByTheSetup()
        {
            if (!TryLoadSetupAssets(out UniversalRendererData rendererData, out UniversalRenderPipelineAsset pipeline))
            {
                return;
            }
            AssertSsaoAndShadowedHdrPipeline(rendererData, pipeline);
        }

        static void AssertSsaoAndShadowedHdrPipeline(UniversalRendererData rendererData, UniversalRenderPipelineAsset pipeline)
        {
            Assert.IsTrue(rendererData.rendererFeatures.OfType<ScreenSpaceAmbientOcclusion>().Any(), "SSAO renderer feature");
            Assert.AreEqual(RenderingMode.Forward, rendererData.renderingMode);
            var serialized = new SerializedObject(pipeline);
            Assert.IsTrue(serialized.FindProperty("m_SupportsHDR").boolValue, "HDR");
            Assert.IsTrue(serialized.FindProperty("m_MainLightShadowsSupported").boolValue, "main light shadows");
            Assert.IsTrue(serialized.FindProperty("m_AdditionalLightShadowsSupported").boolValue, "additional light shadows");
            Assert.IsTrue(serialized.FindProperty("m_SoftShadowsSupported").boolValue, "soft shadows");
        }

        [Test]
        public void FactorySetupCreatesAnSsaoRendererFeatureAndAShadowedHdrPipeline()
        {
            if (!TryLoadSetupAssets(out UniversalRendererData rendererData, out UniversalRenderPipelineAsset pipeline))
            {
                Assert.Ignore("FactorySetup.Run has not created the URP assets in this project; run it with -executeMethod Factory.Editor.FactorySetup.Run first.");
            }
            AssertSsaoAndShadowedHdrPipeline(rendererData, pipeline);
        }

        [Test]
        public void EachStationGetsAFillLightAndOnlyTheFirstCastsShadows()
        {
            BuildLighting(2);

            Assert.AreEqual(2 * FloorMetrics.StationCount, rig.FillLights.Count);
            Assert.AreEqual(LightShadows.Soft, rig.FillLights[0].shadows);
            Assert.IsTrue(rig.FillLights.Skip(1).All(light => light.shadows == LightShadows.None));
            Assert.IsTrue(rig.FillLights.All(light => light.type == LightType.Point));
        }

        [Test]
        public void DarkThemeDimsTheKeyLightAndTheAmbientLight()
        {
            BuildLighting(1, FloorTheme.Light);
            float lightKey = rig.KeyLight.intensity;
            Color lightAmbient = RenderSettings.ambientLight;

            rig.ApplyTheme(FloorTheme.Dark);

            Assert.AreEqual(FloorTheme.Dark, rig.Theme);
            Assert.Less(rig.KeyLight.intensity, lightKey);
            Assert.Less(RenderSettings.ambientLight.grayscale, lightAmbient.grayscale);
            Assert.AreEqual(UnityEngine.Rendering.AmbientMode.Trilight, RenderSettings.ambientMode);
        }

        [Test]
        public void BuildStartsInTheThemeOfTheFloor()
        {
            BuildLighting(1, FloorTheme.Dark);

            Assert.AreEqual(FloorTheme.Dark, rig.Theme);
            Assert.AreEqual(1.0f, rig.KeyLight.intensity, 1e-4f);
        }

        [Test]
        public void TheLightThemeHasABrightWarmKeyLightAndATrilightAmbient()
        {
            BuildLighting(1, FloorTheme.Light);

            Assert.AreEqual(1.5f, rig.KeyLight.intensity, 1e-4f);
            Assert.AreEqual(1f, rig.KeyLight.color.r, 1e-4f);
            Assert.AreEqual(0.93f, rig.KeyLight.color.g, 1e-4f);
            Assert.AreEqual(0.82f, rig.KeyLight.color.b, 1e-4f);
            Assert.AreEqual(UnityEngine.Rendering.AmbientMode.Trilight, RenderSettings.ambientMode);
            Assert.Greater(RenderSettings.ambientSkyColor.grayscale, RenderSettings.ambientEquatorColor.grayscale);
            Assert.Greater(RenderSettings.ambientEquatorColor.grayscale, RenderSettings.ambientGroundColor.grayscale);
        }

        [Test]
        public void TheDarkThemeKeyLightIsCoolerThanTheLightThemeKeyLight()
        {
            BuildLighting(1, FloorTheme.Dark);

            Assert.Greater(rig.KeyLight.color.b, rig.KeyLight.color.r);
        }

        [Test]
        public void TheGradeIsBrightAndSoft()
        {
            Assert.AreEqual(0.8f, FloorLighting.PostExposure);
            Assert.AreEqual(4f, FloorLighting.Contrast);
        }

        [Test]
        public void EveryFillLightHangsAboveItsStationWithTheConfiguredReach()
        {
            BuildLighting(2);
            int index = 0;

            foreach (LaneAnchors lane in fixture.Floor.Lanes)
            {
                foreach (FloorAnchor station in lane.StationAnchors)
                {
                    Light fill = rig.FillLights[index++];
                    Assert.AreEqual(station.Position.y + 3.2f, fill.transform.position.y, 1e-4f);
                    Assert.AreEqual(station.Position.x, fill.transform.position.x, 1e-4f);
                    Assert.AreEqual(9f, fill.range, 1e-4f);
                    Assert.AreEqual(4.5f, fill.intensity, 1e-4f);
                }
            }
            Assert.AreEqual(rig.FillLights.Count, index);
        }

        [Test]
        public void DisposeDestroysTheLightsAndTheProfile()
        {
            BuildLighting(1);
            Light key = rig.KeyLight;
            VolumeProfile profile = rig.Volume.sharedProfile;

            rig.Dispose();
            rig = null;

            Assert.IsTrue(key == null);
            Assert.IsTrue(profile == null);
        }

        [Test]
        public void BuildRejectsMissingArguments()
        {
            BuildLighting(1);

            Assert.Throws<System.ArgumentNullException>(() => FloorLighting.Build(null, fixture.Root));
            Assert.Throws<System.ArgumentNullException>(() => FloorLighting.Build(fixture.Floor, null));
        }
    }
}
