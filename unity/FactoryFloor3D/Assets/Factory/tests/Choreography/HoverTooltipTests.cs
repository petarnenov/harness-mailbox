using Factory.Choreography;
using NUnit.Framework;
using UnityEngine;

namespace Factory.Tests.Choreography
{
    /// <summary>The hover panel: which text a pointer position yields, when it shows, and where it is placed.</summary>
    public sealed class HoverTooltipTests
    {
        const int ViewSize = 64;
        static readonly Vector2 ViewCentre = new Vector2(ViewSize / 2f, ViewSize / 2f);
        static readonly Vector2 ViewCorner = new Vector2(1f, 1f);

        GameObject cameraObject;
        GameObject targetObject;
        RenderTexture view;
        HoverTooltip tooltip;
        FakeFactoryInput input;

        [SetUp]
        public void CreateScene()
        {
            input = new FakeFactoryInput { Mouse = ViewCentre };
            FactoryInput.Source = input;
            view = new RenderTexture(ViewSize, ViewSize, 16);
            cameraObject = new GameObject("HoverCamera");
            Camera camera = cameraObject.AddComponent<Camera>();
            camera.targetTexture = view;
            camera.transform.position = new Vector3(0f, 0f, -5f);
            tooltip = cameraObject.AddComponent<HoverTooltip>();
            tooltip.Bind(camera);
            targetObject = new GameObject("HoverTarget");
            targetObject.AddComponent<BoxCollider>();
        }

        [TearDown]
        public void Destroy()
        {
            FactoryInput.UseUnityInput();
            Object.DestroyImmediate(targetObject);
            Object.DestroyImmediate(cameraObject);
            view.Release();
            Object.DestroyImmediate(view);
        }

        void Sync()
        {
            Physics.SyncTransforms();
        }

        void RunUpdate()
        {
            DirectorHarness.Invoke(tooltip, "Update");
        }

        [Test]
        public void ThePanelTextIsTheHeadingAboveTheDetail()
        {
            HoverInfo.Attach(targetObject, "Worker", "Lane A");
            Sync();

            Assert.AreEqual("Worker\nLane A", tooltip.Evaluate(ViewCentre));
        }

        [Test]
        public void ARobotWithoutDetailShowsTheHeadingOnly()
        {
            HoverInfo.Attach(targetObject, "Worker", null);
            Sync();

            Assert.AreEqual("Worker", tooltip.Evaluate(ViewCentre));
        }

        [Test]
        public void TheInfoOfTheParentIsUsedForAChildCollider()
        {
            Object.DestroyImmediate(targetObject.GetComponent<BoxCollider>());
            var child = new GameObject("Child");
            child.transform.SetParent(targetObject.transform, false);
            child.AddComponent<BoxCollider>();
            HoverInfo.Attach(targetObject, "Parent", "Detail");
            Sync();

            Assert.AreEqual("Parent\nDetail", tooltip.Evaluate(ViewCentre));
        }

        [Test]
        public void AColliderWithoutHoverInfoShowsNothing()
        {
            Sync();

            Assert.IsNull(tooltip.Evaluate(ViewCentre));
        }

        [Test]
        public void APointerThatMissesEveryColliderShowsNothing()
        {
            HoverInfo.Attach(targetObject, "Worker", "Lane A");
            Sync();

            Assert.IsNull(tooltip.Evaluate(ViewCorner));
        }

        [Test]
        public void ATriggerVolumeIsNotHoverable()
        {
            HoverInfo.Attach(targetObject, "Worker", "Lane A");
            targetObject.GetComponent<BoxCollider>().isTrigger = true;
            Sync();

            Assert.IsNull(tooltip.Evaluate(ViewCentre));
        }

        [Test]
        public void ATargetBeyondTheRayDistanceIsNotHoverable()
        {
            HoverInfo.Attach(targetObject, "Worker", "Lane A");
            targetObject.transform.position = new Vector3(0f, 0f, HoverTooltip.MaxRayDistance + 50f);
            Sync();

            Assert.IsNull(tooltip.Evaluate(ViewCentre));
        }

        [Test]
        public void AnActiveTooltipShowsTheTextOfWhatIsUnderTheMouse()
        {
            HoverInfo.Attach(targetObject, "Worker", "Lane A");
            Sync();
            tooltip.SetActive(true);

            RunUpdate();

            Assert.IsTrue(tooltip.Visible);
            Assert.AreEqual("Worker\nLane A", tooltip.Text);
        }

        [Test]
        public void MovingOffTheTargetHidesThePanel()
        {
            HoverInfo.Attach(targetObject, "Worker", "Lane A");
            Sync();
            tooltip.SetActive(true);
            RunUpdate();
            input.Mouse = ViewCorner;

            RunUpdate();

            Assert.IsFalse(tooltip.Visible);
        }

        [Test]
        public void AnInactiveTooltipNeverShows()
        {
            HoverInfo.Attach(targetObject, "Worker", "Lane A");
            Sync();

            RunUpdate();

            Assert.IsFalse(tooltip.Active);
            Assert.IsFalse(tooltip.Visible);
        }

        [Test]
        public void SwitchingTheTooltipOffHidesAVisiblePanel()
        {
            HoverInfo.Attach(targetObject, "Worker", "Lane A");
            Sync();
            tooltip.SetActive(true);
            RunUpdate();
            Assert.IsTrue(tooltip.Visible);

            tooltip.SetActive(false);

            Assert.IsFalse(tooltip.Active);
            Assert.IsFalse(tooltip.Visible);
        }

        [Test]
        public void WithoutAMouseThePanelStaysHidden()
        {
            HoverInfo.Attach(targetObject, "Worker", "Lane A");
            Sync();
            tooltip.SetActive(true);
            input.HasMouse = false;

            RunUpdate();

            Assert.IsFalse(tooltip.Visible);
        }

        [Test]
        public void WithoutABoundCameraThePanelStaysHidden()
        {
            var unbound = cameraObject.AddComponent<HoverTooltip>();
            DirectorHarness.Invoke(unbound, "Update");
            unbound.SetActive(true);

            DirectorHarness.Invoke(unbound, "Update");

            Assert.IsFalse(unbound.Visible);
        }

        [Test]
        public void ADrawCallWhileHiddenDoesNothing()
        {
            Assert.DoesNotThrow(() => DirectorHarness.Invoke(tooltip, "OnGUI"));
        }

        [Test]
        public void ThePanelStyleIsWhiteLeftAlignedTextWithPaddingAndLeavesTheBaseStyleAlone()
        {
            var baseStyle = new GUIStyle();

            GUIStyle created = HoverTooltip.CreateStyle(baseStyle);

            Assert.AreEqual(TextAnchor.UpperLeft, created.alignment);
            Assert.AreEqual(14, created.fontSize);
            Assert.AreEqual(8, created.padding.left);
            Assert.AreEqual(8, created.padding.right);
            Assert.AreEqual(6, created.padding.top);
            Assert.AreEqual(6, created.padding.bottom);
            Assert.AreEqual(Color.white, created.normal.textColor);
            Assert.AreEqual(0, baseStyle.fontSize);
            Assert.AreNotEqual(Color.white, baseStyle.normal.textColor);
        }

        [Test]
        public void ThePanelSitsBelowAndRightOfTheCursorInTopLeftCoordinates()
        {
            input.Mouse = new Vector2(100f, 200f);
            tooltip.SetActive(true);
            RunUpdate();

            Rect panel = tooltip.PanelRect(new Vector2(50f, 20f), new Vector2(800f, 600f));

            Assert.AreEqual(new Rect(114f, 414f, 50f, 20f), panel);
        }

        [Test]
        public void ThePanelFlipsToTheLeftOfTheCursorNearTheRightEdge()
        {
            input.Mouse = new Vector2(790f, 200f);
            tooltip.SetActive(true);
            RunUpdate();

            Rect panel = tooltip.PanelRect(new Vector2(50f, 20f), new Vector2(800f, 600f));

            Assert.AreEqual(726f, panel.x, 1e-4f);
            Assert.AreEqual(414f, panel.y, 1e-4f);
        }
    }
}
