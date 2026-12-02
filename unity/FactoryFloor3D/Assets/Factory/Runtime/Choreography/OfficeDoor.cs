using System;
using System.Collections.Generic;
using Factory.Floor;
using UnityEngine;

namespace Factory.Choreography
{
    /// <summary>The office's sliding glass door: it slides open while someone is near the doorway and closes after them.</summary>
    internal sealed class OfficeDoor
    {
        /// <summary>How close to the doorway a walker has to be for the door to open.</summary>
        public const float ReachMetres = 1.5f;
        /// <summary>Fraction of the full opening the leaves travel per choreography second.</summary>
        public const float SlideRate = 5f;

        readonly Transform[] leaves;
        readonly Vector3[] closed;
        readonly Vector3[] openOffsets;
        readonly Vector3 doorway;
        float target;

        public OfficeDoor(OfficeAnchors office)
        {
            leaves = office.DoorLeaves;
            openOffsets = office.DoorOpenOffsets;
            doorway = office.Doorway;
            closed = new Vector3[leaves.Length];
            for (int index = 0; index < leaves.Length; index++)
            {
                closed[index] = leaves[index].localPosition;
            }
        }

        /// <summary>0 when closed, 1 when fully open.</summary>
        public float Openness { get; private set; }

        /// <summary>Raised when the leaves start sliding open or closed.</summary>
        public event Action Sliding;

        /// <summary>Slides toward open while any of the walkers is within reach of the doorway, toward closed otherwise.</summary>
        public void Tick(float deltaSeconds, IEnumerable<Vector3> walkers)
        {
            float wanted = AnyNear(walkers) ? 1f : 0f;
            if (wanted != target)
            {
                target = wanted;
                Sliding?.Invoke();
            }
            Openness = Mathf.MoveTowards(Openness, target, SlideRate * Mathf.Max(0f, deltaSeconds));
            for (int index = 0; index < leaves.Length; index++)
            {
                leaves[index].localPosition = closed[index] + openOffsets[index] * Openness;
            }
        }

        bool AnyNear(IEnumerable<Vector3> walkers)
        {
            foreach (Vector3 walker in walkers)
            {
                Vector3 offset = walker - doorway;
                offset.y = 0f;
                if (offset.magnitude <= ReachMetres)
                {
                    return true;
                }
            }
            return false;
        }
    }
}
