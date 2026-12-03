using Factory.Data;
using UnityEngine;

namespace Factory.Choreography
{
    /// <summary>The cardboard box of one task: visuals, label, hover collider and the parent changes of a hand-over.</summary>
    public sealed class BoxActor
    {
        public const int LabelLength = 8;

        readonly GameObject root;
        readonly Transform container;

        BoxActor(string taskId, GameObject root, Transform container)
        {
            TaskId = taskId;
            this.root = root;
            this.container = container;
        }

        public string TaskId { get; }
        public bool Visible => root.activeSelf;
        public Vector3 WorldPosition => root.transform.position;

        /// <summary>The first characters of the task id, as printed on the box.</summary>
        public static string ShortId(string taskId)
        {
            string text = taskId ?? string.Empty;
            return text.Length <= LabelLength ? text : text.Substring(0, LabelLength);
        }

        public static BoxActor Create(FactoryBox box, string laneLabel, Transform container)
        {
            var root = new GameObject("Box_" + ShortId(box.TaskId));
            root.transform.SetParent(container, false);
            BuildVisuals(root.transform, box.TaskId);

            var collider = root.AddComponent<BoxCollider>();
            collider.size = BoxSpots.BoxSize;
            AttachHoverTexts(root, box, laneLabel);

            root.SetActive(false);
            return new BoxActor(box.TaskId, root, container);
        }

        /// <summary>Ticket keys first when the task names any, then its title, then the lane.</summary>
        static void AttachHoverTexts(GameObject root, FactoryBox box, string laneLabel)
        {
            string title = string.IsNullOrEmpty(box.Title) ? box.TaskId : box.Title;
            if (box.IssueKeys.Count == 0)
            {
                HoverInfo.Attach(root, title, laneLabel);
                return;
            }
            HoverInfo.Attach(root, string.Join(", ", box.IssueKeys), title + "\n" + laneLabel);
        }

        static void BuildVisuals(Transform root, string taskId)
        {
            Vector3 size = BoxSpots.BoxSize;
            Material cardboard = ChoreoShapes.Prop(0.62f, 0.45f, 0.27f);
            Material tape = ChoreoShapes.Prop(0.86f, 0.76f, 0.5f);
            Mesh body = Factory.Robots.RobotMeshes.RoundedBox(size, 0.02f);
            ChoreoShapes.Add(root, "Cardboard", body, cardboard, Vector3.zero, Quaternion.identity, Vector3.one);

            float top = size.y * 0.5f;
            ChoreoShapes.Block(root, "Tape", tape, new Vector3(-0.18f, top, 0f), new Vector3(0.08f, 0.012f, size.z + 0.004f));
            ChoreoShapes.Text(root, "Label", ShortId(taskId), new Vector3(0.06f, top + 0.008f, 0f), Quaternion.Euler(90f, 0f, 0f), 0.011f, new Color(0.15f, 0.1f, 0.05f));
        }

        public void Show(bool visible)
        {
            root.SetActive(visible);
        }

        public void SetWorld(Vector3 position)
        {
            root.transform.position = position;
        }

        public void AttachTo(Transform anchor)
        {
            AttachTo(anchor, Vector3.zero);
        }

        public void AttachTo(Transform parent, Vector3 localPosition)
        {
            Transform transform = root.transform;
            transform.SetParent(parent, false);
            transform.localPosition = localPosition;
            transform.localRotation = Quaternion.identity;
        }

        /// <summary>Back under the scene container, upright, at its current world position.</summary>
        public void Detach()
        {
            Transform transform = root.transform;
            transform.SetParent(container, true);
            transform.rotation = container.rotation;
        }
    }
}
