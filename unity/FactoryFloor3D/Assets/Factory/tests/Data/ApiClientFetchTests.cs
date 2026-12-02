using System;
using System.Collections;
using System.Collections.Generic;
using System.Diagnostics;
using System.Text.RegularExpressions;
using Factory.Data;
using NUnit.Framework;
using UnityEngine;
using UnityEngine.TestTools;

namespace Factory.Tests.Data
{
    /// <summary>Fetch through a scripted transport and through the real UnityWebRequest transport against a closed port.</summary>
    public sealed class ApiClientFetchTests
    {
        const string ClosedLoopbackUrl = "http://127.0.0.1:9";
        const double RealTransportBudgetSeconds = 15.0;
        static readonly Regex FetchFailedWarning = new Regex("Factory fetch failed");

        sealed class ScriptedTransport
        {
            readonly FactoryTransportResponse response;
            public readonly List<string> Urls = new List<string>();
            public int TimeoutSeconds;

            public ScriptedTransport(FactoryTransportResponse response)
            {
                this.response = response;
            }

            public IEnumerator Send(string url, int timeoutSeconds, Action<FactoryTransportResponse> done)
            {
                Urls.Add(url);
                TimeoutSeconds = timeoutSeconds;
                yield return null;
                done(response);
            }
        }

        static FactoryFetchResult Drain(FactoryApiClient client, string mode, out int doneCalls)
        {
            FactoryFetchResult result = null;
            int calls = 0;
            DrainRoutine(client.Fetch(mode, fetched => { result = fetched; calls++; }));
            doneCalls = calls;
            return result;
        }

        static void DrainRoutine(IEnumerator routine)
        {
            while (routine.MoveNext())
            {
                if (routine.Current is IEnumerator inner)
                {
                    DrainRoutine(inner);
                }
            }
        }

        static FactoryApiClient ClientWith(ScriptedTransport transport)
        {
            return new FactoryApiClient("http://dash:9", transport.Send);
        }

        [Test]
        public void AGoodReplyBecomesAPlanAndIsRequestedOnceWithTheTimeout()
        {
            var transport = new ScriptedTransport(new FactoryTransportResponse(true, 200, TestData.SamplePayload(), "Success"));

            FactoryFetchResult result = Drain(ClientWith(transport), "demo", out int doneCalls);

            Assert.IsTrue(result.Ok);
            Assert.AreEqual(1, doneCalls);
            CollectionAssert.AreEqual(new[] { "http://dash:9/api/factory?mode=demo" }, transport.Urls);
            Assert.AreEqual(FactoryApiClient.TimeoutSeconds, transport.TimeoutSeconds);
        }

        [Test]
        public void AnUnknownModeIsRequestedAsLive()
        {
            var transport = new ScriptedTransport(new FactoryTransportResponse(true, 200, TestData.SamplePayload(), "Success"));

            Drain(ClientWith(transport), "x&y=1", out _);

            CollectionAssert.AreEqual(new[] { "http://dash:9/api/factory?mode=live" }, transport.Urls);
        }

        [Test]
        public void AFailedTransportBecomesTheFixedUnavailableKeyAndTheRawDetailOnlyGoesToTheLog()
        {
            const string RawDetail = "Cannot connect to destination host";
            var transport = new ScriptedTransport(new FactoryTransportResponse(false, 0, null, RawDetail));
            LogAssert.Expect(LogType.Warning, FetchFailedWarning);

            FactoryFetchResult result = Drain(ClientWith(transport), "live", out int doneCalls);

            AssertFixedKeyWithoutRawText(result, "factory.unavailable", RawDetail);
            Assert.AreEqual(1, doneCalls);
        }

        [Test]
        public void AServerErrorPageNeverReachesTheStatusKeyOrTheReport()
        {
            const string RawBody = "<html><body><h1>Internal Server Error</h1><pre>File /srv/app/server.py, line 42</pre></body></html>";
            var transport = new ScriptedTransport(new FactoryTransportResponse(true, 500, RawBody, "Success"));
            LogAssert.Expect(LogType.Warning, FetchFailedWarning);

            FactoryFetchResult result = Drain(ClientWith(transport), "live", out _);

            AssertFixedKeyWithoutRawText(result, "factory.unavailable", "Internal Server Error");
        }

        [Test]
        public void AnOkReplyWithAnUnreadableBodyBecomesTheInvalidKey()
        {
            const string RawBody = "Traceback (most recent call last): KeyError: 'lanes'";
            var transport = new ScriptedTransport(new FactoryTransportResponse(true, 200, RawBody, "Success"));
            LogAssert.Expect(LogType.Warning, FetchFailedWarning);

            FactoryFetchResult result = Drain(ClientWith(transport), "live", out _);

            AssertFixedKeyWithoutRawText(result, "factory.invalid", "Traceback");
        }

        [UnityTest]
        public IEnumerator TheDefaultTransportMapsAClosedPortToTheFixedUnavailableKey()
        {
            var client = new FactoryApiClient(ClosedLoopbackUrl);
            FactoryFetchResult result = null;
            LogAssert.Expect(LogType.Warning, FetchFailedWarning);
            IEnumerator steps = Flatten(client.Fetch("live", fetched => result = fetched));
            var clock = Stopwatch.StartNew();

            while (steps.MoveNext())
            {
                Assert.Less(clock.Elapsed.TotalSeconds, RealTransportBudgetSeconds, "the request to a closed port did not finish");
                yield return null;
            }

            AssertFixedKeyWithoutRawText(result, "factory.unavailable", "ConnectionError");
        }

        /// <summary>Plays nested routines and waits on async operations one editor frame at a time.</summary>
        static IEnumerator Flatten(IEnumerator routine)
        {
            while (routine.MoveNext())
            {
                object current = routine.Current;
                if (current is IEnumerator inner)
                {
                    IEnumerator nested = Flatten(inner);
                    while (nested.MoveNext())
                    {
                        yield return nested.Current;
                    }
                }
                else if (current is AsyncOperation operation)
                {
                    while (!operation.isDone)
                    {
                        yield return null;
                    }
                }
                else
                {
                    yield return null;
                }
            }
        }

        static void AssertFixedKeyWithoutRawText(FactoryFetchResult result, string expectedKey, string rawFragment)
        {
            Assert.IsNotNull(result, "the fetch must always report a result");
            Assert.IsFalse(result.Ok);
            Assert.IsNull(result.Plan);
            Assert.AreEqual(expectedKey, result.StatusKey);
            string report = FactoryBridge.ReportJson(result.StatusKey, new List<FactoryTaskRef>());
            Assert.AreEqual("{\"status\":\"" + expectedKey + "\",\"tasks\":[]}", report);
            StringAssert.DoesNotContain(rawFragment, report);
            StringAssert.DoesNotContain(rawFragment, result.StatusKey);
        }
    }
}
