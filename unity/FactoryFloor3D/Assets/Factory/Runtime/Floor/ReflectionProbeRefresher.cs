using UnityEngine;

namespace Factory.Floor
{
    /// <summary>Renders the realtime probe once on start and again on request (for example after a theme change).</summary>
    [RequireComponent(typeof(ReflectionProbe))]
    public sealed class ReflectionProbeRefresher : MonoBehaviour
    {
        ReflectionProbe probe;

        void Start()
        {
            Refresh();
        }

        public void Refresh()
        {
            if (probe == null)
            {
                probe = GetComponent<ReflectionProbe>();
            }
            probe.RenderProbe();
        }
    }
}
