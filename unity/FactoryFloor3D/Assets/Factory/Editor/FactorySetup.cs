using System;
using System.Linq;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.Rendering;
using UnityEngine.Rendering.Universal;
using UnityEngine.SceneManagement;

namespace Factory.Editor
{
    /// <summary>Configures URP, the WebGL player and the Factory scene. Idempotent; callable with -executeMethod.</summary>
    public static class FactorySetup
    {
        public const string ScenePath = "Assets/Scenes/Factory.unity";
        public const string PipelineAssetPath = "Assets/Settings/FactoryURP.asset";
        public const string RendererDataPath = "Assets/Settings/FactoryURP_Renderer.asset";
        const string SettingsFolder = "Assets/Settings";
        const string ScenesFolder = "Assets/Scenes";
        const string VariantFolder = "Assets/Settings/VariantKeepers";
        const string BridgeTypeName = "Factory.Data.FactoryBridge";

        // Listing these in Always Included Shaders makes the WebGL build fail writing unity_builtin_extra.
        // The VariantKeepers materials in the scene keep the shaders in the player instead.
        static readonly string[] ExcludedAlwaysIncludedShaders =
        {
            "Universal Render Pipeline/Lit",
            "Universal Render Pipeline/Unlit",
            "GUI/Text Shader"
        };

        [MenuItem("Factory/Setup Project")]
        public static void Run()
        {
            EnsureFolder("Assets", "Settings");
            EnsureFolder("Assets", "Scenes");

            UniversalRenderPipelineAsset pipeline = EnsurePipelineAsset(EnsureRendererData());
            AssignRenderPipeline(pipeline);
            ConfigureWebGlPlayer();
            RemoveProblemShadersFromAlwaysIncluded();
            EnsureScene();
            AssetDatabase.SaveAssets();
            Debug.Log("Factory setup finished");
        }

        static UniversalRendererData EnsureRendererData()
        {
            var data = AssetDatabase.LoadAssetAtPath<UniversalRendererData>(RendererDataPath);
            if (data == null)
            {
                data = ScriptableObject.CreateInstance<UniversalRendererData>();
                AssetDatabase.CreateAsset(data, RendererDataPath);
            }
            data.renderingMode = RenderingMode.Forward;
            if (!data.rendererFeatures.OfType<ScreenSpaceAmbientOcclusion>().Any())
            {
                AddAmbientOcclusion(data);
            }
            EditorUtility.SetDirty(data);
            AssetDatabase.SaveAssets();
            return data;
        }

        static void AddAmbientOcclusion(UniversalRendererData data)
        {
            var feature = ScriptableObject.CreateInstance<ScreenSpaceAmbientOcclusion>();
            feature.name = "ScreenSpaceAmbientOcclusion";
            AssetDatabase.AddObjectToAsset(feature, data);
            AssetDatabase.SaveAssets();

            if (!AssetDatabase.TryGetGUIDAndLocalFileIdentifier(feature, out string _, out long localId))
            {
                Debug.LogWarning("Factory setup: ambient occlusion feature has no local id");
                return;
            }

            var serialized = new SerializedObject(data);
            SerializedProperty features = serialized.FindProperty("m_RendererFeatures");
            SerializedProperty featureMap = serialized.FindProperty("m_RendererFeatureMap");
            features.arraySize++;
            features.GetArrayElementAtIndex(features.arraySize - 1).objectReferenceValue = feature;
            featureMap.arraySize++;
            featureMap.GetArrayElementAtIndex(featureMap.arraySize - 1).longValue = localId;
            serialized.ApplyModifiedPropertiesWithoutUndo();
        }

        static UniversalRenderPipelineAsset EnsurePipelineAsset(UniversalRendererData rendererData)
        {
            var asset = AssetDatabase.LoadAssetAtPath<UniversalRenderPipelineAsset>(PipelineAssetPath);
            if (asset == null)
            {
                asset = UniversalRenderPipelineAsset.Create(rendererData);
                AssetDatabase.CreateAsset(asset, PipelineAssetPath);
            }

            var serialized = new SerializedObject(asset);
            SerializedProperty rendererList = serialized.FindProperty("m_RendererDataList");
            if (rendererList != null && rendererList.arraySize > 0)
            {
                rendererList.GetArrayElementAtIndex(0).objectReferenceValue = rendererData;
            }
            SetBool(serialized, "m_SupportsHDR", true);
            SetInt(serialized, "m_MSAA", 4);
            SetFloat(serialized, "m_ShadowDistance", 60f);
            SetBool(serialized, "m_MainLightShadowsSupported", true);
            SetBool(serialized, "m_AdditionalLightShadowsSupported", true);
            SetBool(serialized, "m_SoftShadowsSupported", true);
            SetInt(serialized, "m_AdditionalLightsPerObjectLimit", 8);
            serialized.ApplyModifiedPropertiesWithoutUndo();
            EditorUtility.SetDirty(asset);
            return asset;
        }

        static void AssignRenderPipeline(RenderPipelineAsset pipeline)
        {
            GraphicsSettings.defaultRenderPipeline = pipeline;
            int original = QualitySettings.GetQualityLevel();
            for (int level = 0; level < QualitySettings.names.Length; level++)
            {
                QualitySettings.SetQualityLevel(level, false);
                QualitySettings.renderPipeline = pipeline;
            }
            QualitySettings.SetQualityLevel(original, false);
        }

        /// <summary>PlayerSettings has no public property for this flag, so it is set on the serialized asset.</summary>
        static void DisableAnalyticsSubmission()
        {
            var settings = new SerializedObject(Unsupported.GetSerializedAssetInterfaceSingleton("PlayerSettings"));
            SerializedProperty submitAnalytics = settings.FindProperty("submitAnalytics");
            if (submitAnalytics != null)
            {
                submitAnalytics.boolValue = false;
                settings.ApplyModifiedPropertiesWithoutUndo();
            }
        }

        static void ConfigureWebGlPlayer()
        {
            PlayerSettings.WebGL.compressionFormat = WebGLCompressionFormat.Disabled;
            PlayerSettings.WebGL.decompressionFallback = false;
            PlayerSettings.WebGL.threadsSupport = false;
            PlayerSettings.WebGL.dataCaching = false;
            PlayerSettings.WebGL.showDiagnostics = false;
            DisableAnalyticsSubmission();
            PlayerSettings.enableCrashReportAPI = false;

            PlayerSettings.SetUseDefaultGraphicsAPIs(BuildTarget.WebGL, false);
            PlayerSettings.SetGraphicsAPIs(BuildTarget.WebGL, new[] { UnityEngine.Rendering.GraphicsDeviceType.OpenGLES3 });
            PlayerSettings.colorSpace = ColorSpace.Linear;

            SetPlayerSettingInt("activeInputHandler", 2);
        }

        static void SetPlayerSettingInt(string property, int value)
        {
            UnityEngine.Object settings = Unsupported.GetSerializedAssetInterfaceSingleton("PlayerSettings");
            var serialized = new SerializedObject(settings);
            SetInt(serialized, property, value);
            serialized.ApplyModifiedPropertiesWithoutUndo();
        }

        static void RemoveProblemShadersFromAlwaysIncluded()
        {
            UnityEngine.Object graphics = Unsupported.GetSerializedAssetInterfaceSingleton("GraphicsSettings");
            var serialized = new SerializedObject(graphics);
            SerializedProperty included = serialized.FindProperty("m_AlwaysIncludedShaders");
            if (included == null)
            {
                Debug.LogWarning("Factory setup: always included shaders property not found");
                return;
            }

            for (int i = included.arraySize - 1; i >= 0; i--)
            {
                if (IsExcludedShader(included.GetArrayElementAtIndex(i).objectReferenceValue))
                {
                    RemoveArrayElement(included, i);
                }
            }
            serialized.ApplyModifiedPropertiesWithoutUndo();
        }

        static bool IsExcludedShader(UnityEngine.Object reference)
        {
            return reference is Shader shader && Array.IndexOf(ExcludedAlwaysIncludedShaders, shader.name) >= 0;
        }

        /// <summary>DeleteArrayElementAtIndex on an object reference first nulls it; a second call removes the slot.</summary>
        static void RemoveArrayElement(SerializedProperty array, int index)
        {
            int before = array.arraySize;
            array.DeleteArrayElementAtIndex(index);
            if (array.arraySize == before)
            {
                array.DeleteArrayElementAtIndex(index);
            }
        }

        static void EnsureScene()
        {
            Scene scene = System.IO.File.Exists(ScenePath)
                ? EditorSceneManager.OpenScene(ScenePath, OpenSceneMode.Single)
                : EditorSceneManager.NewScene(NewSceneSetup.EmptyScene, NewSceneMode.Single);

            EnsureCamera(scene);
            EnsureObject(scene, "FactoryRoot");
            EnsureBridge(scene);
            EnsureVariantKeepers(scene);

            EditorSceneManager.SaveScene(scene, ScenePath);
            RegisterSceneInBuild();
        }

        /// <summary>Finds a root object by name, active or not, or creates it in the scene.</summary>
        static GameObject EnsureObject(Scene scene, string name)
        {
            GameObject existing = scene.GetRootGameObjects().FirstOrDefault(root => root.name == name);
            return existing != null ? existing : new GameObject(name);
        }

        static T EnsureComponent<T>(GameObject holder) where T : Component
        {
            var existing = holder.GetComponent<T>();
            return existing != null ? existing : holder.AddComponent<T>();
        }

        static void EnsureCamera(Scene scene)
        {
            GameObject holder = EnsureObject(scene, "FactoryCamera");
            Camera camera = EnsureComponent<Camera>(holder);
            EnsureComponent<AudioListener>(holder);
            holder.tag = "MainCamera";
            camera.orthographic = false;
            camera.fieldOfView = 40f;
            camera.nearClipPlane = 0.3f;
            camera.farClipPlane = 150f;
            camera.allowHDR = true;
            camera.clearFlags = CameraClearFlags.SolidColor;
            camera.backgroundColor = new Color(0.16f, 0.18f, 0.21f);
            holder.transform.position = new Vector3(9f, 11f, -12f);
            holder.transform.LookAt(new Vector3(7.5f, 0f, 3f));

            UniversalAdditionalCameraData data = camera.GetUniversalAdditionalCameraData();
            data.renderPostProcessing = true;
            data.antialiasing = AntialiasingMode.SubpixelMorphologicalAntiAliasing;
        }

        static void EnsureBridge(Scene scene)
        {
            GameObject holder = EnsureObject(scene, "FactoryBridge");
            Type bridgeType = FindType(BridgeTypeName);
            if (bridgeType == null || !typeof(Component).IsAssignableFrom(bridgeType))
            {
                Debug.LogWarning("Factory setup: bridge component type not found " + BridgeTypeName);
                return;
            }
            if (holder.GetComponent(bridgeType) == null)
            {
                holder.AddComponent(bridgeType);
            }
        }

        static Type FindType(string fullName)
        {
            return TypeCache.GetTypesDerivedFrom<Component>().FirstOrDefault(type => type.FullName == fullName);
        }

        /// <summary>
        /// Shader features used only by materials built at run time would be stripped from the player.
        /// Inactive scene objects referencing materials with those keywords keep the variants.
        /// </summary>
        static void EnsureVariantKeepers(Scene scene)
        {
            GameObject holder = EnsureObject(scene, "VariantKeepers");
            holder.SetActive(false);
            EnsureComponent<MeshRenderer>(holder).sharedMaterials = new[]
            {
                EnsureKeeperMaterial("NormalMap", "_NORMALMAP"),
                EnsureKeeperMaterial("Emission", "_EMISSION"),
                EnsureKeeperMaterial("Transparent", "_SURFACE_TYPE_TRANSPARENT")
            };
        }

        static Material EnsureKeeperMaterial(string name, string keyword)
        {
            EnsureFolder("Assets/Settings", "VariantKeepers");
            string path = VariantFolder + "/" + name + ".mat";
            var material = AssetDatabase.LoadAssetAtPath<Material>(path);
            if (material == null)
            {
                material = new Material(Shader.Find("Universal Render Pipeline/Lit"));
                AssetDatabase.CreateAsset(material, path);
            }
            material.EnableKeyword(keyword);
            EditorUtility.SetDirty(material);
            return material;
        }

        static void RegisterSceneInBuild()
        {
            var scenes = EditorBuildSettings.scenes.ToList();
            if (scenes.Any(scene => scene.path == ScenePath))
            {
                return;
            }
            scenes.Add(new EditorBuildSettingsScene(ScenePath, true));
            EditorBuildSettings.scenes = scenes.ToArray();
        }

        static void EnsureFolder(string parent, string name)
        {
            if (!AssetDatabase.IsValidFolder(parent + "/" + name))
            {
                AssetDatabase.CreateFolder(parent, name);
            }
        }

        static void SetBool(SerializedObject serialized, string property, bool value)
        {
            SerializedProperty found = FindOrWarn(serialized, property);
            if (found != null)
            {
                found.boolValue = value;
            }
        }

        static void SetInt(SerializedObject serialized, string property, int value)
        {
            SerializedProperty found = FindOrWarn(serialized, property);
            if (found != null)
            {
                found.intValue = value;
            }
        }

        static void SetFloat(SerializedObject serialized, string property, float value)
        {
            SerializedProperty found = FindOrWarn(serialized, property);
            if (found != null)
            {
                found.floatValue = value;
            }
        }

        static SerializedProperty FindOrWarn(SerializedObject serialized, string property)
        {
            SerializedProperty found = serialized.FindProperty(property);
            if (found == null)
            {
                Debug.LogWarning("Factory setup: serialized property not found " + property);
            }
            return found;
        }
    }
}
