using System;
using Factory.Floor;
using NUnit.Framework;
using UnityEngine;

namespace Factory.Tests.Floor
{
    public sealed class ProceduralTexturesTests
    {
        const int Size = 32;

        [Test]
        public void HeightFieldIsDeterministicAndStaysInsideZeroToOne()
        {
            float[] first = ProceduralTextures.CreateHeightField(Size, 7);
            float[] second = ProceduralTextures.CreateHeightField(Size, 7);

            Assert.AreEqual(Size * Size, first.Length);
            CollectionAssert.AreEqual(first, second);
            foreach (float value in first)
            {
                Assert.GreaterOrEqual(value, 0f);
                Assert.LessOrEqual(value, 1f);
            }
        }

        [Test]
        public void HeightFieldDependsOnTheSeed()
        {
            CollectionAssert.AreNotEqual(ProceduralTextures.CreateHeightField(Size, 1), ProceduralTextures.CreateHeightField(Size, 2));
        }

        [Test]
        public void BuildersRejectATextureSmallerThanFourPixels()
        {
            Assert.Throws<ArgumentOutOfRangeException>(() => ProceduralTextures.CreateHeightField(3, 1));
            Assert.Throws<ArgumentOutOfRangeException>(() => ProceduralTextures.CreateBrushedSteelPixels(2, 1));
            Assert.Throws<ArgumentOutOfRangeException>(() => ProceduralTextures.CreateBeltPixels(0, 1));
            Assert.Throws<ArgumentOutOfRangeException>(() => ProceduralTextures.CreateHazardStripePixels(1));
        }

        [Test]
        public void ConcreteAlbedoOfAFlatFieldIsOpaqueWarmGrey()
        {
            var flat = new float[Size * Size];
            for (int index = 0; index < flat.Length; index++)
            {
                flat[index] = 0.5f;
            }

            Color32[] pixels = ProceduralTextures.CreateConcreteAlbedoPixels(flat);

            Assert.AreEqual(flat.Length, pixels.Length);
            Assert.AreEqual(158, pixels[0].r, 1);
            Assert.AreEqual(255, pixels[0].a);
            Assert.Greater(pixels[0].r, pixels[0].g);
            Assert.Greater(pixels[0].g, pixels[0].b);
        }

        [Test]
        public void NormalOfAFlatFieldPointsStraightUp()
        {
            var flat = new float[Size * Size];

            Color32[] pixels = ProceduralTextures.CreateNormalPixels(flat, Size, 4f);

            Assert.AreEqual(128, pixels[5].r, 1);
            Assert.AreEqual(128, pixels[5].g, 1);
            Assert.AreEqual(255, pixels[5].b);
            Assert.AreEqual(255, pixels[5].a);
        }

        [Test]
        public void NormalLeansAgainstTheSlopeOfTheHeightField()
        {
            const int size = 8;
            var ramp = new float[size * size];
            for (int y = 0; y < size; y++)
            {
                for (int x = 0; x < size; x++)
                {
                    ramp[y * size + x] = x / (float)size;
                }
            }

            Color32[] pixels = ProceduralTextures.CreateNormalPixels(ramp, size, 2f);

            Color32 inner = pixels[3 * size + 3];
            Assert.Less(inner.r, 128, "rising along +X tilts the normal toward -X");
            Assert.AreEqual(128, inner.g, 1);
            Assert.Greater(inner.b, 128);
        }

        [Test]
        public void HazardStripesAreExactlyYellowAndBlack()
        {
            Color32[] pixels = ProceduralTextures.CreateHazardStripePixels(Size);

            var colours = new System.Collections.Generic.HashSet<Color32>(pixels);
            Assert.AreEqual(2, colours.Count);
            Assert.AreEqual(new Color32(255, 199, 13, 255), pixels[0]);
        }

        [Test]
        public void BeltHasALighterRibAtTheStartOfEveryTile()
        {
            Color32[] pixels = ProceduralTextures.CreateBeltPixels(Size, 3);

            Assert.Greater(pixels[0].r, pixels[Size / 2].r);
            Assert.AreEqual(255, pixels[0].a);
        }

        [Test]
        public void BrushedSteelIsDeterministicOpaqueAndBlueTinted()
        {
            Color32[] first = ProceduralTextures.CreateBrushedSteelPixels(Size, 5);
            Color32[] second = ProceduralTextures.CreateBrushedSteelPixels(Size, 5);

            Assert.AreEqual(Size * Size, first.Length);
            CollectionAssert.AreEqual(first, second);
            Assert.GreaterOrEqual(first[10].b, first[10].r);
            Assert.AreEqual(255, first[10].a);
        }

        [Test]
        public void ToTextureWrapsAndKeepsItsNameAndSize()
        {
            Texture2D texture = ProceduralTextures.ToTexture(ProceduralTextures.CreateHazardStripePixels(16), 16, false, "TestHazard");
            try
            {
                Assert.AreEqual("TestHazard", texture.name);
                Assert.AreEqual(16, texture.width);
                Assert.AreEqual(TextureWrapMode.Repeat, texture.wrapMode);
            }
            finally
            {
                UnityEngine.Object.DestroyImmediate(texture);
            }
        }
    }
}
