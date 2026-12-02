using Factory.Robots;
using NUnit.Framework;
using UnityEngine;

namespace Factory.Tests.Robots
{
    public sealed class RobotMeshesAndMaterialsTests
    {
        [Test]
        public void PrimitiveMeshesAreSharedAndNotEmpty()
        {
            Assert.AreSame(RobotMeshes.Sphere, RobotMeshes.Sphere);
            Assert.Greater(RobotMeshes.Sphere.vertexCount, 0);
            Assert.Greater(RobotMeshes.Cylinder.vertexCount, 0);
            Assert.Greater(RobotMeshes.Capsule.vertexCount, 0);
        }

        [Test]
        public void RoundedBoxSpansItsSizeAndIsCachedPerSizeAndRadius()
        {
            Vector3 size = new Vector3(0.4f, 0.2f, 0.3f);

            Mesh mesh = RobotMeshes.RoundedBox(size, 0.03f);

            Assert.AreEqual(size.x, mesh.bounds.size.x, 0.01f);
            Assert.AreEqual(size.y, mesh.bounds.size.y, 0.01f);
            Assert.AreEqual(size.z, mesh.bounds.size.z, 0.01f);
            Assert.AreSame(mesh, RobotMeshes.RoundedBox(size, 0.03f));
            Assert.AreNotSame(mesh, RobotMeshes.RoundedBox(size, 0.05f));
        }

        [Test]
        public void GeneratedBoxHasConsistentNormalsAndWholeTriangles()
        {
            Mesh mesh = RobotMeshes.CreateRoundedBox(new Vector3(0.3f, 0.3f, 0.3f), 0.05f, 3);
            try
            {
                Assert.AreEqual(mesh.vertexCount, mesh.normals.Length);
                Assert.AreEqual(0, mesh.triangles.Length % 3);
                Assert.Greater(mesh.triangles.Length, 0);
            }
            finally
            {
                Object.DestroyImmediate(mesh);
            }
        }

        [Test]
        public void ARadiusLargerThanTheBoxIsClampedInsteadOfBreakingTheMesh()
        {
            Mesh mesh = RobotMeshes.CreateRoundedBox(new Vector3(0.1f, 0.1f, 0.1f), 5f, 4);
            try
            {
                Assert.Greater(mesh.vertexCount, 0);
                Assert.AreEqual(0.1f, mesh.bounds.size.x, 0.01f);
            }
            finally
            {
                Object.DestroyImmediate(mesh);
            }
        }

        [Test]
        public void ZeroSegmentsStillBuildsOneCellPerFace()
        {
            Mesh mesh = RobotMeshes.CreateRoundedBox(Vector3.one, 0.1f, 0);
            try
            {
                Assert.AreEqual(6 * 4, mesh.vertexCount);
                Assert.AreEqual(6 * 6, mesh.triangles.Length);
            }
            finally
            {
                Object.DestroyImmediate(mesh);
            }
        }

        [Test]
        public void MaterialsOfTheSameKindAndColourAreShared()
        {
            Assert.AreSame(RobotMaterials.Paint(Color.red), RobotMaterials.Paint(Color.red));
            Assert.AreNotSame(RobotMaterials.Paint(Color.red), RobotMaterials.Paint(Color.blue));
            Assert.AreSame(RobotMaterials.Joint(), RobotMaterials.Joint());
            Assert.AreNotSame(RobotMaterials.Paint(Color.black), RobotMaterials.Prop(Color.black));
        }

        [Test]
        public void PaintIsMetallicWithTheConfiguredSmoothness()
        {
            Material paint = RobotMaterials.Paint(new Color(0.2f, 0.4f, 0.8f));

            Assert.AreEqual(RobotMaterials.PaintMetallic, paint.GetFloat("_Metallic"), 1e-5f);
            Assert.AreEqual(RobotMaterials.PaintSmoothness, paint.GetFloat("_Smoothness"), 1e-5f);
            Assert.AreEqual(0.2f, paint.GetColor("_BaseColor").r, 1e-2f);
        }

        [Test]
        public void JointMetalIsFullyMetallic()
        {
            Assert.AreEqual(RobotMaterials.JointMetallic, RobotMaterials.Joint().GetFloat("_Metallic"), 1e-5f);
        }

        [Test]
        public void EmissiveMaterialGlowsAndRubberAndVisorExist()
        {
            Material eyes = RobotMaterials.Emissive(new Color(0.2f, 1f, 1f));

            Assert.IsTrue(eyes.IsKeywordEnabled("_EMISSION"));
            Assert.Greater(eyes.GetColor("_EmissionColor").g, 1f);
            Assert.IsNotNull(RobotMaterials.Rubber());
            Assert.IsNotNull(RobotMaterials.VisorGlass());
            Assert.AreEqual("Universal Render Pipeline/Lit", RobotMaterials.LitShaderName);
        }
    }
}
