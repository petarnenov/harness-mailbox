using System.Collections.Generic;
using Factory.Core;
using Factory.Data;
using NUnit.Framework;

namespace Factory.Tests.Data
{
    public sealed class ApiClientTests
    {
        public sealed class RawFailure
        {
            public readonly string Name;
            public readonly bool TransportOk;
            public readonly long Status;
            public readonly string Body;
            public readonly string ExpectedKey;
            public readonly string RawFragment;

            public RawFailure(string name, bool transportOk, long status, string body, string expectedKey, string rawFragment)
            {
                Name = name;
                TransportOk = transportOk;
                Status = status;
                Body = body;
                ExpectedKey = expectedKey;
                RawFragment = rawFragment;
            }

            public override string ToString()
            {
                return Name;
            }
        }

        static IEnumerable<RawFailure> RealisticRawFailures()
        {
            yield return new RawFailure("transport error", false, 0, "Cannot connect to destination host", FactoryStatusKeys.Unavailable, "Cannot connect");
            yield return new RawFailure("transport error without body", false, 0, null, FactoryStatusKeys.Unavailable, "destination");
            yield return new RawFailure("http 500 html", true, 500,
                "<html><body><h1>Internal Server Error</h1><pre>File /srv/app/server.py, line 42</pre></body></html>", FactoryStatusKeys.Unavailable, "Internal Server Error");
            yield return new RawFailure("http 404", true, 404, "Not Found: /api/factory", FactoryStatusKeys.Unavailable, "Not Found");
            yield return new RawFailure("http 200 html page", true, 200,
                "<html><body>Cannot connect to destination host</body></html>", FactoryStatusKeys.Invalid, "Cannot connect");
            yield return new RawFailure("http 200 traceback text", true, 200,
                "Traceback (most recent call last): KeyError: 'lanes'", FactoryStatusKeys.Invalid, "Traceback");
        }

        [TestCaseSource(nameof(RealisticRawFailures))]
        public void RawErrorBecomesFixedText(RawFailure failure)
        {
            FactoryFetchResult result = FactoryApiClient.Interpret(failure.TransportOk, failure.Status, failure.Body);
            string report = FactoryBridge.ReportJson(result.StatusKey, new List<FactoryTaskRef>());

            Assert.IsFalse(result.Ok);
            Assert.IsNull(result.Plan);
            Assert.AreEqual(failure.ExpectedKey, result.StatusKey);
            Assert.IsTrue(result.StatusKey == "factory.unavailable" || result.StatusKey == "factory.invalid");
            Assert.AreEqual("{\"status\":\"" + failure.ExpectedKey + "\",\"tasks\":[]}", report);
            StringAssert.DoesNotContain(failure.RawFragment, report);
            StringAssert.DoesNotContain(failure.RawFragment, result.StatusKey);
        }

        [Test]
        public void AValidBodyBecomesAPlanWithTheOkKey()
        {
            FactoryFetchResult result = FactoryApiClient.Interpret(true, 200, TestData.SamplePayload());

            Assert.IsTrue(result.Ok);
            Assert.AreEqual(FactoryStatusKeys.Ok, result.StatusKey);
            Assert.AreEqual(3, result.Plan.Boxes.Count);
        }

        [TestCase(199)]
        [TestCase(300)]
        [TestCase(404)]
        [TestCase(500)]
        public void AnyStatusOutsideTwoHundredIsUnavailableEvenWithAValidBody(long status)
        {
            FactoryFetchResult result = FactoryApiClient.Interpret(true, status, TestData.SamplePayload());

            Assert.IsFalse(result.Ok);
            Assert.AreEqual(FactoryStatusKeys.Unavailable, result.StatusKey);
        }

        [Test]
        public void StatusRangeEdgesTwoHundredAndTwoNinetyNineAreAccepted()
        {
            Assert.IsTrue(FactoryApiClient.Interpret(true, 200, TestData.SamplePayload()).Ok);
            Assert.IsTrue(FactoryApiClient.Interpret(true, 299, TestData.SamplePayload()).Ok);
        }

        [Test]
        public void BuildUrlAppendsTheModeAndDropsATrailingSlash()
        {
            Assert.AreEqual("http://host:1/api/factory?mode=demo", FactoryApiClient.BuildUrl("http://host:1/", "demo"));
            Assert.AreEqual("http://host:1/api/factory?mode=live", FactoryApiClient.BuildUrl("http://host:1", "live"));
        }

        [Test]
        public void BuildUrlOfAnUnknownModeRequestsLiveAndAnEmptyBaseIsSameOrigin()
        {
            Assert.AreEqual("/api/factory?mode=live", FactoryApiClient.BuildUrl(null, "x&y=1"));
            Assert.AreEqual("/api/factory?mode=live", FactoryApiClient.BuildUrl(string.Empty, null));
        }

        [Test]
        public void NormalizeModeKeepsOnlyDemoAndRequestsLiveOtherwise()
        {
            Assert.AreEqual("demo", FactoryApiClient.NormalizeMode("demo"));
            Assert.AreEqual("live", FactoryApiClient.NormalizeMode("live"));
            Assert.AreEqual("live", FactoryApiClient.NormalizeMode("DEMO"));
        }

        [Test]
        public void EditorBaseUrlDefaultsToTheLocalDashboardAndTrimsASlash()
        {
            Assert.AreEqual(FactoryApiClient.DefaultEditorBaseUrl, FactoryApiClient.ResolveBaseUrl(string.Empty));
            Assert.AreEqual(FactoryApiClient.DefaultEditorBaseUrl, FactoryApiClient.ResolveBaseUrl("   "));
            Assert.AreEqual("http://dash:9", FactoryApiClient.ResolveBaseUrl("http://dash:9/"));
        }

        [Test]
        public void ClientBuildsItsUrlFromTheResolvedBase()
        {
            var client = new FactoryApiClient("http://dash:9/");

            Assert.AreEqual("http://dash:9/api/factory?mode=demo", client.UrlFor("demo"));
            Assert.AreEqual(FactoryApiClient.DefaultEditorBaseUrl + "/api/factory?mode=live", new FactoryApiClient().UrlFor("anything"));
        }
    }
}
