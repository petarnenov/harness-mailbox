using UnityEngine;

namespace Factory.Floor
{
    /// <summary>Scrolls the belt texture along +X. Advance() is public so time can be driven explicitly.</summary>
    public sealed class BeltScroller : MonoBehaviour
    {
        const string BaseMapProperty = "_BaseMap";

        [SerializeField] float speed = 0.35f;
        [SerializeField] float timeScale = 1f;

        Material beltMaterial;
        float tilesPerMetre = 2f;

        /// <summary>Belt speed in metres per second.</summary>
        public float Speed
        {
            get => speed;
            set => speed = value;
        }

        /// <summary>Multiplier of the playback speed; 0 stops the belt.</summary>
        public float TimeScale
        {
            get => timeScale;
            set => timeScale = Mathf.Max(0f, value);
        }

        /// <summary>Texture offset along U, always in [0, 1).</summary>
        public float OffsetU { get; private set; }

        public void Configure(Material material, float textureTilesPerMetre)
        {
            beltMaterial = material;
            tilesPerMetre = textureTilesPerMetre;
            ApplyOffset();
        }

        /// <summary>The new offset after moving the surface +X for deltaSeconds.</summary>
        public static float NextOffset(float offsetU, float metresPerSecond, float playbackScale, float textureTilesPerMetre, float deltaSeconds)
        {
            float next = offsetU - metresPerSecond * playbackScale * textureTilesPerMetre * deltaSeconds;
            return Mathf.Repeat(next, 1f);
        }

        public void Advance(float deltaSeconds)
        {
            OffsetU = NextOffset(OffsetU, speed, timeScale, tilesPerMetre, deltaSeconds);
            ApplyOffset();
        }

        void Update()
        {
            Advance(Time.deltaTime);
        }

        void ApplyOffset()
        {
            if (beltMaterial != null)
            {
                beltMaterial.SetTextureOffset(BaseMapProperty, new Vector2(OffsetU, 0f));
            }
        }
    }
}
