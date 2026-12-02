using UnityEngine;

namespace Factory.Floor
{
    /// <summary>Deterministic, tileable textures generated in code. Pixel builders are pure.</summary>
    public static class ProceduralTextures
    {
        static readonly int[] OctaveCells = { 4, 8, 16, 32, 64 };

        public static float[] CreateHeightField(int size, int seed)
        {
            RequireSize(size);
            var height = new float[size * size];
            float amplitude = 1f;
            float amplitudeSum = 0f;
            for (int octave = 0; octave < OctaveCells.Length; octave++)
            {
                AddOctave(height, size, OctaveCells[octave], seed + octave, amplitude);
                amplitudeSum += amplitude;
                amplitude *= 0.5f;
            }
            for (int i = 0; i < height.Length; i++)
            {
                height[i] /= amplitudeSum;
            }
            return height;
        }

        public static Color32[] CreateConcreteAlbedoPixels(float[] height)
        {
            var pixels = new Color32[height.Length];
            for (int i = 0; i < pixels.Length; i++)
            {
                float grey = 0.62f + (height[i] - 0.5f) * 0.35f;
                pixels[i] = ToColor32(grey, grey * 0.99f, grey * 0.96f);
            }
            return pixels;
        }

        /// <summary>
        /// Tangent-space normals, RGB = xyz, alpha 1 so both the RGB and the DXT5nm unpacking agree.
        /// </summary>
        public static Color32[] CreateNormalPixels(float[] height, int size, float strength)
        {
            var pixels = new Color32[height.Length];
            for (int y = 0; y < size; y++)
            {
                for (int x = 0; x < size; x++)
                {
                    float dx = HeightAt(height, size, x + 1, y) - HeightAt(height, size, x - 1, y);
                    float dy = HeightAt(height, size, x, y + 1) - HeightAt(height, size, x, y - 1);
                    Vector3 normal = new Vector3(-dx * strength, -dy * strength, 1f).normalized;
                    pixels[y * size + x] = ToColor32(normal.x * 0.5f + 0.5f, normal.y * 0.5f + 0.5f, normal.z * 0.5f + 0.5f);
                }
            }
            return pixels;
        }

        /// <summary>Horizontal brushing streaks: every row has its own tone, with fine grain along the row.</summary>
        public static Color32[] CreateBrushedSteelPixels(int size, int seed)
        {
            RequireSize(size);
            var pixels = new Color32[size * size];
            for (int y = 0; y < size; y++)
            {
                float streak = Hash01(y, 7, seed);
                for (int x = 0; x < size; x++)
                {
                    float grain = Hash01(x, y, seed + 1);
                    float grey = 0.60f + streak * 0.12f + grain * 0.05f;
                    pixels[y * size + x] = ToColor32(grey, grey, grey * 1.02f);
                }
            }
            return pixels;
        }

        /// <summary>Dark rubber with a lighter transverse rib at the start of every tile (u runs along the belt).</summary>
        public static Color32[] CreateBeltPixels(int size, int seed)
        {
            RequireSize(size);
            var pixels = new Color32[size * size];
            int ribWidth = Mathf.Max(2, size / 8);
            for (int y = 0; y < size; y++)
            {
                for (int x = 0; x < size; x++)
                {
                    float speckle = Hash01(x, y, seed) * 0.03f;
                    float grey = (x < ribWidth ? 0.20f : 0.09f) + speckle;
                    pixels[y * size + x] = ToColor32(grey, grey, grey);
                }
            }
            return pixels;
        }

        /// <summary>Diagonal yellow and black warning stripes, four stripe pairs per tile edge.</summary>
        public static Color32[] CreateHazardStripePixels(int size)
        {
            RequireSize(size);
            var pixels = new Color32[size * size];
            Color32 yellow = ToColor32(1f, 0.78f, 0.05f);
            Color32 black = ToColor32(0.05f, 0.05f, 0.05f);
            for (int y = 0; y < size; y++)
            {
                for (int x = 0; x < size; x++)
                {
                    bool isYellow = ((x + y) * 4 / size) % 2 == 0;
                    pixels[y * size + x] = isYellow ? yellow : black;
                }
            }
            return pixels;
        }

        public static Texture2D ToTexture(Color32[] pixels, int size, bool linear, string name)
        {
            var texture = new Texture2D(size, size, TextureFormat.RGBA32, true, linear)
            {
                name = name,
                wrapMode = TextureWrapMode.Repeat,
                filterMode = FilterMode.Trilinear,
                anisoLevel = 4
            };
            texture.SetPixels32(pixels);
            texture.Apply(true, false);
            return texture;
        }

        static void AddOctave(float[] height, int size, int cells, int seed, float amplitude)
        {
            for (int y = 0; y < size; y++)
            {
                for (int x = 0; x < size; x++)
                {
                    height[y * size + x] += amplitude * TileableNoise((float)x / size, (float)y / size, cells, seed);
                }
            }
        }

        static float TileableNoise(float u, float v, int cells, int seed)
        {
            float fx = u * cells;
            float fy = v * cells;
            int x0 = Mathf.FloorToInt(fx);
            int y0 = Mathf.FloorToInt(fy);
            float tx = Smooth(fx - x0);
            float ty = Smooth(fy - y0);
            int x1 = (x0 + 1) % cells;
            int y1 = (y0 + 1) % cells;
            x0 %= cells;
            y0 %= cells;
            float top = Mathf.Lerp(Hash01(x0, y0, seed), Hash01(x1, y0, seed), tx);
            float bottom = Mathf.Lerp(Hash01(x0, y1, seed), Hash01(x1, y1, seed), tx);
            return Mathf.Lerp(top, bottom, ty);
        }

        static float Smooth(float t)
        {
            return t * t * (3f - 2f * t);
        }

        static float HeightAt(float[] height, int size, int x, int y)
        {
            int wrappedX = (x % size + size) % size;
            int wrappedY = (y % size + size) % size;
            return height[wrappedY * size + wrappedX];
        }

        static float Hash01(int x, int y, int seed)
        {
            unchecked
            {
                uint n = (uint)(x * 374761393) + (uint)(y * 668265263) + (uint)(seed * 1442695041);
                n = (n ^ (n >> 13)) * 1274126177u;
                n ^= n >> 16;
                return (n & 0xFFFFFFu) / 16777216f;
            }
        }

        static Color32 ToColor32(float r, float g, float b)
        {
            return new Color32(ToByte(r), ToByte(g), ToByte(b), 255);
        }

        static byte ToByte(float value)
        {
            return (byte)Mathf.Clamp(Mathf.RoundToInt(value * 255f), 0, 255);
        }

        static void RequireSize(int size)
        {
            if (size < 4)
            {
                throw new System.ArgumentOutOfRangeException(nameof(size));
            }
        }
    }
}
