using UnityEngine;

namespace Factory.Choreography
{
    /// <summary>Where a box rests on the belt. Boxes queued at one station spread along the belt, then stack.</summary>
    public static class BoxSpots
    {
        public static readonly Vector3 BoxSize = new Vector3(0.5f, 0.34f, 0.4f);

        const int PerLayer = 5;
        static readonly float[] AlongOffsets = { 0f, 0.55f, -0.55f, 1.1f, -1.1f };

        public static float AlongOffset(int stackIndex)
        {
            return AlongOffsets[Mathf.Max(0, stackIndex) % PerLayer];
        }

        public static int Layer(int stackIndex)
        {
            return Mathf.Max(0, stackIndex) / PerLayer;
        }

        /// <summary>Box centre for a stack index on a belt surface point; beltAxis is the direction the belt runs.</summary>
        public static Vector3 At(Vector3 beltSurfacePoint, Vector3 beltAxis, int stackIndex)
        {
            float lift = BoxSize.y * 0.5f + Layer(stackIndex) * BoxSize.y;
            return beltSurfacePoint + beltAxis.normalized * AlongOffset(stackIndex) + Vector3.up * lift;
        }
    }
}
