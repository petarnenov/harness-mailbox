using System;
using System.Collections;
using System.Collections.Generic;
using System.Reflection;
using Factory.Choreography;
using Factory.Core;
using Factory.Data;
using NUnit.Framework;
using UnityEngine;
using UnityEngine.Rendering;
using UnityEngine.TestTools;

namespace Factory.Tests.Choreography
{
    /// <summary>Begin, the host bridge events and every branch of the fetch hand-over of the director.</summary>
    public sealed class DirectorFetchTests
    {
        GameObject rootObject;
        GameObject cameraObject;
        GameObject bridgeObject;
        FactoryDirector director;
        FactoryBridge bridge;
        List<IEnumerator> routines;
        List<string> requestedUrls;
        HashSet<FactoryBridge> knownBridges;
        AmbientMode ambientMode;
        Color ambientLight;

        [SetUp]
        public void CreateDirector()
        {
            ambientMode = RenderSettings.ambientMode;
            ambientLight = RenderSettings.ambientLight;
            knownBridges = new HashSet<FactoryBridge>();
            foreach (FactoryBridge existing in UnityEngine.Object.FindObjectsByType<FactoryBridge>(FindObjectsSortMode.None))
            {
                knownBridges.Add(existing);
            }
            routines = new List<IEnumerator>();
            requestedUrls = new List<string>();
            rootObject = new GameObject(FactoryDirector.RootName);
            director = rootObject.AddComponent<FactoryDirector>();
            director.RoutineRunner = routines.Add;
            bridgeObject = new GameObject("TestFactoryBridge");
            bridge = bridgeObject.AddComponent<FactoryBridge>();
            cameraObject = new GameObject(CameraRig.ObjectName);
            cameraObject.AddComponent<Camera>();
        }

        [TearDown]
        public void DestroyDirector()
        {
            DirectorHarness.Invoke(director, "DisposeScene");
            UnityEngine.Object.DestroyImmediate(cameraObject);
            UnityEngine.Object.DestroyImmediate(bridgeObject);
            UnityEngine.Object.DestroyImmediate(rootObject);
            foreach (FactoryBridge stray in UnityEngine.Object.FindObjectsByType<FactoryBridge>(FindObjectsSortMode.None))
            {
                if (!knownBridges.Contains(stray))
                {
                    UnityEngine.Object.DestroyImmediate(stray.gameObject);
                }
            }
            RenderSettings.ambientMode = ambientMode;
            RenderSettings.ambientLight = ambientLight;
        }

        FactoryApiClient ClientReturning(string body)
        {
            FactoryTransport transport = (url, timeout, done) => Reply(url, true, 200, body, done);
            return new FactoryApiClient("http://dash:9", transport);
        }

        IEnumerator Reply(string url, bool ok, long status, string body, Action<FactoryTransportResponse> done, string detail = "scripted")
        {
            requestedUrls.Add(url);
            yield return null;
            done(new FactoryTransportResponse(ok, status, body, detail));
        }

        static void Drain(IEnumerator routine)
        {
            while (routine.MoveNext())
            {
                if (routine.Current is IEnumerator inner)
                {
                    Drain(inner);
                }
            }
        }

        void RunPendingFetches()
        {
            while (routines.Count > 0)
            {
                IEnumerator next = routines[0];
                routines.RemoveAt(0);
                Drain(next);
            }
        }

        static FactoryFetchResult Good()
        {
            return FactoryApiClient.Interpret(true, 200, TestData.SamplePayload());
        }

        static FactoryFetchResult Failed(string key)
        {
            return new FactoryFetchResult(null, key);
        }

        // ---- Begin ----

        [Test]
        public void BeginShownStartsOneFetchWithTheFirstTicket()
        {
            director.Begin(bridge, ClientReturning(TestData.SamplePayload()), true);

            Assert.IsTrue(director.Shown);
            Assert.AreEqual(1, director.FetchTicket);
            Assert.AreEqual(1, routines.Count);
        }

        [Test]
        public void BeginHiddenFetchesNothingUntilTheViewIsShown()
        {
            director.Begin(bridge, ClientReturning(TestData.SamplePayload()), false);

            Assert.IsFalse(director.Shown);
            Assert.AreEqual(0, director.FetchTicket);
            Assert.AreEqual(0, routines.Count);
        }

        [Test]
        public void BeginHiddenButTheHostAlreadyShownTheViewStartsShown()
        {
            bridge.SetShown("1");

            director.Begin(bridge, ClientReturning(TestData.SamplePayload()), false);

            Assert.IsTrue(director.Shown);
            Assert.AreEqual(1, routines.Count);
        }

        [Test]
        public void BeginHiddenStopsTheCameraAndTheTooltip()
        {
            director.Begin(bridge, ClientReturning(TestData.SamplePayload()), false);

            Assert.IsFalse(cameraObject.GetComponent<Camera>().enabled);
            Assert.IsFalse(rootObject.GetComponent<HoverTooltip>().Active);
        }

        [Test]
        public void BeginShownStartsTheCameraAndTheTooltipAndAddsTheRigOnce()
        {
            director.Begin(bridge, ClientReturning(TestData.SamplePayload()), true);

            Assert.IsTrue(cameraObject.GetComponent<Camera>().enabled);
            Assert.IsNotNull(cameraObject.GetComponent<CameraRig>());
            Assert.IsTrue(rootObject.GetComponent<HoverTooltip>().Active);
        }

        [Test]
        public void BeginKeepsACameraRigThatIsAlreadyThere()
        {
            var existing = cameraObject.AddComponent<CameraRig>();

            director.Begin(bridge, ClientReturning(TestData.SamplePayload()), true);

            CollectionAssert.AreEqual(new[] { existing }, cameraObject.GetComponents<CameraRig>());
        }

        [Test]
        public void BeginWithoutACameraWarnsAndStillWorks()
        {
            UnityEngine.Object.DestroyImmediate(cameraObject.GetComponent<Camera>());
            LogAssert.Expect(LogType.Warning, "FactoryDirector: no camera found; the floor will not be framed.");

            director.Begin(bridge, ClientReturning(TestData.SamplePayload()), true);
            RunPendingFetches();

            Assert.IsNull(rootObject.GetComponent<HoverTooltip>());
            Assert.IsNotNull(director.Scene);
        }

        [Test]
        public void ASceneBuiltWithACameraFramesIt()
        {
            director.Begin(bridge, ClientReturning(TestData.SamplePayload()), true);

            RunPendingFetches();

            Assert.AreNotEqual(Vector3.zero, cameraObject.transform.position, "the rig has framed the floor");
        }

        [Test]
        public void TheCameraFramesTheWorkAreaAndNotTheWholeHall()
        {
            director.Begin(bridge, ClientReturning(TestData.SamplePayload()), true);
            RunPendingFetches();
            Bounds work = director.Scene.Floor.WorkBounds;
            Bounds hall = director.Scene.Floor.Bounds;
            Vector3 position = cameraObject.transform.position;

            float towardWork = Vector3.Dot((new Vector3(work.center.x, 0f, work.center.z) - position).normalized, cameraObject.transform.forward);
            float towardHall = Vector3.Dot((new Vector3(hall.center.x, 0f, hall.center.z) - position).normalized, cameraObject.transform.forward);

            Assert.Greater(towardWork, 0.99999f);
            Assert.Less(towardHall, towardWork);
        }

        [Test]
        public void TheCameraClearsToTheThemeColourWhenTheSceneIsBuiltAndWhenTheThemeChanges()
        {
            bridge.SetTheme("dark");
            director.Begin(bridge, ClientReturning(TestData.SamplePayload()), true);
            RunPendingFetches();
            Camera camera = cameraObject.GetComponent<Camera>();
            Assert.AreEqual(CameraClearFlags.SolidColor, camera.clearFlags);
            Color dark = camera.backgroundColor;

            bridge.SetTheme("light");

            Assert.Greater(camera.backgroundColor.grayscale, dark.grayscale);
        }

        [Test]
        public void TheHostSpeedStartsAtHalfTime()
        {
            Assert.AreEqual(0.5f, bridge.Speed);
        }

        // ---- OnFetched ----

        [Test]
        public void AFetchRoutineLoadsTheUrlOfTheBridgeModeAndAdoptsTheAnswer()
        {
            bridge.SetMode("demo");
            director.Begin(bridge, ClientReturning(TestData.SamplePayload()), true);

            RunPendingFetches();

            CollectionAssert.AreEqual(new[] { "http://dash:9/api/factory?mode=demo" }, requestedUrls);
            Assert.IsNotNull(director.Scene);
            Assert.IsNotNull(director.FullPlan);
            Assert.AreEqual(3, director.FullPlan.Boxes.Count);
        }

        [Test]
        public void AStaleTicketIsDropped()
        {
            director.Begin(bridge, ClientReturning(TestData.SamplePayload()), true);
            bridge.Refresh(string.Empty);
            Assert.AreEqual(2, director.FetchTicket);

            director.OnFetched(1, Good());

            Assert.IsNull(director.Scene);
            Assert.IsNull(director.FullPlan);
        }

        [Test]
        public void TheCurrentTicketIsAdopted()
        {
            director.Begin(bridge, ClientReturning(TestData.SamplePayload()), true);

            director.OnFetched(director.FetchTicket, Good());

            Assert.IsNotNull(director.Scene);
            Assert.IsNotNull(director.FullPlan);
            Assert.AreEqual(6, director.Playback.PlayedIds.Count, "the first load counts every event as played");
        }

        [Test]
        public void AnAnswerThatArrivesWhileHiddenIsNotAdoptedAndIsFetchedAgainWhenShown()
        {
            director.Begin(bridge, ClientReturning(TestData.SamplePayload()), true);
            RunPendingFetches();
            bridge.Refresh(string.Empty);
            int ticket = director.FetchTicket;
            bridge.SetShown("0");
            object sceneBefore = director.Scene;
            FactoryPlan planBefore = director.FullPlan;

            director.OnFetched(ticket, Good());
            Assert.AreSame(sceneBefore, director.Scene);
            Assert.AreSame(planBefore, director.FullPlan, "a hidden view does not adopt");
            routines.Clear();
            bridge.SetShown("1");

            Assert.AreEqual(1, routines.Count, "the missed refresh is fetched when the view shows again");
            Assert.AreEqual(ticket + 1, director.FetchTicket);
        }

        [Test]
        public void AShownViewThatHasASceneAndMissedNothingDoesNotFetchAgain()
        {
            director.Begin(bridge, ClientReturning(TestData.SamplePayload()), true);
            RunPendingFetches();
            bridge.SetShown("0");

            bridge.SetShown("1");

            Assert.AreEqual(0, routines.Count);
        }

        [Test]
        public void ARefreshRequestedWhileHiddenIsRememberedAndFetchedOnShow()
        {
            director.Begin(bridge, ClientReturning(TestData.SamplePayload()), true);
            RunPendingFetches();
            bridge.SetShown("0");

            bridge.Refresh(string.Empty);
            Assert.AreEqual(0, routines.Count, "nothing is fetched while hidden");
            bridge.SetShown("1");

            Assert.AreEqual(1, routines.Count);
        }

        [Test]
        public void AShownViewWithoutASceneFetchesAtOnce()
        {
            director.Begin(bridge, ClientReturning(TestData.SamplePayload()), false);

            bridge.SetShown("1");

            Assert.AreEqual(1, routines.Count);
            Assert.AreEqual(1, director.FetchTicket);
        }

        [Test]
        public void AFailedAnswerKeepsTheCurrentSceneAndPlan()
        {
            director.Begin(bridge, ClientReturning(TestData.SamplePayload()), true);
            RunPendingFetches();
            object scene = director.Scene;
            FactoryPlan plan = director.FullPlan;
            bridge.Refresh(string.Empty);

            director.OnFetched(director.FetchTicket, Failed(FactoryStatusKeys.Unavailable));

            Assert.AreSame(scene, director.Scene);
            Assert.AreSame(plan, director.FullPlan);
        }

        [Test]
        public void AFailedFirstAnswerLeavesAnEmptyFloor()
        {
            director.Begin(bridge, ClientReturning(TestData.SamplePayload()), true);

            director.OnFetched(director.FetchTicket, Failed(FactoryStatusKeys.Invalid));

            Assert.IsNull(director.Scene);
            Assert.IsNull(director.FullPlan);
        }

        [Test]
        public void ARoutineWithoutAnyAnswerIsHandledAsUnavailable()
        {
            director.Begin(bridge, ClientReturning(TestData.SamplePayload()), true);

            Assert.DoesNotThrow(() => director.OnFetched(director.FetchTicket, null));

            Assert.IsNull(director.Scene);
        }

        [Test]
        public void AFailedTransportLeavesNoSceneAndItsRawDetailOnlyInTheLog()
        {
            const string RawDetail = "Cannot connect to destination host";
            FactoryTransport broken = (url, timeout, done) => Reply(url, false, 0, null, done, RawDetail);
            director.Begin(bridge, new FactoryApiClient("http://dash:9", broken), true);
            LogAssert.Expect(LogType.Warning, new System.Text.RegularExpressions.Regex("Factory fetch failed.*" + RawDetail));

            RunPendingFetches();

            Assert.IsNull(director.Scene);
            string report = FactoryBridge.ReportJson(FactoryStatusKeys.Unavailable, new List<FactoryTaskRef>());
            StringAssert.DoesNotContain(RawDetail, report);
        }

        [Test]
        public void ARefetchOfTheSameDataKeepsTheSceneButANewEventIsQueued()
        {
            director.Begin(bridge, ClientReturning(TestData.SamplePayload()), true);
            RunPendingFetches();
            object scene = director.Scene;

            director.OnFetched(director.FetchTicket, Good());
            Assert.AreSame(scene, director.Scene);

            string moved = TestData.EventJson("e7", "t1", "move", "review");
            string payload = TestData.PayloadJson(TestData.ValidLanes, TestData.ValidBoxes, TestData.ValidEvents + "," + moved);
            director.OnFetched(director.FetchTicket, FactoryApiClient.Interpret(true, 200, payload));

            Assert.IsTrue(director.Scene.Player.Busy, "the new event is played");
        }

        // ---- bridge events ----

        [Test]
        public void AModeChangeFetchesTheNewModeWithANewTicket()
        {
            director.Begin(bridge, ClientReturning(TestData.SamplePayload()), true);
            RunPendingFetches();
            requestedUrls.Clear();

            bridge.SetMode("demo");
            RunPendingFetches();

            Assert.AreEqual(2, director.FetchTicket);
            CollectionAssert.AreEqual(new[] { "http://dash:9/api/factory?mode=demo" }, requestedUrls);
        }

        [Test]
        public void ARefreshRequestFetchesAgain()
        {
            director.Begin(bridge, ClientReturning(TestData.SamplePayload()), true);
            RunPendingFetches();

            bridge.Refresh(string.Empty);

            Assert.AreEqual(1, routines.Count);
            Assert.AreEqual(2, director.FetchTicket);
        }

        [Test]
        public void AThemeChangeRecolorsTheSceneWithoutRebuildingIt()
        {
            director.Begin(bridge, ClientReturning(TestData.SamplePayload()), true);
            RunPendingFetches();
            object scene = director.Scene;

            bridge.SetTheme("dark");

            Assert.AreSame(scene, director.Scene);
            Assert.AreEqual(Factory.Floor.FloorTheme.Dark, director.Scene.Floor.Theme);
        }

        [Test]
        public void ATickWithoutASceneDoesNothing()
        {
            director.Begin(bridge, ClientReturning(TestData.SamplePayload()), false);

            Assert.DoesNotThrow(() => director.Tick(1f));
        }

        [Test]
        public void TheSceneAdvancesOnlyWhilePlayingAtTheBridgeSpeed()
        {
            director.Begin(bridge, ClientReturning(TestData.SamplePayload()), true);
            RunPendingFetches();
            string moved = TestData.EventJson("e7", "t1", "move", "review");
            string payload = TestData.PayloadJson(TestData.ValidLanes, TestData.ValidBoxes, TestData.ValidEvents + "," + moved);
            director.OnFetched(director.FetchTicket, FactoryApiClient.Interpret(true, 200, payload));
            bridge.Pause("1");

            director.Tick(StepTiming.StepLength * 4f);
            Assert.AreEqual(6, director.Scene.Player.FinishedCount, "a paused clock freezes the step");
            bridge.Pause("0");
            bridge.SetSpeed("4");
            director.Tick(StepTiming.StepLength);

            Assert.AreEqual(7, director.Scene.Player.FinishedCount);
            Assert.IsTrue(director.Playback.IsPlayed("e7"));
        }

        [Test]
        public void AHiddenViewDoesNotAdvanceTheScene()
        {
            director.Begin(bridge, ClientReturning(TestData.SamplePayload()), true);
            RunPendingFetches();
            string moved = TestData.EventJson("e7", "t1", "move", "review");
            string payload = TestData.PayloadJson(TestData.ValidLanes, TestData.ValidBoxes, TestData.ValidEvents + "," + moved);
            director.OnFetched(director.FetchTicket, FactoryApiClient.Interpret(true, 200, payload));
            bridge.SetShown("0");

            director.Tick(StepTiming.StepLength * 4f);

            Assert.AreEqual(6, director.Scene.Player.FinishedCount);
        }

        [Test]
        public void AReplayRequestFromTheHostRebuildsTheSceneForThatTask()
        {
            director.Begin(bridge, ClientReturning(TestData.SamplePayload()), true);
            RunPendingFetches();

            bridge.Replay("t2");

            Assert.IsTrue(director.Playback.Replaying);
            Assert.AreEqual(1, director.Scene.Floor.Lanes.Count);
        }

        [Test]
        public void AScopeChangeFromTheHostLimitsTheFloor()
        {
            director.Begin(bridge, ClientReturning(TestData.SamplePayload()), true);
            RunPendingFetches();

            bridge.SetScope(TestData.Q("{'limited':true,'taskIds':['t3'],'key':'only-t3'}"));

            Assert.AreEqual(1, director.Scene.Floor.Lanes.Count);
            Assert.AreEqual("s2", director.Scene.Floor.Lanes[0].Id);
        }

        [Test]
        public void AfterTheDirectorIsDestroyedBridgeEventsAreNotHandledAnymore()
        {
            director.Begin(bridge, ClientReturning(TestData.SamplePayload()), true);
            RunPendingFetches();
            Transform floor = director.Scene.Floor.Container.transform;

            DirectorHarness.Invoke(director, "OnDestroy");
            bridge.Refresh(string.Empty);
            bridge.SetMode("demo");

            Assert.AreEqual(0, routines.Count);
            Assert.IsNull(director.Scene);
            Assert.IsTrue(floor == null, "the scene is freed with the director");
        }

        [Test]
        public void DestroyBeforeBeginIsHarmless()
        {
            Assert.DoesNotThrow(() => DirectorHarness.Invoke(director, "OnDestroy"));
        }

        // ---- engine entry points ----

        [Test]
        public void StartUsesTheBridgeInTheSceneAndStartsShownInTheEditor()
        {
            DirectorHarness.Invoke(director, "Start");

            Assert.IsTrue(director.Shown, "the Editor has no host page to send SetShown");
            Assert.AreEqual(1, routines.Count);
        }

        [Test]
        public void StartCreatesTheBridgeWhenTheSceneHasNone()
        {
            UnityEngine.Object.DestroyImmediate(bridgeObject);
            DirectorHarness.Invoke(director, "Start");

            FactoryBridge created = UnityEngine.Object.FindAnyObjectByType<FactoryBridge>();
            Assert.IsNotNull(created);
            Assert.IsTrue(director.Shown);
        }

        [Test]
        public void UpdateTicksWithoutASceneWithoutThrowing()
        {
            director.Begin(bridge, ClientReturning(TestData.SamplePayload()), false);

            Assert.DoesNotThrow(() => DirectorHarness.Invoke(director, "Update"));
        }

        [Test]
        public void AttachAddsADirectorToTheFactoryRootOnlyOnce()
        {
            UnityEngine.Object.DestroyImmediate(director);
            MethodInfo attach = typeof(FactoryDirector).GetMethod("Attach", BindingFlags.Static | BindingFlags.NonPublic);

            attach.Invoke(null, null);
            attach.Invoke(null, null);

            GameObject attached = GameObject.Find(FactoryDirector.RootName);
            Assert.AreEqual(1, attached.GetComponents<FactoryDirector>().Length);
            director = rootObject.GetComponent<FactoryDirector>();
            if (director == null)
            {
                director = rootObject.AddComponent<FactoryDirector>();
            }
        }

        [Test]
        public void AttachWithoutAFactoryRootDoesNothing()
        {
            UnityEngine.Object.DestroyImmediate(rootObject);
            Assume.That(GameObject.Find(FactoryDirector.RootName) == null, "the open scene has its own factory root");
            MethodInfo attach = typeof(FactoryDirector).GetMethod("Attach", BindingFlags.Static | BindingFlags.NonPublic);

            Assert.DoesNotThrow(() => attach.Invoke(null, null));
            Assert.IsNull(GameObject.Find(FactoryDirector.RootName));
            rootObject = new GameObject(FactoryDirector.RootName);
            director = rootObject.AddComponent<FactoryDirector>();
        }
    }
}
