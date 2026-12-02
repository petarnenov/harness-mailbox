using Factory.Choreography;
using Factory.Floor;
using NUnit.Framework;
using UnityEngine;

namespace Factory.Tests.Choreography
{
    /// <summary>Per-frame behaviour of the camera rig: idle clock, drag orbit, wheel zoom, refit and the idle dolly.</summary>
    public sealed class CameraRigInputTests
    {
        const float DragYawPerPixel = 0.25f;
        const float DragPitchPerPixel = 0.2f;
        static readonly Bounds Floor = new Bounds(new Vector3(0f, 2f, 0f), new Vector3(30f, 4f, 12f));

        GameObject holder;
        CameraRig rig;
        FakeFactoryInput input;

        [SetUp]
        public void CreateRig()
        {
            input = new FakeFactoryInput();
            FactoryInput.Source = input;
            holder = new GameObject(CameraRig.ObjectName);
            Camera camera = holder.AddComponent<Camera>();
            camera.aspect = 2f;
            rig = holder.AddComponent<CameraRig>();
        }

        [TearDown]
        public void Destroy()
        {
            FactoryInput.UseUnityInput();
            Object.DestroyImmediate(holder);
        }

        float DistanceToTarget()
        {
            return Vector3.Distance(holder.transform.position, Vector3.zero);
        }

        [Test]
        public void ATickBeforeTheFloorIsFramedChangesNothing()
        {
            input.Scroll = 1f;

            rig.Tick(2f);

            Assert.AreEqual(1f, rig.Zoom);
            Assert.AreEqual(0f, rig.IdleSeconds);
        }

        [Test]
        public void AStoppedCameraIgnoresInputAndTime()
        {
            rig.Frame(Floor);
            rig.SetRendering(false);
            input.Scroll = 1f;

            rig.Tick(2f);

            Assert.AreEqual(1f, rig.Zoom);
            Assert.AreEqual(0f, rig.IdleSeconds);
        }

        [Test]
        public void ARigWithoutACameraNeitherThrowsNorMoves()
        {
            var bare = new GameObject("BareRig");
            try
            {
                var bareRig = bare.AddComponent<CameraRig>();

                Assert.DoesNotThrow(() => bareRig.SetRendering(true));
                Assert.DoesNotThrow(() => bareRig.Tick(1f));
                Assert.IsNull(bareRig.ViewCamera);
            }
            finally
            {
                Object.DestroyImmediate(bare);
            }
        }

        [Test]
        public void WithoutInputTheIdleTimeAccumulates()
        {
            rig.Frame(Floor);

            rig.Tick(2f);
            rig.Tick(1.5f);

            Assert.AreEqual(3.5f, rig.IdleSeconds, 1e-4f);
        }

        [Test]
        public void TheWheelZoomsInAndResetsTheIdleTime()
        {
            rig.Frame(Floor);
            rig.Tick(3f);
            float before = DistanceToTarget();
            input.Scroll = 1f;

            rig.Tick(0.1f);

            Assert.AreEqual(CameraMath.ZoomAfter(1f, 1f), rig.Zoom, 1e-5f);
            Assert.AreEqual(0f, rig.IdleSeconds);
            Assert.Less(DistanceToTarget(), before);
        }

        [Test]
        public void ANegativeWheelZoomsOutButNeverBeyondTheLimit()
        {
            rig.Frame(Floor);
            input.Scroll = -3f;

            for (int index = 0; index < 20; index++)
            {
                rig.Tick(0.1f);
            }

            Assert.AreEqual(CameraMath.MaxZoom, rig.Zoom, 1e-5f);
        }

        [Test]
        public void AWheelWithoutAMouseIsIgnored()
        {
            rig.Frame(Floor);
            input.HasMouse = false;
            input.Scroll = 3f;

            rig.Tick(1f);

            Assert.AreEqual(1f, rig.Zoom);
            Assert.AreEqual(1f, rig.IdleSeconds, 1e-4f);
        }

        [Test]
        public void ATinyWheelNoiseIsNotAnInput()
        {
            rig.Frame(Floor);
            input.Scroll = 0.0005f;

            rig.Tick(1f);

            Assert.AreEqual(1f, rig.Zoom);
            Assert.AreEqual(1f, rig.IdleSeconds, 1e-4f);
        }

        [Test]
        public void TheFirstFrameOfARightButtonDragOnlyStartsTheDrag()
        {
            rig.Frame(Floor);
            input.RightHeld = true;
            input.Mouse = new Vector2(100f, 100f);

            rig.Tick(1f);

            Assert.IsTrue(rig.Dragging);
            Assert.AreEqual(CameraMath.DefaultYaw, rig.Yaw);
            Assert.AreEqual(CameraMath.DefaultPitch, rig.Pitch);
            Assert.AreEqual(1f, rig.IdleSeconds, 1e-4f, "starting a drag moves nothing yet");
        }

        [Test]
        public void MovingTheMouseWhileDraggingOrbitsByThePixelDelta()
        {
            rig.Frame(Floor);
            input.RightHeld = true;
            input.Mouse = new Vector2(100f, 100f);
            rig.Tick(0.1f);
            input.Mouse = new Vector2(140f, 90f);

            rig.Tick(0.1f);

            Assert.AreEqual(CameraMath.DefaultYaw + 40f * DragYawPerPixel, rig.Yaw, 1e-4f);
            Assert.AreEqual(CameraMath.DefaultPitch + 10f * DragPitchPerPixel, rig.Pitch, 1e-4f);
            Assert.AreEqual(0f, rig.IdleSeconds);
        }

        [Test]
        public void AHeldButtonWithAStillMouseCountsAsIdle()
        {
            rig.Frame(Floor);
            input.RightHeld = true;
            input.Mouse = new Vector2(100f, 100f);
            rig.Tick(0.1f);

            rig.Tick(2f);

            Assert.IsTrue(rig.Dragging);
            Assert.AreEqual(2.1f, rig.IdleSeconds, 1e-4f, "0.1 s of the press frame plus 2 s of the still held button");
        }

        [Test]
        public void ReleasingTheButtonEndsTheDragAndTheNextPressStartsAFreshOne()
        {
            rig.Frame(Floor);
            input.RightHeld = true;
            input.Mouse = new Vector2(100f, 100f);
            rig.Tick(0.1f);
            input.RightHeld = false;
            rig.Tick(0.1f);
            Assert.IsFalse(rig.Dragging);

            input.RightHeld = true;
            input.Mouse = new Vector2(900f, 900f);
            rig.Tick(0.1f);

            Assert.AreEqual(CameraMath.DefaultYaw, rig.Yaw, "the jump to a new press position is not a drag");
        }

        [Test]
        public void ALostMouseEndsTheDragEvenWithTheButtonHeld()
        {
            rig.Frame(Floor);
            input.RightHeld = true;
            rig.Tick(0.1f);
            input.HasMouse = false;

            rig.Tick(0.1f);

            Assert.IsFalse(rig.Dragging);
        }

        [Test]
        public void ADragNeverOrbitsBeyondTheYawAndPitchLimits()
        {
            rig.Frame(Floor);
            input.RightHeld = true;
            input.Mouse = new Vector2(0f, 0f);
            rig.Tick(0.1f);
            input.Mouse = new Vector2(100000f, 100000f);
            rig.Tick(0.1f);
            Assert.AreEqual(CameraMath.MaxYaw, rig.Yaw, 1e-4f);
            Assert.AreEqual(CameraMath.MinPitch, rig.Pitch, 1e-4f);

            input.Mouse = new Vector2(-100000f, -100000f);
            rig.Tick(0.1f);

            Assert.AreEqual(-CameraMath.MaxYaw, rig.Yaw, 1e-4f);
            Assert.AreEqual(CameraMath.MaxPitch, rig.Pitch, 1e-4f);
        }

        [Test]
        public void FramingAgainForgetsTheOrbitZoomAndIdleTime()
        {
            rig.Frame(Floor);
            input.RightHeld = true;
            input.Mouse = new Vector2(0f, 0f);
            input.Scroll = 2f;
            rig.Tick(0.1f);
            input.Mouse = new Vector2(80f, 80f);
            rig.Tick(0.1f);
            input.RightHeld = false;
            input.Scroll = 0f;
            rig.Tick(4f);

            rig.Frame(Floor);

            Assert.AreEqual(CameraMath.DefaultYaw, rig.Yaw);
            Assert.AreEqual(CameraMath.DefaultPitch, rig.Pitch);
            Assert.AreEqual(1f, rig.Zoom);
            Assert.AreEqual(0f, rig.IdleSeconds);
        }

        [Test]
        public void StoppingTheRenderingEndsAnActiveDrag()
        {
            rig.Frame(Floor);
            input.RightHeld = true;
            rig.Tick(0.1f);
            Assert.IsTrue(rig.Dragging);

            rig.SetRendering(false);

            Assert.IsFalse(rig.Dragging);
        }

        [Test]
        public void ANarrowerViewIsRefittedFromFurtherAway()
        {
            rig.Frame(Floor);
            float wide = DistanceToTarget();
            rig.ViewCamera.aspect = 0.5f;

            rig.Tick(0.1f);

            Assert.Greater(DistanceToTarget(), wide);
        }

        [Test]
        public void AnUnchangedAspectKeepsTheFramedDistance()
        {
            rig.Frame(Floor);
            float framed = DistanceToTarget();

            rig.Tick(0.1f);

            Assert.AreEqual(framed, DistanceToTarget(), 1e-3f);
        }

        [Test]
        public void ALongIdleStartsTheSlowDollyAroundTheFramedDistance()
        {
            rig.Frame(Floor);
            float framed = DistanceToTarget();

            rig.Tick(12f);

            float expected = framed * (1f + CameraMath.DollyOffset(12f, 12f));
            Assert.AreEqual(expected, DistanceToTarget(), 1e-3f);
            Assert.AreNotEqual(framed, DistanceToTarget(), "the dolly has moved the camera");
        }

        [Test]
        public void ZoomingInIsStoppedAtTheMinimumDistanceFromTheTarget()
        {
            rig.Frame(new Bounds(new Vector3(0f, 1f, 0f), new Vector3(6f, 2f, 6f)));
            float framed = DistanceToTarget();
            Assert.Greater(CameraMath.ClosestZoom(framed), CameraMath.MinZoom, "the fixture must be small enough for the distance cap to bind");
            input.Scroll = 3f;

            for (int index = 0; index < 40; index++)
            {
                rig.Tick(0.1f);
            }

            Assert.AreEqual(CameraMath.ClosestZoom(framed), rig.Zoom, 1e-4f);
            Assert.AreEqual(CameraMath.MinDistance, DistanceToTarget(), 1e-2f);
        }

        [Test]
        public void ZoomingInOnABigFloorStillReachesTheZoomFloor()
        {
            rig.Frame(Floor);
            input.Scroll = 3f;

            for (int index = 0; index < 60; index++)
            {
                rig.Tick(0.1f);
            }

            Assert.AreEqual(Mathf.Max(CameraMath.MinZoom, CameraMath.ClosestZoom(DistanceToTarget() / rig.Zoom)), rig.Zoom, 1e-3f);
        }

        [Test]
        public void TheLightThemeClearsToASolidDarkGreyOutsideTheHall()
        {
            rig.ApplyTheme(FloorTheme.Light);

            Camera camera = rig.ViewCamera;
            Assert.AreEqual(CameraClearFlags.SolidColor, camera.clearFlags);
            Assert.AreEqual(0.16f, camera.backgroundColor.r, 1e-4f);
            Assert.AreEqual(0.18f, camera.backgroundColor.g, 1e-4f);
            Assert.AreEqual(0.21f, camera.backgroundColor.b, 1e-4f);
        }

        [Test]
        public void TheDarkThemeClearsToADarkerSolidColourThanTheLightTheme()
        {
            rig.ApplyTheme(FloorTheme.Light);
            Color light = rig.ViewCamera.backgroundColor;

            rig.ApplyTheme(FloorTheme.Dark);

            Camera camera = rig.ViewCamera;
            Assert.AreEqual(CameraClearFlags.SolidColor, camera.clearFlags);
            Assert.AreEqual(0.05f, camera.backgroundColor.r, 1e-4f);
            Assert.AreEqual(0.06f, camera.backgroundColor.g, 1e-4f);
            Assert.AreEqual(0.08f, camera.backgroundColor.b, 1e-4f);
            Assert.Less(camera.backgroundColor.grayscale, light.grayscale);
        }

        [Test]
        public void ApplyingAThemeToARigWithoutACameraDoesNothing()
        {
            var bare = new GameObject("BareThemeRig");
            try
            {
                var bareRig = bare.AddComponent<CameraRig>();

                Assert.DoesNotThrow(() => bareRig.ApplyTheme(FloorTheme.Dark));
            }
            finally
            {
                Object.DestroyImmediate(bare);
            }
        }

        [Test]
        public void TheEngineLateUpdateTicksTheRigWithoutThrowing()
        {
            rig.Frame(Floor);

            Assert.DoesNotThrow(() => DirectorHarness.Invoke(rig, "LateUpdate"));
        }
    }
}
