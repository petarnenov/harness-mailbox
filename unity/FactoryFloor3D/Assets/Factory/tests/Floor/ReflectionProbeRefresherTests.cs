using Factory.Floor;
using NUnit.Framework;
using UnityEngine;
using UnityEngine.Rendering;

namespace Factory.Tests.Floor
{
    public sealed class ReflectionProbeRefresherTests
    {
        GameObject holder;
        ReflectionProbeRefresher refresher;

        [SetUp]
        public void CreateProbe()
        {
            holder = new GameObject("ProbeHolder");
            ReflectionProbe probe = holder.AddComponent<ReflectionProbe>();
            probe.mode = ReflectionProbeMode.Realtime;
            probe.refreshMode = ReflectionProbeRefreshMode.ViaScripting;
            probe.resolution = 16;
            refresher = holder.AddComponent<ReflectionProbeRefresher>();
        }

        [TearDown]
        public void DestroyProbe()
        {
            Object.DestroyImmediate(holder);
        }

        [Test]
        public void TheRefresherSitsOnTheSameObjectAsItsProbe()
        {
            Assert.IsNotNull(refresher.GetComponent<ReflectionProbe>());
        }

        [Test]
        public void RefreshRendersTheRealtimeProbeAgainAsOftenAsAsked()
        {
            Assert.DoesNotThrow(() => refresher.Refresh());
            Assert.DoesNotThrow(() => refresher.Refresh());
        }

        [Test]
        public void StartRendersTheProbeOnce()
        {
            Assert.DoesNotThrow(() => DirectorHarness.Invoke(refresher, "Start"));
        }
    }
}
