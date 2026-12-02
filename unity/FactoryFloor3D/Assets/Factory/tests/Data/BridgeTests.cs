using System.Collections.Generic;
using System.Text.RegularExpressions;
using Factory.Core;
using Factory.Data;
using NUnit.Framework;
using UnityEngine;
using UnityEngine.TestTools;

namespace Factory.Tests.Data
{
    public sealed class BridgeTests
    {
        GameObject holder;
        FactoryBridge bridge;

        [SetUp]
        public void CreateBridge()
        {
            holder = new GameObject("TestBridge");
            bridge = holder.AddComponent<FactoryBridge>();
        }

        [TearDown]
        public void DestroyBridge()
        {
            Object.DestroyImmediate(holder);
        }

        static void ExpectIgnoredWarning(string method)
        {
            LogAssert.Expect(LogType.Warning, new Regex("FactoryBridge\\." + method + " ignored an invalid argument"));
        }

        [Test]
        public void StartsLiveLightHiddenRunningAtHalfSpeedAndOpen()
        {
            Assert.AreEqual("live", bridge.Mode);
            Assert.AreEqual("light", bridge.Theme);
            Assert.IsFalse(bridge.Shown);
            Assert.IsFalse(bridge.Paused);
            Assert.AreEqual(0.5f, bridge.Speed);
            Assert.AreEqual(string.Empty, bridge.ReplayTaskId);
            Assert.AreSame(FactoryScope.Open, bridge.Scope);
        }

        [Test]
        public void SpeedDefaultsAndFallsBackTo0_5()
        {
            Assert.AreEqual(0.5f, bridge.Speed);

            bridge.SetSpeed("2");
            Assert.AreEqual(2f, bridge.Speed);

            bridge.SetSpeed("3");
            Assert.AreEqual(0.5f, bridge.Speed);

            bridge.SetSpeed("4");
            bridge.SetSpeed("not a number");
            Assert.AreEqual(0.5f, bridge.Speed);

            bridge.SetSpeed(null);
            Assert.AreEqual(0.5f, bridge.Speed);
        }

        [Test]
        public void SetSpeedRaisesTheEventWithTheResolvedSpeed()
        {
            var speeds = new List<float>();
            bridge.SpeedChanged += speeds.Add;

            bridge.SetSpeed("4");
            bridge.SetSpeed("9");

            Assert.AreEqual(new[] { 4f, 0.5f }, speeds.ToArray());
        }

        [TestCase("live")]
        [TestCase("demo")]
        public void SetModeAcceptsLiveAndDemo(string mode)
        {
            string raised = null;
            bridge.ModeChanged += value => raised = value;

            bridge.SetMode(mode);

            Assert.AreEqual(mode, bridge.Mode);
            Assert.AreEqual(mode, raised);
        }

        [Test]
        public void SetModeIgnoresAnythingElseWithAWarning()
        {
            bridge.SetMode("demo");
            bool raised = false;
            bridge.ModeChanged += value => raised = true;
            ExpectIgnoredWarning("SetMode");

            bridge.SetMode("<script>");

            Assert.AreEqual("demo", bridge.Mode);
            Assert.IsFalse(raised);
        }

        [Test]
        public void SetThemeAcceptsLightAndDarkOnly()
        {
            string raised = null;
            bridge.ThemeChanged += value => raised = value;

            bridge.SetTheme("dark");
            Assert.AreEqual("dark", bridge.Theme);
            Assert.AreEqual("dark", raised);

            ExpectIgnoredWarning("SetTheme");
            bridge.SetTheme("blue");
            Assert.AreEqual("dark", bridge.Theme);
        }

        [Test]
        public void SetShownAndPauseTakeOnlyZeroOrOne()
        {
            var shown = new List<bool>();
            var paused = new List<bool>();
            bridge.ShownChanged += shown.Add;
            bridge.PauseChanged += paused.Add;

            bridge.SetShown("1");
            bridge.Pause("1");
            bridge.SetShown("0");
            bridge.Pause("0");

            Assert.AreEqual(new[] { true, false }, shown.ToArray());
            Assert.AreEqual(new[] { true, false }, paused.ToArray());
        }

        [Test]
        public void SetShownAndPauseIgnoreOtherTextWithAWarning()
        {
            bridge.SetShown("1");
            ExpectIgnoredWarning("SetShown");
            ExpectIgnoredWarning("Pause");

            bridge.SetShown("true");
            bridge.Pause("yes");

            Assert.IsTrue(bridge.Shown);
            Assert.IsFalse(bridge.Paused);
        }

        [Test]
        public void RefreshRaisesTheEventWhateverTheArgument()
        {
            int count = 0;
            bridge.RefreshRequested += () => count++;

            bridge.Refresh(null);
            bridge.Refresh("x");

            Assert.AreEqual(2, count);
        }

        [Test]
        public void ReplayRemembersTheTaskAndAnEmptyIdReturnsToTheCurrentState()
        {
            var requested = new List<string>();
            bridge.ReplayRequested += requested.Add;

            bridge.Replay("t1");
            Assert.AreEqual("t1", bridge.ReplayTaskId);
            bridge.Replay(null);

            Assert.AreEqual(string.Empty, bridge.ReplayTaskId);
            Assert.AreEqual(new[] { "t1", string.Empty }, requested.ToArray());
        }

        [Test]
        public void SetScopeStoresAValidScopeAndIgnoresAMalformedOne()
        {
            FactoryScope raised = null;
            bridge.ScopeChanged += scope => raised = scope;

            bridge.SetScope(TestData.Q("{'limited':true,'taskIds':['t1'],'key':'k'}"));
            Assert.IsTrue(bridge.Scope.Limited);
            Assert.AreSame(raised, bridge.Scope);

            ExpectIgnoredWarning("SetScope");
            bridge.SetScope("not json");
            Assert.AreEqual("k", bridge.Scope.Key);
        }

        [Test]
        public void SetSoundTakesOnlyZeroOrOne()
        {
            var raised = new List<bool>();
            bridge.SoundChanged += raised.Add;
            Assert.IsFalse(bridge.SoundOn, "sound starts off");

            bridge.SetSound("1");
            Assert.IsTrue(bridge.SoundOn);
            ExpectIgnoredWarning("SetSound");
            bridge.SetSound("on");
            bridge.SetSound("0");

            Assert.IsFalse(bridge.SoundOn);
            Assert.AreEqual(new[] { true, false }, raised.ToArray());
        }

        [Test]
        public void TheButtonsRaiseTheirRequestWhateverTheArgument()
        {
            int secretary = 0;
            int kick = 0;
            bridge.SecretaryRequested += () => secretary++;
            bridge.KickRequested += () => kick++;

            bridge.CallSecretary(string.Empty);
            bridge.CallSecretary(null);
            bridge.KickWorker("x");

            Assert.AreEqual(2, secretary);
            Assert.AreEqual(1, kick);
        }

        [TestCase("1", true, true)]
        [TestCase("0", false, true)]
        [TestCase("2", false, false)]
        [TestCase("", false, false)]
        [TestCase(null, false, false)]
        public void TryParseFlagAcceptsOnlyZeroAndOne(string flag, bool expectedValue, bool expectedOk)
        {
            bool ok = FactoryBridge.TryParseFlag(flag, out bool value);

            Assert.AreEqual(expectedOk, ok);
            Assert.AreEqual(expectedValue, value);
        }

        [Test]
        public void ReportJsonListsTheStatusKeyAndEscapedTasks()
        {
            var tasks = new[] { new FactoryTaskRef("t1", "Fix \"quote\""), new FactoryTaskRef("t2", "Plain") };

            string json = FactoryBridge.ReportJson(FactoryStatusKeys.Ok, tasks);

            Assert.AreEqual("{\"status\":\"factory.ok\",\"tasks\":[{\"task_id\":\"t1\",\"title\":\"Fix \\\"quote\\\"\"},{\"task_id\":\"t2\",\"title\":\"Plain\"}]}", json);
            Assert.IsTrue(MiniJson.TryParse(json, out object _), "the report is valid JSON");
        }

        [Test]
        public void ReportJsonWithoutTasksHasAnEmptyList()
        {
            Assert.AreEqual("{\"status\":\"factory.unavailable\",\"tasks\":[]}", FactoryBridge.ReportJson(FactoryStatusKeys.Unavailable, null));
        }

        [Test]
        public void ReportOutsideAWebPlayerIsANoOp()
        {
            Assert.DoesNotThrow(() => bridge.Report(FactoryStatusKeys.Ok, new List<FactoryTaskRef>()));
        }
    }
}
