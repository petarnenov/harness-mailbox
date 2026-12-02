using Factory.Floor;
using UnityEngine;

namespace Factory.Choreography
{
    /// <summary>
    /// 3/4 perspective camera: frames the floor bounds, orbits with the right mouse button, zooms with the wheel
    /// (both clamped) and dollies gently after it has been left alone for a while.
    /// </summary>
    [DisallowMultipleComponent]
    public sealed class CameraRig : MonoBehaviour
    {
        public const string ObjectName = "FactoryCamera";
        const float DragYawPerPixel = 0.25f;
        const float DragPitchPerPixel = 0.2f;

        Camera viewCamera;
        Vector3 target;
        Vector3 boundsSize;
        float yaw = CameraMath.DefaultYaw;
        float pitch = CameraMath.DefaultPitch;
        float zoom = 1f;
        float framedDistance = 20f;
        float lastAspect;
        float idleSeconds;
        float clock;
        bool framed;
        bool dragging;
        bool rendering = true;
        Vector2 lastMouse;

        public Camera ViewCamera
        {
            get
            {
                if (viewCamera == null)
                {
                    viewCamera = GetComponent<Camera>();
                }
                return viewCamera;
            }
        }

        public float Yaw => yaw;
        internal float Pitch => pitch;
        internal float Zoom => zoom;
        internal float IdleSeconds => idleSeconds;
        internal bool Dragging => dragging;

        static readonly Color DarkBackground = new Color(0.05f, 0.06f, 0.08f);
        static readonly Color LightBackground = new Color(0.16f, 0.18f, 0.21f);

        /// <summary>Clears the view to a solid industrial colour outside the hall.</summary>
        public void ApplyTheme(FloorTheme theme)
        {
            if (ViewCamera != null)
            {
                ViewCamera.clearFlags = CameraClearFlags.SolidColor;
                ViewCamera.backgroundColor = theme == FloorTheme.Dark ? DarkBackground : LightBackground;
            }
        }

        /// <summary>Points the camera at the bounds from the default 3/4 view and forgets any orbit or zoom.</summary>
        public void Frame(Bounds worldBounds)
        {
            target = new Vector3(worldBounds.center.x, 0f, worldBounds.center.z);
            boundsSize = worldBounds.size;
            yaw = CameraMath.DefaultYaw;
            pitch = CameraMath.DefaultPitch;
            zoom = 1f;
            idleSeconds = 0f;
            framed = true;
            RefitDistance();
            ApplyPose();
        }

        /// <summary>Stops or resumes drawing; a stopped camera also ignores input.</summary>
        public void SetRendering(bool on)
        {
            rendering = on;
            dragging = false;
            if (ViewCamera != null)
            {
                ViewCamera.enabled = on;
            }
        }

        void LateUpdate()
        {
            Tick(Time.unscaledDeltaTime);
        }

        /// <summary>One camera step: reads input, refits on an aspect change and applies the pose.</summary>
        internal void Tick(float unscaledDeltaSeconds)
        {
            if (!framed || !rendering || ViewCamera == null)
            {
                return;
            }
            clock += unscaledDeltaSeconds;
            if (Mathf.Abs(ViewCamera.aspect - lastAspect) > 0.01f)
            {
                RefitDistance();
            }
            bool touched = ReadInput();
            idleSeconds = touched ? 0f : idleSeconds + unscaledDeltaSeconds;
            ApplyPose();
        }

        bool ReadInput()
        {
            bool hasMouse = FactoryInput.TryGetMouse(out Vector2 mouse);
            bool touched = false;
            if (hasMouse && FactoryInput.RightButtonHeld())
            {
                if (dragging)
                {
                    Vector2 delta = mouse - lastMouse;
                    yaw = CameraMath.ClampYaw(yaw + delta.x * DragYawPerPixel);
                    pitch = CameraMath.ClampPitch(pitch - delta.y * DragPitchPerPixel);
                    touched = delta.sqrMagnitude > 0f;
                }
                dragging = true;
                lastMouse = mouse;
            }
            else
            {
                dragging = false;
            }

            float scroll = hasMouse ? FactoryInput.ScrollY() : 0f;
            if (Mathf.Abs(scroll) > 0.001f)
            {
                zoom = Mathf.Max(CameraMath.ZoomAfter(zoom, scroll), CameraMath.ClosestZoom(framedDistance));
                touched = true;
            }
            return touched;
        }

        void RefitDistance()
        {
            lastAspect = ViewCamera.aspect;
            framedDistance = CameraMath.FitDistance(CameraMath.YawedFootprint(boundsSize, CameraMath.DefaultYaw), ViewCamera.fieldOfView, lastAspect, CameraMath.DefaultPitch);
        }

        void ApplyPose()
        {
            float distance = framedDistance * zoom * (1f + CameraMath.DollyOffset(clock, idleSeconds));
            CameraMath.Pose(target, yaw, pitch, distance, out Vector3 position, out Quaternion rotation);
            transform.SetPositionAndRotation(position, rotation);
        }
    }
}
