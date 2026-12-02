using System;
using System.Collections;
using Factory.Core;
using UnityEngine;
using UnityEngine.Networking;

namespace Factory.Data
{
    /// <summary>Outcome of one fetch: either a plan, or a fixed status key. Never raw error text.</summary>
    public sealed class FactoryFetchResult
    {
        public readonly FactoryPlan Plan;
        public readonly string StatusKey;
        public bool Ok => Plan != null;

        public FactoryFetchResult(FactoryPlan plan, string statusKey)
        {
            Plan = plan;
            StatusKey = statusKey;
        }
    }

    /// <summary>What a transport reports for one GET; Detail is technical text for the log only.</summary>
    public readonly struct FactoryTransportResponse
    {
        public readonly bool Ok;
        public readonly long Status;
        public readonly string Body;
        public readonly string Detail;

        public FactoryTransportResponse(bool ok, long status, string body, string detail)
        {
            Ok = ok;
            Status = status;
            Body = body;
            Detail = detail;
        }
    }

    /// <summary>Performs one GET and reports through done; replaceable so tests can drive the fetch synchronously.</summary>
    public delegate IEnumerator FactoryTransport(string url, int timeoutSeconds, Action<FactoryTransportResponse> done);

    /// <summary>Same-origin GET /api/factory client. Technical detail goes to Debug.LogWarning only.</summary>
    public sealed class FactoryApiClient
    {
        public const string DefaultEditorBaseUrl = "http://127.0.0.1:17171";
        public const int TimeoutSeconds = 10;
        private const string Path = "/api/factory?mode=";

        private readonly string baseUrl;
        private readonly FactoryTransport transport;

        /// <param name="configuredBaseUrl">Used in the Editor only (empty means the default); players use the page origin.</param>
        /// <param name="requestTransport">Null uses UnityWebRequest.</param>
        public FactoryApiClient(string configuredBaseUrl = "", FactoryTransport requestTransport = null)
        {
            baseUrl = ResolveBaseUrl(configuredBaseUrl);
            transport = requestTransport ?? SendWithUnityWebRequest;
        }

        public static string ResolveBaseUrl(string configuredBaseUrl)
        {
#if UNITY_EDITOR
            return string.IsNullOrWhiteSpace(configuredBaseUrl) ? DefaultEditorBaseUrl : configuredBaseUrl.TrimEnd('/');
#else
            return string.Empty;
#endif
        }

        /// <summary>Only live and demo exist; any other value is requested as live.</summary>
        public static string NormalizeMode(string mode)
        {
            return mode == FactoryConstants.ModeDemo ? FactoryConstants.ModeDemo : FactoryConstants.ModeLive;
        }

        public static string BuildUrl(string baseUrl, string mode)
        {
            return (baseUrl ?? string.Empty).TrimEnd('/') + Path + NormalizeMode(mode);
        }

        public string UrlFor(string mode) => BuildUrl(baseUrl, mode);

        /// <summary>Maps transport success, HTTP status and body to a result; every failure becomes a fixed key.</summary>
        public static FactoryFetchResult Interpret(bool transportOk, long httpStatus, string body)
        {
            if (!transportOk || httpStatus < 200 || httpStatus > 299) return new FactoryFetchResult(null, FactoryStatusKeys.Unavailable);
            FactoryPlanResult parsed = FactoryPlan.FromJson(body);
            return parsed.Ok ? new FactoryFetchResult(parsed.Plan, FactoryStatusKeys.Ok) : new FactoryFetchResult(null, parsed.FailureKey);
        }

        public IEnumerator Fetch(string mode, Action<FactoryFetchResult> done)
        {
            string url = UrlFor(mode);
            FactoryTransportResponse response = default;
            yield return transport(url, TimeoutSeconds, reply => response = reply);
            FactoryFetchResult result = Interpret(response.Ok, response.Status, response.Body);
            if (!result.Ok) Debug.LogWarning("Factory fetch failed: " + url + " status=" + response.Status + " result=" + response.Detail + " key=" + result.StatusKey);
            done(result);
        }

        private static IEnumerator SendWithUnityWebRequest(string url, int timeoutSeconds, Action<FactoryTransportResponse> done)
        {
            using (UnityWebRequest request = UnityWebRequest.Get(url))
            {
                request.timeout = timeoutSeconds;
                yield return request.SendWebRequest();
                bool transportOk = request.result == UnityWebRequest.Result.Success;
                string body = transportOk ? request.downloadHandler.text : null;
                done(new FactoryTransportResponse(transportOk, request.responseCode, body, request.result.ToString()));
            }
        }
    }
}
