using Factory.Choreography;
using NUnit.Framework;
using UnityEngine;

namespace Factory.Tests.Choreography
{
    public sealed class CameraRigTests
    {
        GameObject holder;
        CameraRig rig;

        [SetUp]
        public void CreateRig()
        {
            holder = new GameObject(CameraRig.ObjectName);
            holder.AddComponent<Camera>();
            rig = holder.AddComponent<CameraRig>();
        }

        [TearDown]
        public void Destroy()
        {
            Object.DestroyImmediate(holder);
        }

        [Test]
        public void FrameAimsTheCameraAtTheCentreOfTheBoundsFromTheDefaultPitch()
        {
            var bounds = new Bounds(new Vector3(9f, 2f, 3f), new Vector3(30f, 4f, 12f));

            rig.Frame(bounds);

            Vector3 toTarget = (new Vector3(9f, 0f, 3f) - holder.transform.position).normalized;
            Assert.Greater(Vector3.Dot(toTarget, holder.transform.forward), 0.999f);
            Assert.AreEqual(CameraMath.DefaultPitch, holder.transform.eulerAngles.x, 0.01f);
            Assert.AreEqual(CameraMath.DefaultYaw, rig.Yaw);
            Assert.Greater(holder.transform.position.y, 0f);
            Assert.Less(holder.transform.position.z, 3f, "the camera looks at the floor from the south");
        }

        [Test]
        public void FrameTurnsTheCameraByTheDefaultYawAboutTheTarget()
        {
            rig.Frame(new Bounds(Vector3.zero, new Vector3(30f, 4f, 12f)));

            Assert.AreEqual(CameraMath.DefaultYaw, Mathf.DeltaAngle(0f, holder.transform.eulerAngles.y), 0.01f);
        }

        [Test]
        public void ABiggerFloorIsFramedFromFurtherAway()
        {
            rig.Frame(new Bounds(Vector3.zero, new Vector3(20f, 4f, 8f)));
            float near = Vector3.Distance(holder.transform.position, Vector3.zero);

            rig.Frame(new Bounds(Vector3.zero, new Vector3(60f, 4f, 24f)));
            float far = Vector3.Distance(holder.transform.position, Vector3.zero);

            Assert.Greater(far, near);
        }

        [Test]
        public void StoppingTheRenderingDisablesTheCameraAndResumingEnablesIt()
        {
            Camera camera = rig.ViewCamera;

            rig.SetRendering(false);
            Assert.IsFalse(camera.enabled);
            rig.SetRendering(true);

            Assert.IsTrue(camera.enabled);
        }

        [Test]
        public void ViewCameraIsTheCameraOnTheSameObject()
        {
            Assert.AreSame(holder.GetComponent<Camera>(), rig.ViewCamera);
        }
    }
}
