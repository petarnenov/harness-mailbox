using UnityEngine;

namespace Factory.Choreography
{
    /// <summary>Where pointer state comes from; tests replace the Unity-backed default.</summary>
    public interface IFactoryInputSource
    {
        bool TryGetMouse(out Vector2 position);
        bool RightButtonHeld();
        bool LeftButtonHeld();

        /// <summary>Wheel notches since the last frame; positive scrolls up.</summary>
        float ScrollY();
    }

    /// <summary>Mouse input behind one door: the legacy Input Manager when enabled, else the Input System.</summary>
    public static class FactoryInput
    {
        static readonly IFactoryInputSource UnityDefault = new UnityInputSource();

        internal static IFactoryInputSource Source { get; set; } = UnityDefault;

        internal static void UseUnityInput()
        {
            Source = UnityDefault;
        }

        public static bool TryGetMouse(out Vector2 position)
        {
            return Source.TryGetMouse(out position);
        }

        public static bool RightButtonHeld()
        {
            return Source.RightButtonHeld();
        }

        public static bool LeftButtonHeld()
        {
            return Source.LeftButtonHeld();
        }

        /// <summary>Wheel notches since the last frame; positive scrolls up.</summary>
        public static float ScrollY()
        {
            return Source.ScrollY();
        }

        sealed class UnityInputSource : IFactoryInputSource
        {
            public bool TryGetMouse(out Vector2 position)
            {
#if ENABLE_LEGACY_INPUT_MANAGER
                position = Input.mousePosition;
                return true;
#elif ENABLE_INPUT_SYSTEM
                UnityEngine.InputSystem.Mouse mouse = UnityEngine.InputSystem.Mouse.current;
                position = mouse != null ? mouse.position.ReadValue() : Vector2.zero;
                return mouse != null;
#else
                position = Vector2.zero;
                return false;
#endif
            }

            public bool RightButtonHeld()
            {
#if ENABLE_LEGACY_INPUT_MANAGER
                return Input.GetMouseButton(1);
#elif ENABLE_INPUT_SYSTEM
                UnityEngine.InputSystem.Mouse mouse = UnityEngine.InputSystem.Mouse.current;
                return mouse != null && mouse.rightButton.isPressed;
#else
                return false;
#endif
            }

            public bool LeftButtonHeld()
            {
#if ENABLE_LEGACY_INPUT_MANAGER
                return Input.GetMouseButton(0);
#elif ENABLE_INPUT_SYSTEM
                UnityEngine.InputSystem.Mouse mouse = UnityEngine.InputSystem.Mouse.current;
                return mouse != null && mouse.leftButton.isPressed;
#else
                return false;
#endif
            }

            public float ScrollY()
            {
#if ENABLE_LEGACY_INPUT_MANAGER
                return Input.mouseScrollDelta.y;
#elif ENABLE_INPUT_SYSTEM
                UnityEngine.InputSystem.Mouse mouse = UnityEngine.InputSystem.Mouse.current;
                return mouse != null ? mouse.scroll.ReadValue().y / 120f : 0f;
#else
                return 0f;
#endif
            }
        }
    }
}
