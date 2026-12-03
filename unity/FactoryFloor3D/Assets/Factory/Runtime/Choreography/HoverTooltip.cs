using UnityEngine;

namespace Factory.Choreography
{
    /// <summary>Shows the HoverInfo of the robot or box under the mouse in a large screen-space balloon.</summary>
    public sealed class HoverTooltip : MonoBehaviour
    {
        public const float MaxRayDistance = 200f;
        const int TextureSize = 32;
        const int BorderWidth = 2;
        static readonly Color Fill = new Color(0.078f, 0.157f, 0.227f, 0.96f);
        static readonly Color Outline = new Color(0.5f, 0.67f, 1f, 1f);
        static readonly Color BodyColour = new Color(0.86f, 0.91f, 0.96f, 1f);

        Camera viewCamera;
        bool active;
        bool visible;
        string heading = string.Empty;
        string detail = string.Empty;
        Vector2 mouse;
        float styleScale;
        GUIStyle panelStyle;
        GUIStyle headingStyle;
        GUIStyle bodyStyle;
        Texture2D tailTexture;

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
            HoverInfo info = Find(mouse);
            if (info == null)
            {
                return;
            }
            heading = info.Heading;
            detail = info.Detail;
            visible = true;
        }

        /// <summary>The panel text for the robot or box under the screen point, or null when nothing hoverable is there.</summary>
        internal string Evaluate(Vector2 pointer)
        {
            HoverInfo info = Find(pointer);
            return info == null ? null : Join(info.Heading, info.Detail);
        }

        HoverInfo Find(Vector2 pointer)
        {
            Ray ray = viewCamera.ScreenPointToRay(pointer);
            if (!Physics.Raycast(ray, out RaycastHit hit, MaxRayDistance, Physics.DefaultRaycastLayers, QueryTriggerInteraction.Ignore))
            {
                return null;
            }
            return hit.collider.GetComponentInParent<HoverInfo>();
        }

        static string Join(string first, string rest)
        {
            return rest.Length == 0 ? first : first + "\n" + rest;
        }

        internal bool Visible => visible;
        internal string Text => Join(heading, detail);
        internal string Heading => heading;
        internal string Detail => detail;
        internal bool Active => active;

        void OnGUI()
        {
            if (!visible)
            {
                return;
            }
            var screen = new Vector2(Screen.width, Screen.height);
            EnsureStyles(GUI.skin.label, TooltipLayout.Scale(screen.y));
            Balloon balloon = Measure(screen);
            GUI.DrawTextureWithTexCoords(balloon.Tail, tailTexture, balloon.TailCoords);
            GUI.Box(balloon.Panel, GUIContent.none, panelStyle);
            GUI.Label(balloon.Heading, heading, headingStyle);
            GUI.Label(balloon.Body, detail, bodyStyle);
        }

        /// <summary>Builds the styles for the scale once, and again only when the view height changes the scale.</summary>
        internal void EnsureStyles(GUIStyle baseStyle, float scale)
        {
            if (panelStyle != null && Mathf.Approximately(scale, styleScale))
            {
                return;
            }
            styleScale = scale;
            if (tailTexture == null)
            {
                panelStyle = CreatePanelStyle(BalloonTexture());
                tailTexture = TailTexture();
            }
            headingStyle = CreateHeadingStyle(baseStyle, scale);
            bodyStyle = CreateBodyStyle(baseStyle, scale);
        }

        /// <summary>Where the tail, the panel and its two text blocks go for the current texts; needs EnsureStyles first.</summary>
        internal Balloon Measure(Vector2 screen)
        {
            float scale = styleScale;
            var headingContent = new GUIContent(heading);
            var bodyContent = new GUIContent(detail);
            bool hasBody = detail.Length > 0;
            float textWidth = TooltipLayout.TextWidth(headingStyle.CalcSize(headingContent).x, hasBody ? bodyStyle.CalcSize(bodyContent).x : 0f, scale);
            float headingHeight = headingStyle.CalcHeight(headingContent, textWidth);
            float bodyHeight = hasBody ? bodyStyle.CalcHeight(bodyContent, textWidth) : 0f;
            Rect panel = PanelRect(TooltipLayout.PanelSize(textWidth, headingHeight, bodyHeight, scale), screen);
            Vector2 cursor = Cursor(screen);
            float padding = TooltipLayout.Padding * scale;
            var headingRect = new Rect(panel.x + padding, panel.y + padding, textWidth, headingHeight);
            float bodyTop = headingRect.yMax + (hasBody ? TooltipLayout.LineGap * scale : 0f);
            return new Balloon(
                panel,
                TooltipLayout.TailRect(cursor, panel),
                TooltipLayout.TailCoords(cursor, panel),
                headingRect,
                new Rect(headingRect.x, bodyTop, textWidth, bodyHeight));
        }

        internal GUIStyle HeadingStyle => headingStyle;
        internal GUIStyle BodyStyle => bodyStyle;
        internal GUIStyle PanelStyle => panelStyle;

        /// <summary>A nine-sliced rounded rectangle: the texture's rounded corners stay sharp at any panel size.</summary>
        internal static GUIStyle CreatePanelStyle(Texture2D background)
        {
            var created = new GUIStyle();
            created.normal.background = background;
            int border = TooltipLayout.CornerRadius;
            created.border = new RectOffset(border, border, border, border);
            return created;
        }

        internal static GUIStyle CreateHeadingStyle(GUIStyle baseStyle, float scale)
        {
            return CreateTextStyle(baseStyle, TooltipLayout.FontSize(TooltipLayout.HeadingFontSize, scale), FontStyle.Bold, Color.white);
        }

        internal static GUIStyle CreateBodyStyle(GUIStyle baseStyle, float scale)
        {
            return CreateTextStyle(baseStyle, TooltipLayout.FontSize(TooltipLayout.BodyFontSize, scale), FontStyle.Normal, BodyColour);
        }

        static GUIStyle CreateTextStyle(GUIStyle baseStyle, int fontSize, FontStyle fontStyle, Color colour)
        {
            var created = new GUIStyle(baseStyle)
            {
                alignment = TextAnchor.UpperLeft,
                fontSize = fontSize,
                fontStyle = fontStyle,
                wordWrap = true,
                richText = false,
                padding = new RectOffset(0, 0, 0, 0),
                margin = new RectOffset(0, 0, 0, 0)
            };
            created.normal.textColor = colour;
            return created;
        }

        /// <summary>The balloon background: dark fill, light outline and transparent rounded corners.</summary>
        internal static Texture2D BalloonTexture()
        {
            float radius = TooltipLayout.CornerRadius;
            return Paint((x, y) =>
            {
                float distance = EdgeDistance(x, y, radius);
                if (distance <= 0f)
                {
                    return Color.clear;
                }
                Color colour = distance <= BorderWidth ? Outline : Fill;
                colour.a *= Mathf.Clamp01(distance);
                return colour;
            });
        }

        /// <summary>The tail: a wedge with its tip in the top-left corner widening towards the opposite corner.</summary>
        internal static Texture2D TailTexture()
        {
            return Paint((x, y) =>
            {
                float u = x / TextureSize;
                float down = 1f - y / TextureSize;
                bool inside = u >= down * 0.5f && down >= u * 0.5f;
                return inside ? Fill : Color.clear;
            });
        }

        /// <summary>How far the texel centre lies inside the rounded rectangle filling the texture; zero or less is outside.</summary>
        static float EdgeDistance(float x, float y, float radius)
        {
            float cx = Mathf.Clamp(x, radius, TextureSize - radius);
            float cy = Mathf.Clamp(y, radius, TextureSize - radius);
            float fromCentre = new Vector2(x - cx, y - cy).magnitude;
            float toEdge = Mathf.Min(Mathf.Min(x, TextureSize - x), Mathf.Min(y, TextureSize - y));
            return fromCentre > 0f ? radius - fromCentre : toEdge;
        }

        static Texture2D Paint(System.Func<float, float, Color> colourAt)
        {
            var texture = new Texture2D(TextureSize, TextureSize, TextureFormat.RGBA32, false)
            {
                wrapMode = TextureWrapMode.Clamp,
                filterMode = FilterMode.Bilinear,
                hideFlags = HideFlags.HideAndDontSave
            };
            var pixels = new Color[TextureSize * TextureSize];
            for (int y = 0; y < TextureSize; y++)
            {
                for (int x = 0; x < TextureSize; x++)
                {
                    pixels[y * TextureSize + x] = colourAt(x + 0.5f, y + 0.5f);
                }
            }
            texture.SetPixels(pixels);
            texture.Apply();
            return texture;
        }

        Vector2 Cursor(Vector2 screen)
        {
            return new Vector2(mouse.x, screen.y - mouse.y);
        }

        /// <summary>Screen rectangle (origin top left) of the panel next to the last pointer position.</summary>
        internal Rect PanelRect(Vector2 size, Vector2 screen)
        {
            return new Rect(TooltipLayout.Place(Cursor(screen), size, screen), size);
        }
    }

    /// <summary>Screen rectangles (origin top left) of one hover balloon.</summary>
    internal readonly struct Balloon
    {
        public readonly Rect Panel;
        public readonly Rect Tail;
        public readonly Rect TailCoords;
        public readonly Rect Heading;
        public readonly Rect Body;

        public Balloon(Rect panel, Rect tail, Rect tailCoords, Rect heading, Rect body)
        {
            Panel = panel;
            Tail = tail;
            TailCoords = tailCoords;
            Heading = heading;
            Body = body;
        }
    }
}
