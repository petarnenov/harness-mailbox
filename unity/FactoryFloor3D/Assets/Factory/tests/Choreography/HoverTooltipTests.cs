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
        public void TheHeadingStyleIsBoldAndLargerThanTheBodyAndBothWrapWithoutTouchingTheBaseStyle()
        {
            var baseStyle = new GUIStyle();

            GUIStyle headingStyle = HoverTooltip.CreateHeadingStyle(baseStyle, 1f);
            GUIStyle bodyStyle = HoverTooltip.CreateBodyStyle(baseStyle, 1f);

            Assert.AreEqual(FontStyle.Bold, headingStyle.fontStyle);
            Assert.AreEqual(FontStyle.Normal, bodyStyle.fontStyle);
            Assert.AreEqual(22, headingStyle.fontSize);
            Assert.AreEqual(18, bodyStyle.fontSize);
            Assert.AreEqual(Color.white, headingStyle.normal.textColor);
            Assert.IsTrue(headingStyle.wordWrap && bodyStyle.wordWrap);
            Assert.IsFalse(headingStyle.richText || bodyStyle.richText, "record texts are shown literally");
            Assert.AreEqual(TextAnchor.UpperLeft, bodyStyle.alignment);
            Assert.AreEqual(44, HoverTooltip.CreateHeadingStyle(baseStyle, 2f).fontSize);
            Assert.AreEqual(0, baseStyle.fontSize);
            Assert.IsFalse(baseStyle.wordWrap);
        }

        [Test]
        public void TheBalloonTextureHasRoundedTransparentCornersALightOutlineAndADarkFill()
        {
            Texture2D texture = HoverTooltip.BalloonTexture();
            try
            {
                int last = texture.width - 1;
                int middle = texture.width / 2;
                Assert.AreEqual(0f, texture.GetPixel(0, 0).a, 1e-3f);
                Assert.AreEqual(0f, texture.GetPixel(last, last).a, 1e-3f);
                Color outline = texture.GetPixel(middle, 0);
                Color fill = texture.GetPixel(middle, middle);
                Assert.Greater(outline.b, 0.9f);
                Assert.Less(fill.r, 0.2f);
                Assert.Greater(fill.a, 0.9f);
                GUIStyle panel = HoverTooltip.CreatePanelStyle(texture);
                Assert.AreSame(texture, panel.normal.background);
                Assert.AreEqual(TooltipLayout.CornerRadius, panel.border.left);
                Assert.AreEqual(TooltipLayout.CornerRadius, panel.border.bottom);
            }
            finally
            {
                Object.DestroyImmediate(texture);
            }
        }

        [Test]
        public void TheTailTextureHasItsTipTopLeftAndWidensTowardsTheOppositeCorner()
        {
            Texture2D texture = HoverTooltip.TailTexture();
            try
            {
                int last = texture.width - 1;
                Assert.Greater(texture.GetPixel(0, last).a, 0.9f, "tip at the top left");
                Assert.Greater(texture.GetPixel(last, 0).a, 0.9f, "wide end at the bottom right");
                Assert.AreEqual(0f, texture.GetPixel(last, last).a, 1e-3f);
                Assert.AreEqual(0f, texture.GetPixel(0, 0).a, 1e-3f);
            }
            finally
            {
                Object.DestroyImmediate(texture);
            }
        }

        [Test]
        public void RobotAndBoxHoversShareOneBalloonWithTheHeadingAboveTheDetail()
        {
            var box = BoxActor.Create(new Factory.Data.FactoryBox("t-1", "Fix login", "alpha", "s1", string.Empty, false, new[] { "GEO-7" }), "Lane A", targetObject.transform);
            box.Show(true);
            Object.DestroyImmediate(targetObject.GetComponent<BoxCollider>());
            Sync();
            tooltip.SetActive(true);

            RunUpdate();

            Assert.IsTrue(tooltip.Visible);
            Assert.AreEqual("GEO-7", tooltip.Heading);
            Assert.AreEqual("Fix login\nLane A", tooltip.Detail);

            Object.DestroyImmediate(targetObject);
            targetObject = new GameObject("HoverTarget");
            targetObject.AddComponent<BoxCollider>();
            HoverInfo.Attach(targetObject, "Worker", "Lane A");
            Sync();

            RunUpdate();

            Assert.AreEqual("Worker", tooltip.Heading);
            Assert.AreEqual("Lane A", tooltip.Detail);
        }

        [Test]
        public void TheBalloonHoldsTheWrappedTextBesideTheCursorWithTheTailAtTheCursor()
        {
            HoverInfo.Attach(targetObject, "GEO-7", "A very long task title that has to wrap onto more than one line of the balloon\nLane A");
            Sync();
            tooltip.SetActive(true);
            RunUpdate();
            tooltip.EnsureStyles(new GUIStyle(), 1f);
            var screen = new Vector2(ViewSize * 40f, ViewSize * 40f);

            Balloon balloon = tooltip.Measure(screen);

            var cursor = new Vector2(ViewCentre.x, screen.y - ViewCentre.y);
            Assert.AreEqual(cursor.x + TooltipLayout.CursorOffset, balloon.Panel.x, 1e-3f, "right of the cursor");
            Assert.AreEqual(cursor.y - TooltipLayout.CursorOffset, balloon.Panel.yMax, 1e-3f, "above the cursor near the bottom edge");
            Assert.AreEqual(new Rect(cursor.x, cursor.y - TooltipLayout.TailSize, TooltipLayout.TailSize, TooltipLayout.TailSize), balloon.Tail);
            Assert.AreEqual(new Rect(0f, 1f, 1f, -1f), balloon.TailCoords);
            Assert.LessOrEqual(balloon.Heading.width, TooltipLayout.MaxTextWidth);
            Assert.Greater(balloon.Body.height, 0f);
            Assert.Greater(balloon.Body.y, balloon.Heading.yMax);
            Assert.LessOrEqual(balloon.Body.yMax, balloon.Panel.yMax - TooltipLayout.Padding + 1e-3f);
            Assert.AreEqual(balloon.Panel.x + TooltipLayout.Padding, balloon.Heading.x, 1e-3f);
        }

        [Test]
        public void StylesAreBuiltOnceAndRebuiltOnlyWhenTheScaleChanges()
        {
            var baseStyle = new GUIStyle();
            tooltip.EnsureStyles(baseStyle, 1f);
            GUIStyle first = tooltip.HeadingStyle;
            GUIStyle panel = tooltip.PanelStyle;

            tooltip.EnsureStyles(baseStyle, 1f);
            Assert.AreSame(first, tooltip.HeadingStyle);

            tooltip.EnsureStyles(baseStyle, 2f);
            Assert.AreNotSame(first, tooltip.HeadingStyle);
            Assert.AreEqual(36, tooltip.BodyStyle.fontSize);
            Assert.AreSame(panel, tooltip.PanelStyle, "the balloon texture is made once");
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
