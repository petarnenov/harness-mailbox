using UnityEngine;

namespace Factory.Choreography
{
    /// <summary>Floating status symbols built from simple blocks. Every glyph lies in the local XY plane and is read from -Z.</summary>
    internal static class GlyphFactory
    {
        const float Front = -0.03f;

        public static GameObject Build(LoopKind kind, int station, Transform parent)
        {
            var root = new GameObject("Glyph_" + kind);
            root.transform.SetParent(parent, false);
            switch (kind)
            {
                case LoopKind.Work: BuildWork(StatusLoops.GlyphFor(station), root.transform); break;
                case LoopKind.Waiting: BuildEnvelope(root.transform); break;
                case LoopKind.Blocked: BuildPadlock(root.transform); break;
            }
            return root;
        }

        public static void BuildWork(WorkGlyph glyph, Transform root)
        {
            switch (glyph)
            {
                case WorkGlyph.Magnifier: BuildMagnifier(root); break;
                case WorkGlyph.Code: BuildCode(root); break;
                case WorkGlyph.Checklist: BuildChecklist(root); break;
                default: BuildDocument(root); break;
            }
        }

        static void BuildMagnifier(Transform root)
        {
            Material rim = ChoreoShapes.Prop(0.2f, 0.22f, 0.25f);
            Material lens = ChoreoShapes.Prop(0.6f, 0.85f, 1f);
            ChoreoShapes.Disc(root, "Rim", rim, new Vector3(-0.04f, 0.05f, 0.01f), 0.36f, 0.04f);
            ChoreoShapes.Disc(root, "Lens", lens, new Vector3(-0.04f, 0.05f, 0f), 0.3f, 0.05f);
            ChoreoShapes.Block(root, "Handle", rim, new Vector3(0.14f, -0.15f, 0.01f), Quaternion.Euler(0f, 0f, 45f), new Vector3(0.06f, 0.24f, 0.05f));
        }

        static void BuildCode(Transform root)
        {
            ChoreoShapes.Block(root, "Screen", ChoreoShapes.Prop(0.08f, 0.1f, 0.18f), Vector3.zero, new Vector3(0.52f, 0.34f, 0.04f));
            ChoreoShapes.Text(root, "Symbol", "</>", new Vector3(0f, 0f, Front), Quaternion.identity, 0.012f, new Color(0.3f, 1f, 0.5f));
        }

        static void BuildDocument(Transform root)
        {
            ChoreoShapes.Block(root, "Sheet", ChoreoShapes.Prop(0.95f, 0.95f, 0.92f), Vector3.zero, new Vector3(0.32f, 0.42f, 0.02f));
            Material ink = ChoreoShapes.Prop(0.35f, 0.38f, 0.42f);
            for (int row = 0; row < 4; row++)
            {
                ChoreoShapes.Block(root, "Line" + row, ink, new Vector3(0f, 0.13f - row * 0.09f, Front * 0.5f), new Vector3(0.22f, 0.02f, 0.01f));
            }
        }

        static void BuildChecklist(Transform root)
        {
            Material metal = ChoreoShapes.Prop(0.6f, 0.62f, 0.65f);
            ChoreoShapes.Block(root, "Board", ChoreoShapes.Prop(0.45f, 0.3f, 0.15f), Vector3.zero, new Vector3(0.34f, 0.44f, 0.03f));
            ChoreoShapes.Block(root, "Paper", ChoreoShapes.Prop(0.95f, 0.95f, 0.92f), new Vector3(0f, -0.01f, Front * 0.5f), new Vector3(0.28f, 0.36f, 0.01f));
            ChoreoShapes.Block(root, "Clip", metal, new Vector3(0f, 0.22f, 0f), new Vector3(0.12f, 0.05f, 0.04f));
            Material tick = ChoreoShapes.Prop(0.2f, 0.7f, 0.3f);
            for (int row = 0; row < 3; row++)
            {
                float y = 0.1f - row * 0.1f;
                ChoreoShapes.Block(root, "Tick" + row, tick, new Vector3(-0.08f, y, Front * 0.7f), new Vector3(0.05f, 0.05f, 0.01f));
                ChoreoShapes.Block(root, "Entry" + row, metal, new Vector3(0.04f, y, Front * 0.7f), new Vector3(0.12f, 0.02f, 0.01f));
            }
        }

        static void BuildEnvelope(Transform root)
        {
            Material paper = ChoreoShapes.Prop(0.96f, 0.93f, 0.82f);
            Material edge = ChoreoShapes.Prop(0.55f, 0.5f, 0.4f);
            ChoreoShapes.Block(root, "Body", paper, Vector3.zero, new Vector3(0.44f, 0.3f, 0.04f));
            ChoreoShapes.Block(root, "FlapLeft", edge, new Vector3(-0.1f, 0.05f, Front), Quaternion.Euler(0f, 0f, -30f), new Vector3(0.26f, 0.02f, 0.01f));
            ChoreoShapes.Block(root, "FlapRight", edge, new Vector3(0.1f, 0.05f, Front), Quaternion.Euler(0f, 0f, 30f), new Vector3(0.26f, 0.02f, 0.01f));
        }

        static void BuildPadlock(Transform root)
        {
            Material gold = ChoreoShapes.Prop(0.9f, 0.7f, 0.15f);
            Material dark = ChoreoShapes.Prop(0.12f, 0.12f, 0.14f);
            ChoreoShapes.Block(root, "Body", gold, new Vector3(0f, -0.08f, 0f), new Vector3(0.3f, 0.24f, 0.1f));
            ChoreoShapes.Block(root, "ShackleLeft", dark, new Vector3(-0.09f, 0.1f, 0f), new Vector3(0.04f, 0.14f, 0.05f));
            ChoreoShapes.Block(root, "ShackleRight", dark, new Vector3(0.09f, 0.1f, 0f), new Vector3(0.04f, 0.14f, 0.05f));
            ChoreoShapes.Block(root, "ShackleTop", dark, new Vector3(0f, 0.18f, 0f), new Vector3(0.22f, 0.04f, 0.05f));
            ChoreoShapes.Block(root, "Keyhole", dark, new Vector3(0f, -0.08f, -0.055f), new Vector3(0.04f, 0.08f, 0.01f));
        }
    }
}
