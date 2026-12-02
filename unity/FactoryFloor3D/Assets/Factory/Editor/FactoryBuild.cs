using System;
using System.IO;
using UnityEditor;
using UnityEditor.Build.Reporting;
using UnityEngine;

namespace Factory.Editor
{
    /// <summary>Batch WebGL build: -executeMethod Factory.Editor.FactoryBuild.BuildWebGL [-factoryOut dir].</summary>
    public static class FactoryBuild
    {
        public const string OutputArgument = "-factoryOut";
        public const string DefaultOutput = "../../static/unity";

        public static void BuildWebGL()
        {
            try
            {
                FactorySetup.Run();
                string output = ResolveOutputPath(Environment.GetCommandLineArgs(), Directory.GetCurrentDirectory());
                BuildReport report = BuildPipeline.BuildPlayer(CreateOptions(output));
                if (report.summary.result != BuildResult.Succeeded)
                {
                    Fail("WebGL build did not succeed: " + report.summary.result);
                    return;
                }
                ExitBatchMode(0);
            }
            catch (Exception exception)
            {
                Fail("WebGL build threw: " + exception);
            }
        }

        /// <summary>The value after -factoryOut (or the default), made absolute against the project directory.</summary>
        public static string ResolveOutputPath(string[] arguments, string projectDirectory)
        {
            string requested = DefaultOutput;
            int index = Array.IndexOf(arguments, OutputArgument);
            if (index >= 0 && index + 1 < arguments.Length)
            {
                requested = arguments[index + 1];
            }
            return Path.GetFullPath(Path.Combine(projectDirectory, requested));
        }

        static BuildPlayerOptions CreateOptions(string output)
        {
            return new BuildPlayerOptions
            {
                scenes = new[] { FactorySetup.ScenePath },
                locationPathName = output,
                target = BuildTarget.WebGL,
                targetGroup = BuildTargetGroup.WebGL,
                options = BuildOptions.None
            };
        }

        static void Fail(string detail)
        {
            Debug.LogError(detail);
            ExitBatchMode(1);
        }

        static void ExitBatchMode(int code)
        {
            if (Application.isBatchMode)
            {
                EditorApplication.Exit(code);
            }
        }
    }
}
