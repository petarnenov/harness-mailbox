using Factory.Floor;
using UnityEngine;

namespace Factory.Choreography
{
    /// <summary>
    /// 3/4 perspective camera: frames the floor bounds, orbits all the way round with the right mouse button, pans with the left button, zooms with the wheel
    /// towards the floor point under the cursor (all clamped) and dollies gently after it has been left alone for a while.
    /// </summary>
    [DisallowMultipleComponent]
    public sealed class CameraRig : MonoBehaviour
    {
        public const string ObjectName = "FactoryCamera";
        const float DragYawPerPixel = 0.25f;
        const float DragPitchPerPixel = 0.2f;

        Camera viewCamera;
        static readonly Plane Ground = new Plane(Vector3.up, Vector3.zero);

        Vector3 target;
        Bounds framedBounds;
        Bounds reachableBounds;
        float yaw = CameraMath.DefaultYaw;
        float pitch = CameraMath.DefaultPitch;
        float zoom = 1f;
        float framedDistance = 20f;
        float lastAspect;
        float idleSeconds;
        float clock;
        bool framed;
        bool dragging;
        bool panning;
        bool rendering = true;
        Vector2 lastMouse;
        Vector2 lastPanMouse;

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
        internal Vector3 Target => target;
        internal float Pitch => pitch;
        internal float Zoom => zoom;
        internal float IdleSeconds => idleSeconds;
        internal bool Dragging => dragging;
        internal bool Panning => panning;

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
            Frame(worldBounds, worldBounds);
        }

        /// <summary>
        /// Frames worldBounds like Frame(Bounds) while letting the wheel zoom towards anything inside reachableBounds,
        /// such as the office and the road beside the work area.
        /// </summary>
        public void Frame(Bounds worldBounds, Bounds reachableBounds)
        {
            this.reachableBounds = reachableBounds;
            target = new Vector3(worldBounds.center.x, 0f, worldBounds.center.z);
            framedBounds = worldBounds;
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
            panning = false;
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
            bool orbited = ReadOrbit(hasMouse, mouse);
            bool panned = ReadPan(hasMouse, mouse);
            bool zoomed = ReadZoom(hasMouse, mouse);
            return orbited || panned || zoomed;
        }

        bool ReadOrbit(bool hasMouse, Vector2 mouse)
        {
            if (!hasMouse || !FactoryInput.RightButtonHeld())
            {
                dragging = false;
                return false;
            }
            bool moved = false;
            if (dragging)
            {
                Vector2 delta = mouse - lastMouse;
                yaw = CameraMath.WrapYaw(yaw + delta.x * DragYawPerPixel);
                pitch = CameraMath.ClampPitch(pitch - delta.y * DragPitchPerPixel);
                moved = delta.sqrMagnitude > 0f;
            }
            dragging = true;
            lastMouse = mouse;
            return moved;
        }

        /// <summary>Left-button drag: the floor point grabbed last frame moves to the cursor, like dragging a map.</summary>
        bool ReadPan(bool hasMouse, Vector2 mouse)
        {
            if (!hasMouse || !FactoryInput.LeftButtonHeld())
            {
                panning = false;
                return false;
            }
            bool moved = false;
            if (panning && mouse != lastPanMouse
                && TryGetGroundUnder(lastPanMouse, out Vector3 grabbed) && TryGetGroundUnder(mouse, out Vector3 under))
            {
                target = CameraMath.ClampToFootprint(target + grabbed - under, reachableBounds);
                moved = true;
            }
            panning = true;
            lastPanMouse = mouse;
            return moved;
        }

        bool ReadZoom(bool hasMouse, Vector2 mouse)
        {
            float scroll = hasMouse ? FactoryInput.ScrollY() : 0f;
            if (Mathf.Abs(scroll) <= 0.001f)
            {
                return false;
            }
            ZoomTowardsCursor(mouse, scroll);
            return true;
        }

        void ZoomTowardsCursor(Vector2 mouse, float scroll)
        {
            float previous = zoom;
            zoom = Mathf.Max(CameraMath.ZoomAfter(zoom, scroll), CameraMath.ClosestZoom(framedDistance));
            if (TryGetGroundUnder(mouse, out Vector3 anchor))
            {
                target = CameraMath.ClampToFootprint(CameraMath.ZoomTowards(target, anchor, zoom / previous), reachableBounds);
            }
        }

        bool TryGetGroundUnder(Vector2 mouse, out Vector3 point)
        {
            point = Vector3.zero;
            if (ViewCamera.pixelWidth <= 0 || ViewCamera.pixelHeight <= 0)
            {
                return false;
            }
            Vector3 viewport = new Vector3(mouse.x / ViewCamera.pixelWidth, mouse.y / ViewCamera.pixelHeight, 0f);
            Ray ray = ViewCamera.ViewportPointToRay(viewport);
            if (!Ground.Raycast(ray, out float hitDistance))
            {
                return false;
            }
            point = ray.GetPoint(hitDistance);
            return true;
        }

        void RefitDistance()
        {
            lastAspect = ViewCamera.aspect;
            framedDistance = CameraMath.FitDistance(CameraMath.YawedFootprint(framedBounds.size, CameraMath.DefaultYaw), ViewCamera.fieldOfView, lastAspect, CameraMath.DefaultPitch);
        }

        void ApplyPose()
        {
            float distance = framedDistance * zoom * (1f + CameraMath.DollyOffset(clock, idleSeconds));
            CameraMath.Pose(target, yaw, pitch, distance, out Vector3 position, out Quaternion rotation);
            transform.SetPositionAndRotation(position, rotation);
        }
    }
}
