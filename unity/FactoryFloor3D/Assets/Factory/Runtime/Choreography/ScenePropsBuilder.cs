using UnityEngine;

namespace Factory.Choreography
{
    /// <summary>The red X that flashes over a refused box.</summary>
    internal sealed class RefuseMarker
    {
        readonly GameObject root;

        RefuseMarker(GameObject root)
        {
            this.root = root;
        }

        public static RefuseMarker Create(Transform parent)
        {
            var root = new GameObject("RefuseMarker");
            root.transform.SetParent(parent, false);
            Material red = ChoreoShapes.Glow(1f, 0.15f, 0.1f);
            ChoreoShapes.Block(root.transform, "StrokeA", red, Vector3.zero, Quaternion.Euler(0f, 0f, 45f), new Vector3(0.1f, 0.8f, 0.05f));
            ChoreoShapes.Block(root.transform, "StrokeB", red, Vector3.zero, Quaternion.Euler(0f, 0f, -45f), new Vector3(0.1f, 0.8f, 0.05f));
            root.SetActive(false);
            return new RefuseMarker(root);
        }

        public void Show(Vector3 position)
        {
            root.transform.position = position;
            root.SetActive(true);
        }

        public void Pulse(float progress)
        {
            root.transform.localScale = Vector3.one * (1f + 0.25f * Mathf.Sin(progress * Mathf.PI * 6f));
        }

        public void Hide()
        {
            root.SetActive(false);
        }
    }

    /// <summary>A pool of flat money quads that fly out of or into the money box.</summary>
    internal sealed class MoneyBurst
    {
        readonly Transform[] quads;

        MoneyBurst(Transform[] quads)
        {
            this.quads = quads;
        }

        public static MoneyBurst Create(Transform parent, string name, Color color)
        {
            var root = new GameObject(name);
            root.transform.SetParent(parent, false);
            Material material = ChoreoShapes.Glow(color.r, color.g, color.b);
            var quads = new Transform[MoneyFlight.Count];
            for (int index = 0; index < quads.Length; index++)
            {
                quads[index] = ChoreoShapes.Block(root.transform, "Note" + index, material, Vector3.zero, new Vector3(0.16f, 0.012f, 0.09f));
                quads[index].gameObject.SetActive(false);
            }
            return new MoneyBurst(quads);
        }

        public void Schedule(Timeline timeline, TimeWindow burst, Vector3 moneyBox, bool outward)
        {
            for (int index = 0; index < quads.Length; index++)
            {
                int note = index;
                TimeWindow flight = MoneyFlight.Schedule(burst, note);
                Vector3 scattered = MoneyFlight.Scatter(moneyBox, note);
                Vector3 from = outward ? moneyBox : scattered;
                Vector3 to = outward ? scattered : moneyBox;
                timeline.Add(flight.Start, flight.Duration, progress => Place(note, from, to, progress));
            }
        }

        void Place(int index, Vector3 from, Vector3 to, float progress)
        {
            Transform quad = quads[index];
            quad.gameObject.SetActive(progress < 1f);
            quad.position = MoneyFlight.Position(from, to, progress);
            quad.rotation = Quaternion.Euler(0f, progress * 540f + index * 40f, 0f);
        }
    }
}
