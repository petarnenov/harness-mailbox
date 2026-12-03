using Factory.Choreography;
using Factory.Data;
using NUnit.Framework;
using UnityEngine;

namespace Factory.Tests.Choreography
{
    public sealed class BoxActorTests
    {
        GameObject container;

        [SetUp]
        public void CreateContainer()
        {
            container = new GameObject("TestBoxContainer");
            container.transform.position = new Vector3(5f, 0f, 5f);
        }

        [TearDown]
        public void Destroy()
        {
            Object.DestroyImmediate(container);
        }

        BoxActor Create(string taskId = "task-1234567890", string title = "Fix login")
        {
            return BoxActor.Create(new FactoryBox(taskId, title, "alpha", "s1", string.Empty, false), "Lane A", container.transform);
        }

        [TestCase("abcdefghij", "abcdefgh")]
        [TestCase("short", "short")]
        [TestCase("exactly8", "exactly8")]
        [TestCase("", "")]
        [TestCase(null, "")]
        public void TheBoxLabelIsTheFirstEightCharactersOfTheTaskId(string taskId, string expected)
        {
            Assert.AreEqual(expected, BoxActor.ShortId(taskId));
        }

        [Test]
        public void ANewBoxIsHiddenNamedAfterItsTaskAndCarriesTheHoverTexts()
        {
            BoxActor box = Create();
            Transform root = container.transform.Find("Box_task-123");

            Assert.IsNotNull(root);
            Assert.IsFalse(box.Visible);
            Assert.AreEqual("task-1234567890", box.TaskId);
            var info = root.GetComponent<HoverInfo>();
            Assert.AreEqual("Fix login", info.Heading);
            Assert.AreEqual("Lane A", info.Detail);
            Assert.AreEqual(BoxSpots.BoxSize, root.GetComponent<BoxCollider>().size);
        }

        [Test]
        public void ABoxWithTicketKeysShowsThemAboveTheTitleAndLane()
        {
            BoxActor.Create(new FactoryBox("t-1", "Fix login", "alpha", "s1", string.Empty, false, new[] { "GEO-7", "GEO-12" }), "Lane A", container.transform);

            var info = container.transform.Find("Box_t-1").GetComponent<HoverInfo>();

            Assert.AreEqual("GEO-7, GEO-12", info.Heading);
            Assert.AreEqual("Fix login\nLane A", info.Detail);
        }

        [Test]
        public void ABoxWithoutTicketKeysShowsItsTitleAboveTheLane()
        {
            BoxActor.Create(new FactoryBox("t-1", "Fix login", "alpha", "s1", string.Empty, false, new string[0]), "Lane A", container.transform);

            var info = container.transform.Find("Box_t-1").GetComponent<HoverInfo>();

            Assert.AreEqual("Fix login", info.Heading);
            Assert.AreEqual("Lane A", info.Detail);
        }

        [Test]
        public void ABoxWithoutATitleIsNamedByItsTaskId()
        {
            Create("t-1", string.Empty);

            Assert.AreEqual("t-1", container.transform.Find("Box_t-1").GetComponent<HoverInfo>().Heading);
        }

        [Test]
        public void TheBoxShowsItsLabelAsText()
        {
            Create();

            TextMesh[] texts = container.GetComponentsInChildren<TextMesh>(true);

            Assert.AreEqual(1, texts.Length);
            Assert.AreEqual("task-123", texts[0].text);
        }

        [Test]
        public void ShowAndSetWorldMoveTheBox()
        {
            BoxActor box = Create();

            box.Show(true);
            box.SetWorld(new Vector3(1f, 2f, 3f));

            Assert.IsTrue(box.Visible);
            Assert.AreEqual(new Vector3(1f, 2f, 3f), box.WorldPosition);
            box.Show(false);
            Assert.IsFalse(box.Visible);
        }

        [Test]
        public void AttachPutsTheBoxUnderARobotAnchorAndDetachReturnsItInPlace()
        {
            BoxActor box = Create();
            box.Show(true);
            var anchor = new GameObject("TestAnchor");
            anchor.transform.SetParent(container.transform, false);
            anchor.transform.position = new Vector3(8f, 1f, 8f);
            anchor.transform.rotation = Quaternion.Euler(0f, 45f, 0f);

            box.AttachTo(anchor.transform);
            Assert.AreEqual(0f, Vector3.Distance(anchor.transform.position, box.WorldPosition), 1e-4f);

            box.AttachTo(anchor.transform, new Vector3(0f, 0.5f, 0f));
            Assert.AreEqual(0f, Vector3.Distance(new Vector3(8f, 1.5f, 8f), box.WorldPosition), 1e-4f);

            anchor.transform.position = new Vector3(20f, 1f, 20f);
            Vector3 carriedAt = box.WorldPosition;
            box.Detach();
            anchor.transform.position = Vector3.zero;

            Assert.AreEqual(0f, Vector3.Distance(carriedAt, box.WorldPosition), 1e-4f, "a detached box stays where it was released");
            Assert.IsNotNull(container.transform.Find("Box_task-123"), "the box is a direct child of the container again");
        }

        [Test]
        public void DetachStandsTheBoxUprightInTheContainerOrientation()
        {
            BoxActor box = Create();
            var anchor = new GameObject("TestTiltedAnchor");
            anchor.transform.rotation = Quaternion.Euler(30f, 60f, 10f);
            box.AttachTo(anchor.transform);

            box.Detach();

            Transform root = container.transform.Find("Box_task-123");
            Assert.AreEqual(0f, Quaternion.Angle(container.transform.rotation, root.rotation), 1e-3f);
            Object.DestroyImmediate(anchor);
        }
    }
}
