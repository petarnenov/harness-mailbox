using UnityEngine;

namespace Factory.Floor
{
    /// <summary>A world-space standing point and the yaw (degrees about +Y, 0 = facing +Z) to face from it.</summary>
    public readonly struct FloorAnchor
    {
        public FloorAnchor(Vector3 position, float yawDegrees)
        {
            Position = position;
            YawDegrees = yawDegrees;
        }

        public Vector3 Position { get; }
        public float YawDegrees { get; }
        public Quaternion Rotation => Quaternion.Euler(0f, YawDegrees, 0f);
    }
}
