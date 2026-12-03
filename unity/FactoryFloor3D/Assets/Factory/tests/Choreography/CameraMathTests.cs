using Factory.Choreography;
using NUnit.Framework;
using UnityEngine;

namespace Factory.Tests.Choreography
{
    public sealed class CameraMathTests
    {
        [Test]
        public void FitDistanceOfAFlatWideBoxIsItsHalfWidthOverTheHorizontalTangentWithMargin()
        {
            float distance = CameraMath.FitDistance(new Vector3(10f, 0f, 0f), 90f, 1f, 0f);

            Assert.AreEqual(5f * 1.08f, distance, 1e-4f);
        }

        [Test]
        public void ABiggerFloorNeedsTheCameraFurtherAway()
        {
            float small = CameraMath.FitDistance(new Vector3(20f, 4f, 8f), 40f, 1.78f, CameraMath.DefaultPitch);
            float large = CameraMath.FitDistance(new Vector3(40f, 4f, 16f), 40f, 1.78f, CameraMath.DefaultPitch);

            Assert.Greater(small, 0f);
            Assert.Greater(large, small);
        }

        [Test]
        public void ANarrowerViewNeedsTheCameraFurtherAway()
        {
            Vector3 size = new Vector3(30f, 4f, 10f);

            Assert.Greater(CameraMath.FitDistance(size, 40f, 0.6f, 42f), CameraMath.FitDistance(size, 40f, 2f, 42f));
        }

        [Test]
        public void ExtremeFovAndAspectAreClampedInsteadOfBreakingTheDistance()
        {
            Vector3 size = new Vector3(10f, 2f, 5f);

            Assert.IsFalse(float.IsNaN(CameraMath.FitDistance(size, 0f, 0f, 42f)));
            Assert.IsFalse(float.IsInfinity(CameraMath.FitDistance(size, 0f, 0f, 42f)));
            Assert.IsFalse(float.IsNaN(CameraMath.FitDistance(size, 400f, -1f, 42f)));
        }

        [TestCase(5f, 18f)]
        [TestCase(40f, 40f)]
        [TestCase(95f, 75f)]
        public void PitchIsClamped(float degrees, float expected)
        {
            Assert.AreEqual(expected, CameraMath.ClampPitch(degrees));
        }

        [TestCase(-120f, -120f)]
        [TestCase(12f, 12f)]
        [TestCase(190f, -170f)]
        [TestCase(-200f, 160f)]
        [TestCase(540f, -180f)]
        public void YawWrapsAroundInsteadOfStopping(float degrees, float expected)
        {
            Assert.AreEqual(expected, CameraMath.WrapYaw(degrees), 1e-4f);
        }

        [Test]
        public void ScrollingUpZoomsInAndDownZoomsOutByTenPercentPerNotch()
        {
            Assert.AreEqual(0.9f, CameraMath.ZoomAfter(1f, 1f), 1e-5f);
            Assert.AreEqual(1.1f, CameraMath.ZoomAfter(1f, -1f), 1e-5f);
            Assert.AreEqual(1f, CameraMath.ZoomAfter(1f, 0f));
        }

        [Test]
        public void AHugeScrollIsLimitedToThreeNotchesAndZoomStaysInRange()
        {
            Assert.AreEqual(0.7f, CameraMath.ZoomAfter(1f, 50f), 1e-5f);
            Assert.AreEqual(CameraMath.MinZoom, CameraMath.ZoomAfter(0.11f, 3f));
            Assert.AreEqual(CameraMath.MaxZoom, CameraMath.ZoomAfter(1.39f, -3f));
        }

        [Test]
        public void TheDefaultViewIsAThirtyFiveDegreePitchTurnedTwentyDegreesWithAWideZoomRange()
        {
            Assert.AreEqual(35f, CameraMath.DefaultPitch);
            Assert.AreEqual(-20f, CameraMath.DefaultYaw);
            Assert.AreEqual(4f, CameraMath.MinDistance);
            Assert.AreEqual(0.1f, CameraMath.MinZoom);
        }

        [Test]
        public void ANoYawFootprintIsTheBoxItself()
        {
            Assert.AreEqual(new Vector3(30f, 4f, 12f), CameraMath.YawedFootprint(new Vector3(30f, 4f, 12f), 0f));
        }

        [Test]
        public void ANinetyDegreeYawSwapsTheGroundSidesAndKeepsTheHeight()
        {
            Vector3 footprint = CameraMath.YawedFootprint(new Vector3(30f, 4f, 12f), 90f);

            Assert.AreEqual(12f, footprint.x, 1e-3f);
            Assert.AreEqual(4f, footprint.y, 1e-6f);
            Assert.AreEqual(30f, footprint.z, 1e-3f);
        }

        [TestCase(20f)]
        [TestCase(-20f)]
        public void ATwentyDegreeYawWidensBothGroundSidesTheSameInEitherDirection(float yaw)
        {
            Vector3 footprint = CameraMath.YawedFootprint(new Vector3(30f, 4f, 12f), yaw);

            Assert.AreEqual(30f * Mathf.Cos(20f * Mathf.Deg2Rad) + 12f * Mathf.Sin(20f * Mathf.Deg2Rad), footprint.x, 1e-3f);
            Assert.AreEqual(30f * Mathf.Sin(20f * Mathf.Deg2Rad) + 12f * Mathf.Cos(20f * Mathf.Deg2Rad), footprint.z, 1e-3f);
            Assert.AreEqual(4f, footprint.y, 1e-6f);
        }

        [Test]
        public void TheClosestZoomKeepsTheCameraAtLeastTheMinimumDistanceAway()
        {
            Assert.AreEqual(0.2f, CameraMath.ClosestZoom(20f), 1e-5f);
        }

        [Test]
        public void TheClosestZoomStaysInsideTheZoomRange()
        {
            Assert.AreEqual(CameraMath.MaxZoom, CameraMath.ClosestZoom(2f), "a tiny framed distance cannot demand zooming out further than the maximum");
            Assert.AreEqual(CameraMath.MaxZoom, CameraMath.ClosestZoom(0f), "a zero distance is guarded");
            Assert.AreEqual(CameraMath.MinZoom, CameraMath.ClosestZoom(1000f));
        }

        [Test]
        public void TheIdleDollyWaitsThenRampsUpAndStaysSmall()
        {
            float quarterWave = Mathf.PI / 2f / CameraMath.DollyRate;

            Assert.AreEqual(0f, CameraMath.DollyOffset(quarterWave, CameraMath.IdleDelaySeconds - 0.1f));
            Assert.AreEqual(CameraMath.DollyAmplitude, CameraMath.DollyOffset(quarterWave, CameraMath.IdleDelaySeconds * 2f), 1e-5f);
            Assert.AreEqual(CameraMath.DollyAmplitude * 0.5f, CameraMath.DollyOffset(quarterWave, CameraMath.IdleDelaySeconds * 1.5f), 1e-5f);
        }

        [Test]
        public void PoseLooksAtTheTargetFromTheGivenDistance()
        {
            CameraMath.Pose(new Vector3(0f, 0f, 10f), 0f, 0f, 5f, out Vector3 position, out Quaternion rotation);

            Assert.AreEqual(0f, Vector3.Distance(new Vector3(0f, 0f, 5f), position), 1e-5f);
            Assert.AreEqual(0f, Quaternion.Angle(Quaternion.identity, rotation), 1e-3f);

            CameraMath.Pose(new Vector3(0f, 0f, 10f), 0f, 90f, 5f, out Vector3 above, out Quaternion down);
            Assert.AreEqual(0f, Vector3.Distance(new Vector3(0f, 5f, 10f), above), 1e-4f);
            Assert.AreEqual(0f, Vector3.Distance(Vector3.down, down * Vector3.forward), 1e-4f);
        }

        [Test]
        public void TheTooltipSitsBesideTheCursor()
        {
            Vector2 place = TooltipLayout.Place(new Vector2(100f, 100f), new Vector2(50f, 20f), new Vector2(800f, 600f));

            Assert.AreEqual(new Vector2(114f, 114f), place);
        }

        [Test]
        public void TheTooltipFlipsToTheOtherSideNearTheRightAndBottomEdges()
        {
            Vector2 screen = new Vector2(800f, 600f);
            Vector2 size = new Vector2(50f, 20f);

            Assert.AreEqual(new Vector2(726f, 114f), TooltipLayout.Place(new Vector2(790f, 100f), size, screen));
            Assert.AreEqual(new Vector2(114f, 556f), TooltipLayout.Place(new Vector2(100f, 590f), size, screen));
            Assert.AreEqual(new Vector2(726f, 556f), TooltipLayout.Place(new Vector2(790f, 590f), size, screen));
        }

        [Test]
        public void TheTooltipNeverLeavesTheTopLeftCorner()
        {
            Vector2 place = TooltipLayout.Place(new Vector2(5f, 5f), new Vector2(900f, 900f), new Vector2(800f, 600f));

            Assert.AreEqual(Vector2.zero, place);
        }

        [Test]
        public void TheBalloonScaleIsOneAtNineHundredPixelsAndGrowsWithTheView()
        {
            Assert.AreEqual(1f, TooltipLayout.Scale(900f), 1e-5f);
            Assert.AreEqual(1.5f, TooltipLayout.Scale(1350f), 1e-5f);
        }

        [TestCase(300f, 1f)]
        [TestCase(0f, 1f)]
        [TestCase(1800f, 2f)]
        [TestCase(5000f, 2f)]
        public void TheBalloonScaleIsClampedBetweenOneAndTwo(float height, float expected)
        {
            Assert.AreEqual(expected, TooltipLayout.Scale(height), 1e-5f);
        }

        [Test]
        public void TheHeadingIsAtLeastTwentyAndTheBodyEighteenPixels()
        {
            Assert.GreaterOrEqual(TooltipLayout.FontSize(TooltipLayout.HeadingFontSize, TooltipLayout.Scale(900f)), 20);
            Assert.GreaterOrEqual(TooltipLayout.FontSize(TooltipLayout.BodyFontSize, TooltipLayout.Scale(900f)), 18);
            Assert.AreEqual(44, TooltipLayout.FontSize(TooltipLayout.HeadingFontSize, 2f));
            Assert.AreEqual(36, TooltipLayout.FontSize(TooltipLayout.BodyFontSize, 2f));
        }

        [Test]
        public void TheBalloonWrapsAtItsMaximumWidth()
        {
            Assert.AreEqual(460f, TooltipLayout.TextWidth(2000f, 300f, 1f));
            Assert.AreEqual(920f, TooltipLayout.TextWidth(300f, 2000f, 2f));
        }

        [Test]
        public void TheBalloonGrowsToFitItsMeasuredText()
        {
            Assert.AreEqual(201f, TooltipLayout.TextWidth(120f, 200.2f, 1f));
            Assert.AreEqual(new Vector2(228f, 114f), TooltipLayout.PanelSize(200f, 30f, 50f, 1f));
            Assert.AreEqual(new Vector2(228f, 58f), TooltipLayout.PanelSize(200f, 30f, 0f, 1f), "no gap without a body");
            Assert.AreEqual(new Vector2(256f, 148f), TooltipLayout.PanelSize(200f, 30f, 50f, 2f));
        }

        [Test]
        public void TheTailPointsAtTheCursorFromTheNearestCorner()
        {
            var cursor = new Vector2(100f, 100f);
            float tail = TooltipLayout.TailSize;

            var belowRight = new Rect(114f, 114f, 200f, 80f);
            Assert.AreEqual(new Rect(100f, 100f, tail, tail), TooltipLayout.TailRect(cursor, belowRight));
            Assert.AreEqual(new Rect(0f, 0f, 1f, 1f), TooltipLayout.TailCoords(cursor, belowRight));

            var aboveLeft = new Rect(-214f, -94f, 200f, 80f);
            Assert.AreEqual(new Rect(100f - tail, 100f - tail, tail, tail), TooltipLayout.TailRect(cursor, aboveLeft));
            Assert.AreEqual(new Rect(1f, 1f, -1f, -1f), TooltipLayout.TailCoords(cursor, aboveLeft));

            var belowLeft = new Rect(-114f, 114f, 200f, 80f);
            Assert.AreEqual(new Rect(100f - tail, 100f, tail, tail), TooltipLayout.TailRect(cursor, belowLeft));
            Assert.AreEqual(new Rect(1f, 0f, -1f, 1f), TooltipLayout.TailCoords(cursor, belowLeft));
        }

        [Test]
        public void ZoomTowardsKeepsTheAnchorAndScalesTheTargetOffset()
        {
            Vector3 anchor = new Vector3(4f, 0f, 2f);

            Vector3 zoomed = CameraMath.ZoomTowards(new Vector3(0f, 0f, 0f), anchor, 0.5f);

            Assert.AreEqual(new Vector3(2f, 0f, 1f), zoomed);
            Assert.AreEqual(anchor, CameraMath.ZoomTowards(anchor, anchor, 0.5f));
        }

        [Test]
        public void ZoomTowardsWithAnUnchangedDistanceKeepsTheTarget()
        {
            Vector3 target = new Vector3(-3f, 0f, 7f);

            Assert.AreEqual(target, CameraMath.ZoomTowards(target, new Vector3(5f, 0f, 5f), 1f));
        }

        [Test]
        public void ClampToFootprintLimitsTheGroundAxesAndKeepsTheHeight()
        {
            Bounds floor = new Bounds(new Vector3(0f, 2f, 0f), new Vector3(10f, 4f, 6f));

            Assert.AreEqual(new Vector3(5f, 9f, -3f), CameraMath.ClampToFootprint(new Vector3(20f, 9f, -20f), floor));
            Assert.AreEqual(new Vector3(1f, 0f, 2f), CameraMath.ClampToFootprint(new Vector3(1f, 0f, 2f), floor));
        }
    }
}
