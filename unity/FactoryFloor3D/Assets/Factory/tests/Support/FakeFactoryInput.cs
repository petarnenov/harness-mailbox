using Factory.Choreography;
using UnityEngine;

namespace Factory.Tests
{
    /// <summary>Scripted pointer state; install it with FactoryInput.Source and restore the Unity source in TearDown.</summary>
    internal sealed class FakeFactoryInput : IFactoryInputSource
    {
        public bool HasMouse = true;
        public Vector2 Mouse;
        public bool RightHeld;
        public bool LeftHeld;
        public float Scroll;

        public bool TryGetMouse(out Vector2 position)
        {
            position = Mouse;
            return HasMouse;
        }

        public bool RightButtonHeld()
        {
            return RightHeld;
        }

        public bool LeftButtonHeld()
        {
            return LeftHeld;
        }

        public float ScrollY()
        {
            return Scroll;
        }
    }
}
