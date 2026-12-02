using UnityEngine;

namespace Factory.Choreography
{
    /// <summary>Pure camera rules: framing distance, clamps, zoom steps and the idle dolly.</summary>
    public static class CameraMath
    {
        public const float DefaultPitch = 35f;
        public const float DefaultYaw = -20f;
        public const float MinDistance = 4f;
        public const float MinPitch = 18f;
        public const float MaxPitch = 75f;
        public const float MinZoom = 0.1f;
        public const float MaxZoom = 1.4f;
        public const float IdleDelaySeconds = 6f;
        public const float DollyAmplitude = 0.03f;
        public const float DollyRate = 0.3f;
        const float FitMargin = 1.08f;
        const float ScrollStep = 0.1f;
        const float ScrollLimit = 3f;

        /// <summary>Distance from the bounds centre at which the whole box fits the view.</summary>
        public static float FitDistance(Vector3 size, float verticalFovDegrees, float aspect, float pitchDegrees)
        {
            float tanVertical = Mathf.Tan(Mathf.Clamp(verticalFovDegrees, 1f, 170f) * 0.5f * Mathf.Deg2Rad);
            float tanHorizontal = tanVertical * Mathf.Max(0.1f, aspect);
            float pitch = pitchDegrees * Mathf.Deg2Rad;
            float halfWidth = size.x * 0.5f;
            float halfHeight = (size.z * Mathf.Sin(pitch) + size.y * Mathf.Cos(pitch)) * 0.5f;
            float fit = Mathf.Max(halfWidth / tanHorizontal, halfHeight / tanVertical) * FitMargin;
            return fit + size.z * 0.5f * Mathf.Cos(pitch);
        }

        /// <summary>Ground footprint of a box seen after turning it by the yaw: the axis-aligned size the camera must fit.</summary>
        public static Vector3 YawedFootprint(Vector3 size, float yawDegrees)
        {
            float yaw = yawDegrees * Mathf.Deg2Rad;
            float cos = Mathf.Abs(Mathf.Cos(yaw));
            float sin = Mathf.Abs(Mathf.Sin(yaw));
            return new Vector3(size.x * cos + size.z * sin, size.y, size.x * sin + size.z * cos);
        }

        /// <summary>The smallest zoom ratio that keeps the camera at least MinDistance from its target.</summary>
        public static float ClosestZoom(float framedDistance)
        {
            return Mathf.Clamp(MinDistance / Mathf.Max(0.01f, framedDistance), MinZoom, MaxZoom);
        }

        public static float ClampPitch(float degrees)
        {
            return Mathf.Clamp(degrees, MinPitch, MaxPitch);
        }

        /// <summary>Any yaw folded into [-180, 180): the camera orbits the floor all the way round.</summary>
        public static float WrapYaw(float degrees)
        {
            return Mathf.Repeat(degrees + 180f, 360f) - 180f;
        }

        /// <summary>The zoom ratio (distance / framed distance) after a scroll; positive scroll zooms in.</summary>
        public static float ZoomAfter(float zoom, float scroll)
        {
            float step = Mathf.Clamp(scroll, -ScrollLimit, ScrollLimit) * ScrollStep;
            return Mathf.Clamp(zoom * (1f - step), MinZoom, MaxZoom);
        }

        /// <summary>
        /// The orbit target after the camera distance is scaled by distanceRatio about a ground anchor: scaling the
        /// camera about a point on a view ray keeps that point at the same place on screen.
        /// </summary>
        public static Vector3 ZoomTowards(Vector3 target, Vector3 anchor, float distanceRatio)
        {
            return anchor + (target - anchor) * distanceRatio;
        }

        /// <summary>The point moved onto the ground footprint of the bounds, so zooming never orbits empty space.</summary>
        public static Vector3 ClampToFootprint(Vector3 point, Bounds bounds)
        {
            return new Vector3(
                Mathf.Clamp(point.x, bounds.min.x, bounds.max.x),
                point.y,
                Mathf.Clamp(point.z, bounds.min.z, bounds.max.z));
        }

        /// <summary>Relative distance change of the slow idle dolly; zero until the camera has been idle long enough.</summary>
        public static float DollyOffset(float time, float idleSeconds)
        {
            if (idleSeconds < IdleDelaySeconds)
            {
                return 0f;
            }
            float ramp = Mathf.Clamp01((idleSeconds - IdleDelaySeconds) / IdleDelaySeconds);
            return Mathf.Sin(time * DollyRate) * DollyAmplitude * ramp;
        }

        public static void Pose(Vector3 target, float yawDegrees, float pitchDegrees, float distance, out Vector3 position, out Quaternion rotation)
        {
            rotation = Quaternion.Euler(pitchDegrees, yawDegrees, 0f);
            position = target - rotation * Vector3.forward * distance;
        }
    }

    /// <summary>Where the hover panel goes so it stays on screen. Coordinates have their origin top left.</summary>
    public static class TooltipLayout
    {
        public const float CursorOffset = 14f;

        public static Vector2 Place(Vector2 cursor, Vector2 size, Vector2 screen)
        {
            float x = cursor.x + CursorOffset;
            if (x + size.x > screen.x)
            {
                x = cursor.x - CursorOffset - size.x;
            }
            float y = cursor.y + CursorOffset;
            if (y + size.y > screen.y)
            {
                y = cursor.y - CursorOffset - size.y;
            }
            return new Vector2(Mathf.Max(0f, x), Mathf.Max(0f, y));
        }
    }
}
