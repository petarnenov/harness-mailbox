using UnityEngine;

namespace Factory.Choreography
{
    /// <summary>The fixed and data texts shown by the hover panel for the collider this sits on.</summary>
    public sealed class HoverInfo : MonoBehaviour
    {
        public string Heading = string.Empty;
        public string Detail = string.Empty;

        public static HoverInfo Attach(GameObject target, string heading, string detail)
        {
            var info = target.AddComponent<HoverInfo>();
            info.Heading = heading ?? string.Empty;
            info.Detail = detail ?? string.Empty;
            return info;
        }
    }
}
