using System.IO;
using Factory.Editor;
using NUnit.Framework;

namespace Factory.Tests.Editor
{
    public sealed class FactoryBuildTests
    {
        static readonly string Project = Path.GetFullPath(Path.Combine(Path.GetTempPath(), "factory-build-test", "unity", "FactoryFloor3D"));

        [Test]
        public void WithoutTheArgumentTheOutputIsTheDefaultStaticFolderBesideTheRepository()
        {
            string output = FactoryBuild.ResolveOutputPath(new[] { "Unity", "-batchmode" }, Project);

            Assert.AreEqual(Path.GetFullPath(Path.Combine(Project, "../../static/unity")), output);
            Assert.IsTrue(output.EndsWith(Path.Combine("static", "unity")));
        }

        [Test]
        public void ARelativeArgumentIsResolvedAgainstTheProjectDirectory()
        {
            string output = FactoryBuild.ResolveOutputPath(new[] { "-batchmode", "-factoryOut", "Build/out" }, Project);

            Assert.AreEqual(Path.GetFullPath(Path.Combine(Project, "Build/out")), output);
        }

        [Test]
        public void AnAbsoluteArgumentIsKept()
        {
            string absolute = Path.GetFullPath(Path.Combine(Path.GetTempPath(), "factory-build-test", "absolute-out"));

            string output = FactoryBuild.ResolveOutputPath(new[] { "-factoryOut", absolute }, Project);

            Assert.AreEqual(absolute, output);
        }

        [Test]
        public void TheArgumentWithoutAValueFallsBackToTheDefault()
        {
            string output = FactoryBuild.ResolveOutputPath(new[] { "-batchmode", "-factoryOut" }, Project);

            Assert.AreEqual(FactoryBuild.ResolveOutputPath(new string[0], Project), output);
        }

        [Test]
        public void TheSetupPathsLiveUnderAssets()
        {
            Assert.AreEqual("-factoryOut", FactoryBuild.OutputArgument);
            StringAssert.StartsWith("Assets/", FactorySetup.ScenePath);
            StringAssert.StartsWith("Assets/Settings/", FactorySetup.PipelineAssetPath);
            StringAssert.StartsWith("Assets/Settings/", FactorySetup.RendererDataPath);
        }
    }
}
