using System;
using System.Collections.Generic;
using System.Linq;
using Factory.Floor;
using NUnit.Framework;
using UnityEngine;

namespace Factory.Tests.Floor
{
    public sealed class FloorBuilderTests
    {
        FloorFixture fixture;

        [TearDown]
        public void DestroyFloor()
        {
            if (fixture != null)
            {
                fixture.Dispose();
                fixture = null;
            }
        }

        static TextMesh FindText(Transform root, string text)
        {
            return root.GetComponentsInChildren<TextMesh>(true).FirstOrDefault(mesh => mesh.text == text);
        }

        [Test]
        public void BuildsBeltPerLane()
        {
            fixture = new FloorFixture(3);

            Assert.AreEqual(3, fixture.Floor.Lanes.Count);
            var scrollers = new HashSet<BeltScroller>();
            for (int index = 0; index < 3; index++)
            {
                LaneAnchors lane = fixture.Floor.Lanes[index];
                Transform belt = lane.Root.Find("Belt");
                Assert.IsNotNull(belt, "lane " + index + " has a belt");
                Transform surface = belt.Find("BeltSurface");
                Assert.IsNotNull(surface);
                Assert.AreSame(surface.GetComponent<BeltScroller>(), lane.Scroller);
                Assert.AreEqual(FloorMetrics.BeltLength, belt.Find("BeltBody").localScale.x, 1e-4f);
                Assert.AreEqual("Lane_" + index, lane.Root.name);
                Assert.AreEqual(FloorMetrics.LaneZ(index), lane.Root.localPosition.z, 1e-4f);
                scrollers.Add(lane.Scroller);
            }
            Assert.AreEqual(3, scrollers.Count, "each lane scrolls on its own");
        }

        [Test]
        public void EachLaneHasSixSlotsOnTopOfItsBeltAndAisleLines()
        {
            fixture = new FloorFixture(2, FloorTheme.Light, new Vector3(10f, 0f, 5f));

            for (int index = 0; index < 2; index++)
            {
                LaneAnchors lane = fixture.Floor.Lanes[index];
                Assert.AreEqual(FloorMetrics.SlotCount, lane.SlotPositions.Length);
                for (int slot = 0; slot < FloorMetrics.SlotCount; slot++)
                {
                    Vector3 expected = fixture.Root.TransformPoint(FloorMetrics.SlotPosition(index, slot));
                    Assert.AreEqual(0f, Vector3.Distance(expected, lane.SlotPositions[slot]), 1e-4f);
                    Assert.AreEqual(0f, Vector3.Distance(expected, fixture.Floor.GetSlotPosition(index, slot)), 1e-4f);
                }
                Assert.AreEqual(4, lane.Root.Find("AisleLines").childCount);
            }
        }

        [Test]
        public void SlotLookupClampsTheSlotToTheBelt()
        {
            fixture = new FloorFixture(1);

            Assert.AreEqual(fixture.Floor.GetSlotPosition(0, 5), fixture.Floor.GetSlotPosition(0, 40));
            Assert.AreEqual(fixture.Floor.GetSlotPosition(0, 0), fixture.Floor.GetSlotPosition(0, -2));
        }

        [Test]
        public void BuildsStationsAndCheckpoints()
        {
            fixture = new FloorFixture(2);

            foreach (LaneAnchors lane in fixture.Floor.Lanes)
            {
                Assert.AreEqual(FloorMetrics.StationCount, lane.StationAnchors.Length);
                for (int station = 0; station < FloorMetrics.StationCount; station++)
                {
                    Vector3 expected = FloorMetrics.StationPosition(lane.Index, station);
                    Assert.AreEqual(0f, Vector3.Distance(expected, lane.GetStationAnchor(station).Position), 1e-4f, "station " + station);
                    Assert.IsNotNull(lane.Root.Find("Stations/Pad" + station), "pad " + station);
                }
                AssertCheckpoint(lane, lane.G1, FloorMetrics.G1Slot);
                AssertCheckpoint(lane, lane.G2, FloorMetrics.G2Slot);
            }
        }

        static void AssertCheckpoint(LaneAnchors lane, GateAnchors gate, int slot)
        {
            Assert.AreEqual(FloorMetrics.SlotX(slot), gate.Position.x, 1e-4f);
            Assert.AreEqual(FloorMetrics.LaneZ(lane.Index), gate.Position.z, 1e-4f);
            Assert.AreEqual(FloorMetrics.BeltTopHeight, gate.Position.y, 1e-4f);
            Assert.IsNotNull(gate.Arm);
            Assert.IsNotNull(gate.RedLight);
            Assert.IsNotNull(gate.RedLamp);
            Assert.AreEqual(FloorMetrics.AisleZ(lane.Index, AisleSide.North), gate.Inspector.Position.z, 1e-4f);
            Assert.AreEqual(180f, gate.Inspector.YawDegrees, 1e-3f, "the inspector faces the belt");
        }

        [Test]
        public void CheckpointAlarmSwitchesTheRedLightOnAndOff()
        {
            fixture = new FloorFixture(1);
            GateAnchors gate = fixture.Floor.Lanes[0].G1;

            Assert.IsFalse(gate.RedLight.enabled);
            gate.SetAlarm(true);
            Assert.IsTrue(gate.RedLight.enabled);
            gate.SetAlarm(false);
            Assert.IsFalse(gate.RedLight.enabled);
        }

        [Test]
        public void BuildsGateDoorCarOffice()
        {
            fixture = new FloorFixture(2);

            foreach (LaneAnchors lane in fixture.Floor.Lanes)
            {
                float laneZ = FloorMetrics.LaneZ(lane.Index);
                Assert.AreEqual("Curtain", lane.InGate.Panel.name);
                Assert.AreEqual(FloorMetrics.InGateX, lane.InGate.Position.x, 1e-4f);
                Assert.AreEqual(laneZ, lane.InGate.Position.z, 1e-4f);
                Assert.AreEqual(90f, lane.InGate.Stand.YawDegrees, 1e-3f);
                Assert.Less(lane.InGate.Stand.Position.x, 0f, "the stand is outside the belt start");

                Assert.AreEqual("DoorLeaf", lane.OutDoor.Panel.name);
                Assert.AreEqual(FloorMetrics.OutDoorX, lane.OutDoor.Position.x, 1e-4f);
                Assert.Greater(lane.OutDoor.Stand.Position.x, FloorMetrics.BeltLength, "the stand is outside the belt end");

                Assert.AreEqual("Car", lane.Car.Car.name);
                Assert.AreEqual(FloorMetrics.RoadX, lane.Car.Parked.Position.x, 1e-4f);
                Assert.Less(lane.Car.Arrive.Position.z, lane.Car.Parked.Position.z);
                Assert.Greater(lane.Car.Depart.Position.z, lane.Car.Parked.Position.z);
            }

            OfficeAnchors office = fixture.Floor.Office;
            Assert.AreEqual("Office", office.Booth.name);
            Assert.Greater(office.Entrance.Position.x, office.Doorway.x, "the entrance is outside the booth door, toward the lanes");
            Assert.Greater(office.Doorway.x, office.Desk.Position.x, "the desk is inside");
            Assert.Less(office.Entrance.Position.x, 0f, "the office is west of the belt start");
            Assert.Greater(office.MoneyBox.y, 0.5f);
        }

        static int CountNamed(Transform root, string name)
        {
            return root.GetComponentsInChildren<Transform>(true).Count(child => child.name == name);
        }

        [Test]
        public void TheFloorHasExactlyOneOfficeWhateverTheLaneCount()
        {
            fixture = new FloorFixture(3);

            Assert.AreEqual(1, CountNamed(fixture.Root, "Office"), "one office booth");
            Assert.AreEqual(1, CountNamed(fixture.Root, "MoneyBox"), "one money box");
            Assert.AreEqual(1, fixture.Root.GetComponentsInChildren<TextMesh>(true).Count(mesh => mesh.text == "OFFICE"), "one OFFICE sign");
            Transform booth = fixture.Floor.Office.Booth;
            Assert.AreSame(fixture.Floor.Lanes[0].Root, booth.parent, "the office stands beside the first lane");
            Assert.AreEqual(new Vector3(-6.6f, 0f, 1.35f), booth.localPosition);
        }

        [Test]
        public void AFloorWithoutLanesHasNoOffice()
        {
            fixture = new FloorFixture(0);

            Assert.IsNull(fixture.Floor.Office);
            Assert.AreEqual(0, CountNamed(fixture.Root, "Office"));
        }

        [Test]
        public void TheOfficeHasABigArmchairBehindTheDeskAndAWayOutAroundIt()
        {
            fixture = new FloorFixture(1);
            OfficeAnchors office = fixture.Floor.Office;

            Transform chair = office.Armchair;
            Assert.AreEqual("Armchair", chair.name);
            foreach (string part in new[] { "SeatCushion", "Backrest", "HeadCushion", "Armrest", "ChairBase" })
            {
                Assert.IsNotNull(chair.Find(part), part);
            }
            Assert.Less(chair.position.x, office.Desk.Position.x, "the armchair is behind the owner's feet, away from the door");
            Assert.AreEqual(office.Desk.Position.z, chair.position.z, 1e-4f);
            Transform seat = chair.Find("SeatCushion");
            Assert.AreEqual(0.44f, seat.position.y + seat.lossyScale.y * 0.5f, 0.02f, "the seat top is at hip height of a seated robot");

            Vector3[] path = WalkGrid.Build(fixture.Floor).FindPath(office.Desk.Position, office.Entrance.Position, null);
            Assert.Less(Vector3.Distance(office.Entrance.Position, path[path.Length - 1]), 0.15f, "the way out reaches the entrance");
            Clearance.AssertWalkIsClear(path, Clearance.StandingObjects(fixture.Floor.Container.transform), new Vector3[0], "the way out");
        }

        [Test]
        public void TheSecretaryStartsFarAwayAtTheEastEndOfTheOfficeAisle()
        {
            fixture = new FloorFixture(2);
            OfficeAnchors office = fixture.Floor.Office;
            Vector3 start = office.SecretaryStart.Position;

            Assert.Greater(start.x - office.Doorway.x, 20f, "far from the office door");
            Assert.Greater(start.x, fixture.Root.position.x + FloorMetrics.BeltLength, "past the end of the belts");
            Assert.Less(start.x, fixture.Root.position.x + FloorMetrics.RoadX - 2f, "short of the road");
            Assert.AreEqual(office.Doorway.z, start.z, 1e-4f, "on the office aisle");
            Assert.IsTrue(fixture.Floor.Bounds.Contains(start + Vector3.up * 0.5f), "inside the hall");
            Assert.AreEqual(-90f, office.SecretaryStart.YawDegrees, 1e-4f, "facing the office");
        }

        [Test]
        public void TheKickSpotIsOnTheAisleOutsideTheOffice()
        {
            fixture = new FloorFixture(2);
            OfficeAnchors office = fixture.Floor.Office;
            Vector3 spot = office.KickSpot.Position;

            Assert.AreEqual(2f, spot.x - office.Doorway.x, 1e-4f, "outside the booth, in front of its door");
            Assert.Less(spot.x, fixture.Root.position.x + FloorMetrics.InGateX, "before the first lane's IN gate");
            Assert.AreEqual(office.Doorway.z, spot.z, 1e-4f, "on the aisle the workers face");
            Assert.AreEqual(90f, office.KickSpot.YawDegrees, 1e-4f, "facing away from the office");
        }

        [Test]
        public void TheOfficeIsTwiceAsBigAndHasASlidingDoorTowardTheLanes()
        {
            fixture = new FloorFixture(2);
            OfficeAnchors office = fixture.Floor.Office;
            Transform floor = office.Booth.Find("BoothFloor");

            Assert.AreEqual(2f * 2.4f * 2.0f, floor.localScale.x * floor.localScale.z, 0.05f, "twice the area of the old 2.4 m x 2.0 m booth");
            Assert.AreEqual(2, office.DoorLeaves.Length);
            foreach (Transform leaf in office.DoorLeaves)
            {
                Assert.AreEqual("OfficeDoorLeaf", leaf.name);
                Assert.AreSame(office.Booth, leaf.parent);
                Assert.AreEqual(office.Doorway.x, leaf.position.x, 0.1f, "closed in the east door gap");
                Assert.Less(Mathf.Abs(leaf.position.z - office.Doorway.z), 0.7f);
            }
            Assert.AreEqual(1.4f, office.DoorOpenOffsets[0].z - office.DoorOpenOffsets[1].z, 1e-4f, "the leaves slide apart by the door width");
            Assert.AreEqual(fixture.Root.position.z + FloorMetrics.AisleZ(0, AisleSide.North), office.Doorway.z, 1e-4f, "the door opens onto the first lane's north aisle");
            Assert.IsTrue(fixture.Floor.Bounds.Contains(office.Booth.position + new Vector3(-1.7f, 0.5f, 0f)), "the office fits inside the hall");

            Vector3[] toTheLane = WalkGrid.Build(fixture.Floor).FindPath(office.Entrance.Position, fixture.Floor.Lanes[0].InGate.Stand.Position, null);
            float length = 0f;
            for (int index = 1; index < toTheLane.Length; index++)
            {
                length += Vector3.Distance(toTheLane[index - 1], toTheLane[index]);
            }
            Assert.Less(length, 6f, "the way from the office to the first lane is short, not round the back of the office");
        }

        [Test]
        public void SignsNameTheGatesTheDoorAndTheOffice()
        {
            fixture = new FloorFixture(1);

            foreach (string text in new[] { "G1", "G2", "IN", "OUT", "OFFICE", "$" })
            {
                Assert.IsNotNull(FindText(fixture.Root, text), text);
            }
        }

        [Test]
        public void LaneLabelShowsTheSessionLabel()
        {
            fixture = new FloorFixture(1);

            Assert.AreEqual("Lane 1", fixture.Floor.Lanes[0].LabelText.text);
        }

        [Test]
        public void LongLaneLabelIsTrimmedToTwentyFourCharactersWithAnEllipsis()
        {
            var holder = new GameObject("LongLabelRoot");
            var lanes = new List<LaneSpec> { new LaneSpec("s1", new string('x', 40)) };
            FloorLayoutResult floor = FloorBuilder.Build(new FloorLayout(lanes, FloorTheme.Light), holder.transform);
            try
            {
                string shown = floor.Lanes[0].LabelText.text;

                Assert.AreEqual(24, shown.Length);
                Assert.IsTrue(shown.EndsWith("..."));
            }
            finally
            {
                floor.Dispose();
                UnityEngine.Object.DestroyImmediate(holder);
            }
        }

        [Test]
        public void FloorBoundsCoverEverySlotAndTheRoad()
        {
            fixture = new FloorFixture(3, FloorTheme.Light, new Vector3(4f, 0f, -2f));

            foreach (LaneAnchors lane in fixture.Floor.Lanes)
            {
                foreach (Vector3 slot in lane.SlotPositions)
                {
                    Assert.IsTrue(fixture.Floor.Bounds.Contains(slot), slot.ToString());
                }
                Assert.IsTrue(fixture.Floor.Bounds.Contains(lane.Car.Parked.Position));
            }
        }

        [Test]
        public void TheCarIsAwayAndComesFromTheSouthRoadEndAndLeavesBeforeTheNorthWall()
        {
            fixture = new FloorFixture(3, FloorTheme.Light, new Vector3(4f, 0f, -2f));
            Bounds hall = fixture.Floor.Bounds;

            foreach (LaneAnchors lane in fixture.Floor.Lanes)
            {
                Assert.IsFalse(lane.Car.Car.gameObject.activeSelf, "no car waits on the road");
                Assert.Less(lane.Car.Arrive.Position.z, hall.min.z, "it comes from beyond the floor");
                Assert.Less(lane.Car.Depart.Position.z, hall.max.z - 1.3f, "it is gone before its nose reaches the north wall");
                Assert.AreEqual(lane.Car.Parked.Position.x, lane.Car.Arrive.Position.x, 1e-4f);
                Assert.AreEqual(lane.Car.Parked.Position.x, lane.Car.Depart.Position.x, 1e-4f);
            }
        }

        [Test]
        public void TheHallIsEightMetresHigh()
        {
            fixture = new FloorFixture(2);

            Assert.AreEqual(8f, fixture.Floor.Bounds.size.y, 1e-4f);
        }

        [Test]
        public void WorkBoundsCoverEverySlotAndAisleRouteOfTheWorkArea()
        {
            fixture = new FloorFixture(3, FloorTheme.Light, new Vector3(4f, 0f, -2f));

            for (int laneIndex = 0; laneIndex < fixture.Floor.Lanes.Count; laneIndex++)
            {
                foreach (Vector3 slot in fixture.Floor.Lanes[laneIndex].SlotPositions)
                {
                    Assert.IsTrue(fixture.Floor.WorkBounds.Contains(slot), slot.ToString());
                }
                foreach (AisleSide side in new[] { AisleSide.North, AisleSide.South })
                {
                    foreach (Vector3 point in fixture.Floor.GetAisleRoute(laneIndex, 0, FloorMetrics.SlotCount - 1, side))
                    {
                        Assert.IsTrue(fixture.Floor.WorkBounds.Contains(new Vector3(point.x, 0.5f, point.z)), point.ToString());
                    }
                }
            }
        }

        [Test]
        public void WorkBoundsLeaveOutTheRoadTheCarsAndTheWalls()
        {
            fixture = new FloorFixture(3, FloorTheme.Light, new Vector3(4f, 0f, -2f));

            foreach (LaneAnchors lane in fixture.Floor.Lanes)
            {
                Assert.IsFalse(fixture.Floor.WorkBounds.Contains(lane.Car.Parked.Position), "the parked car is on the road");
            }
            Assert.Less(fixture.Floor.WorkBounds.max.x, 4f + FloorMetrics.RoadX, "ends before the middle of the road");
            Assert.Less(fixture.Floor.WorkBounds.size.y, fixture.Floor.Bounds.size.y, "no walls");
        }

        [Test]
        public void WorkBoundsAreInsideTheFloorBounds()
        {
            fixture = new FloorFixture(2, FloorTheme.Light, new Vector3(10f, 0f, 5f));

            Assert.IsTrue(fixture.Floor.Bounds.Contains(fixture.Floor.WorkBounds.min));
            Assert.IsTrue(fixture.Floor.Bounds.Contains(fixture.Floor.WorkBounds.max));
        }

        [Test]
        public void TheDarkThemeUsesAMidGreyConcreteAndSlateWalls()
        {
            fixture = new FloorFixture(1, FloorTheme.Dark);

            Color concrete = BaseColorOf("ConcreteFloor");
            Color wall = BaseColorOf("NorthWall");

            Assert.AreEqual(0.55f, concrete.r, 1e-3f);
            Assert.AreEqual(0.30f, wall.r, 1e-3f);
        }

        [Test]
        public void SwitchingToTheLightThemeBrightensTheConcreteAndTheWalls()
        {
            fixture = new FloorFixture(1, FloorTheme.Dark);
            float darkConcrete = BaseColorOf("ConcreteFloor").grayscale;
            float darkWall = BaseColorOf("NorthWall").grayscale;

            fixture.Floor.ApplyTheme(FloorTheme.Light);

            Assert.Greater(BaseColorOf("ConcreteFloor").grayscale, darkConcrete);
            Assert.Greater(BaseColorOf("NorthWall").grayscale, darkWall);
        }

        Color BaseColorOf(string objectName)
        {
            Transform part = fixture.RootObject.GetComponentsInChildren<Transform>(true).First(item => item.name == objectName);
            return part.GetComponent<Renderer>().sharedMaterial.GetColor("_BaseColor");
        }

        static Renderer SignPartOf(LaneAnchors lane, string partName)
        {
            return lane.Root.Find("LaneSign").Find(partName).GetComponent<Renderer>();
        }

        static Color SignBoardColorOf(LaneAnchors lane)
        {
            return SignPartOf(lane, "SignBoard").sharedMaterial.GetColor("_BaseColor");
        }

        static void AssertColour(Color expected, Color actual, string message)
        {
            Assert.AreEqual(expected.r, actual.r, 1e-3f, message + " red");
            Assert.AreEqual(expected.g, actual.g, 1e-3f, message + " green");
            Assert.AreEqual(expected.b, actual.b, 1e-3f, message + " blue");
        }

        static readonly Color Red = FloorMaterials.Rgb(0xc62828);

        [Test]
        public void AFreshFloorsLaneSignsAreGreenAndNotBusy()
        {
            fixture = new FloorFixture(2);

            foreach (LaneAnchors lane in fixture.Floor.Lanes)
            {
                Assert.IsFalse(lane.Busy, "lane " + lane.Index);
                AssertColour(LaneAnchors.FreeSignColor, SignBoardColorOf(lane), "lane " + lane.Index + " sign");
            }
        }

        [Test]
        public void ABusyLaneSignTurnsRedAndTurnsGreenAgainWhenFree()
        {
            fixture = new FloorFixture(1);
            LaneAnchors lane = fixture.Floor.Lanes[0];

            lane.SetBusy(true);
            Assert.IsTrue(lane.Busy);
            AssertColour(Red, SignBoardColorOf(lane), "busy sign");

            lane.SetBusy(false);
            Assert.IsFalse(lane.Busy);
            AssertColour(LaneAnchors.FreeSignColor, SignBoardColorOf(lane), "free sign");
        }

        [Test]
        public void LaneSignsAreColouredIndependently()
        {
            fixture = new FloorFixture(2);

            fixture.Floor.Lanes[1].SetBusy(true);

            AssertColour(LaneAnchors.FreeSignColor, SignBoardColorOf(fixture.Floor.Lanes[0]), "lane 0 sign");
            AssertColour(Red, SignBoardColorOf(fixture.Floor.Lanes[1]), "lane 1 sign");
            Assert.IsFalse(fixture.Floor.Lanes[0].Busy);
            Assert.IsTrue(fixture.Floor.Lanes[1].Busy);
        }

        [Test]
        public void TheSignLabelStaysWhiteAndThePostsStayDarkMetalWhenBusy()
        {
            fixture = new FloorFixture(1);
            LaneAnchors lane = fixture.Floor.Lanes[0];
            Color postBefore = SignPartOf(lane, "SignPost").sharedMaterial.GetColor("_BaseColor");

            lane.SetBusy(true);

            AssertColour(Color.white, lane.LabelText.color, "label");
            AssertColour(FloorMaterials.Rgb(0x2b3138), SignPartOf(lane, "SignPost").sharedMaterial.GetColor("_BaseColor"), "post");
            AssertColour(postBefore, SignPartOf(lane, "SignPost").sharedMaterial.GetColor("_BaseColor"), "post unchanged");
        }

        [Test]
        public void ApplyThemeChangesTheFloorTheme()
        {
            fixture = new FloorFixture(1);

            fixture.Floor.ApplyTheme(FloorTheme.Dark);

            Assert.AreEqual(FloorTheme.Dark, fixture.Floor.Theme);
        }

        [Test]
        public void DisposeDestroysEverythingTheBuilderCreated()
        {
            fixture = new FloorFixture(1);
            GameObject container = fixture.Floor.Container;
            Assert.IsNotNull(container);

            fixture.Floor.Dispose();

            Assert.IsTrue(container == null, "the floor container is destroyed");
            Assert.AreEqual(0, fixture.Root.childCount);
        }

        [Test]
        public void BuildRejectsAMissingLayoutOrRoot()
        {
            var holder = new GameObject("NullArgRoot");
            try
            {
                Assert.Throws<ArgumentNullException>(() => FloorBuilder.Build(null, holder.transform));
                Assert.Throws<ArgumentNullException>(() => FloorBuilder.Build(new FloorLayout(new List<LaneSpec>(), FloorTheme.Light), null));
            }
            finally
            {
                UnityEngine.Object.DestroyImmediate(holder);
            }
        }

        [Test]
        public void RoutesRejectALaneThatDoesNotExist()
        {
            fixture = new FloorFixture(1);

            Assert.Throws<ArgumentOutOfRangeException>(() => fixture.Floor.GetAisleRoute(1, 0, 1, AisleSide.North));
            Assert.Throws<ArgumentOutOfRangeException>(() => fixture.Floor.GetCrossingRoute(-1, 0, AisleSide.North, 1, AisleSide.South));
            Assert.Throws<ArgumentOutOfRangeException>(() => fixture.Floor.GetCrossingPoints(2, BeltEnd.Start));
        }

        [Test]
        public void RoutesAreReturnedInWorldSpace()
        {
            fixture = new FloorFixture(1, FloorTheme.Light, new Vector3(20f, 0f, 7f));

            Vector3[] route = fixture.Floor.GetAisleRoute(0, 0, 2, AisleSide.North);
            Vector3[] points = fixture.Floor.GetCrossingPoints(0, BeltEnd.End);

            Assert.AreEqual(20f + FloorMetrics.SlotX(0), route[0].x, 1e-4f);
            Assert.AreEqual(7f + FloorMetrics.AisleZ(0, AisleSide.North), route[0].z, 1e-4f);
            Assert.AreEqual(20f + FloorMetrics.CrossingX(BeltEnd.End), points[0].x, 1e-4f);
            Assert.AreEqual(7f + FloorMetrics.AisleZ(0, AisleSide.South), points[0].z, 1e-4f);
        }
    }
}
