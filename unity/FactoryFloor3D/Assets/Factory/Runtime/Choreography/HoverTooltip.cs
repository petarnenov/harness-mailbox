using UnityEngine;

namespace Factory.Choreography
{
    /// <summary>Shows the HoverInfo of the robot or box under the mouse in a small screen-space panel.</summary>
    public sealed class HoverTooltip : MonoBehaviour
    {
        public const float MaxRayDistance = 200f;
        const int FontSize = 14;

        Camera viewCamera;
        bool active;
        bool visible;
        string text = string.Empty;
        Vector2 mouse;
        GUIStyle style;

        public void Bind(Camera camera)
        {
            viewCamera = camera;
        }

        /// <summary>Turns hovering on or off; off also hides the panel.</summary>
        public void SetActive(bool on)
        {
            active = on;
            if (!on)
            {
                visible = false;
            }
        }

        void Update()
        {
            visible = false;
            if (!active || viewCamera == null || !FactoryInput.TryGetMouse(out mouse))
            {
                return;
            }
            string panelText = Evaluate(mouse);
            if (panelText == null)
            {
                return;
            }
            text = panelText;
            visible = true;
        }

        /// <summary>The panel text for the robot or box under the screen point, or null when nothing hoverable is there.</summary>
        internal string Evaluate(Vector2 pointer)
        {
            Ray ray = viewCamera.ScreenPointToRay(pointer);
            if (!Physics.Raycast(ray, out RaycastHit hit, MaxRayDistance, Physics.DefaultRaycastLayers, QueryTriggerInteraction.Ignore))
            {
                return null;
            }
            HoverInfo info = hit.collider.GetComponentInParent<HoverInfo>();
            if (info == null)
            {
                return null;
            }
            return info.Detail.Length == 0 ? info.Heading : info.Heading + "\n" + info.Detail;
        }

        internal bool Visible => visible;
        internal string Text => text;
        internal bool Active => active;

        void OnGUI()
        {
            if (!visible)
            {
                return;
            }
            if (style == null)
            {
                style = CreateStyle(GUI.skin.box);
            }
            var content = new GUIContent(text);
            GUI.Box(PanelRect(style.CalcSize(content), new Vector2(Screen.width, Screen.height)), content, style);
        }

        internal static GUIStyle CreateStyle(GUIStyle baseStyle)
        {
            var created = new GUIStyle(baseStyle)
            {
                alignment = TextAnchor.UpperLeft,
                fontSize = FontSize,
                padding = new RectOffset(8, 8, 6, 6)
            };
            created.normal.textColor = Color.white;
            return created;
        }

        /// <summary>Screen rectangle (origin top left) of the panel next to the last pointer position.</summary>
        internal Rect PanelRect(Vector2 size, Vector2 screen)
        {
            var cursor = new Vector2(mouse.x, screen.y - mouse.y);
            return new Rect(TooltipLayout.Place(cursor, size, screen), size);
        }
    }
}
