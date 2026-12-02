using System.Collections.Generic;
using Factory.Core;
using NUnit.Framework;

namespace Factory.Tests.Data
{
    public sealed class MiniJsonTests
    {
        static object Parse(string json)
        {
            Assert.IsTrue(MiniJson.TryParse(TestData.Q(json), out object value), json);
            return value;
        }

        [Test]
        public void ParsesObjectsArraysAndScalarsIntoPlainCollections()
        {
            var root = (Dictionary<string, object>)Parse("{'a':[1,2.5,-3],'b':{'c':true,'d':false,'e':null},'f':'text'}");

            var list = (List<object>)root["a"];
            Assert.AreEqual(new object[] { 1d, 2.5d, -3d }, list.ToArray());
            var inner = (Dictionary<string, object>)root["b"];
            Assert.AreEqual(true, inner["c"]);
            Assert.AreEqual(false, inner["d"]);
            Assert.IsTrue(inner.ContainsKey("e"));
            Assert.IsNull(inner["e"]);
            Assert.AreEqual("text", root["f"]);
        }

        [Test]
        public void ParsesNumbersWithExponentAndSign()
        {
            Assert.AreEqual(-150d, (double)Parse("-1.5e2"), 1e-9);
            Assert.AreEqual(0d, (double)Parse("0"), 1e-9);
            Assert.AreEqual(0.02d, (double)Parse("2E-2"), 1e-9);
        }

        [Test]
        public void ParsesEveryEscapeSequence()
        {
            object value = Parse("\"a\\nb\\t\\\"q\\\\ \\/ \\b\\f\\r \\u0041\"");

            Assert.AreEqual("a\nb\t\"q\\ / \b\f\r A", value);
        }

        [Test]
        public void SkipsWhitespaceAroundTokens()
        {
            var root = (Dictionary<string, object>)Parse(" \t\r\n{ 'a' : [ 1 , 2 ] } \n");

            Assert.AreEqual(2, ((List<object>)root["a"]).Count);
        }

        [Test]
        public void LastDuplicateKeyWins()
        {
            var root = (Dictionary<string, object>)Parse("{'a':1,'a':2}");

            Assert.AreEqual(2d, root["a"]);
        }

        [Test]
        public void ParsesEmptyContainers()
        {
            Assert.AreEqual(0, ((Dictionary<string, object>)Parse("{}")).Count);
            Assert.AreEqual(0, ((List<object>)Parse("[]")).Count);
        }

        [Test]
        public void NullDocumentIsAValidNullValue()
        {
            Assert.IsTrue(MiniJson.TryParse("null", out object value));
            Assert.IsNull(value);
        }

        [Test]
        public void NullOrEmptyTextIsRejected()
        {
            Assert.IsFalse(MiniJson.TryParse(null, out object none));
            Assert.IsNull(none);
            Assert.IsFalse(MiniJson.TryParse(string.Empty, out object empty));
            Assert.IsNull(empty);
        }

        [TestCase("{")]
        [TestCase("[")]
        [TestCase("{'a'}")]
        [TestCase("{'a':}")]
        [TestCase("{'a':1,}")]
        [TestCase("{a:1}")]
        [TestCase("[1,]")]
        [TestCase("[1 2]")]
        [TestCase("{} x")]
        [TestCase("tru")]
        [TestCase("nul")]
        [TestCase("'abc")]
        [TestCase("'a\\qb'")]
        [TestCase("'\\u12'")]
        [TestCase("'\\u12G4'")]
        [TestCase("-")]
        [TestCase("1.2.3")]
        [TestCase("[1e999]")]
        public void RejectsMalformedDocuments(string json)
        {
            Assert.IsFalse(MiniJson.TryParse(TestData.Q(json), out object value), json);
            Assert.IsNull(value);
        }

        [Test]
        public void RejectsRawControlCharacterInsideString()
        {
            Assert.IsFalse(MiniJson.TryParse("\"a\nb\"", out object value));
            Assert.IsNull(value);
        }

        [Test]
        public void RejectsNestingBeyondTheDepthLimitAndAcceptsShallowNesting()
        {
            string shallow = new string('[', 60) + new string(']', 60);
            string deep = new string('[', 100) + new string(']', 100);

            Assert.IsTrue(MiniJson.TryParse(shallow, out object _));
            Assert.IsFalse(MiniJson.TryParse(deep, out object _));
        }

        [Test]
        public void QuoteEscapesQuotesBackslashesAndControlCharacters()
        {
            string quoted = MiniJson.Quote("a\"b\\c\n\r\t\u0001z");

            Assert.AreEqual("\"a\\\"b\\\\c\\n\\r\\t\\u0001z\"", quoted);
        }

        [Test]
        public void QuoteOfNullIsAnEmptyJsonString()
        {
            Assert.AreEqual("\"\"", MiniJson.Quote(null));
        }

        [Test]
        public void QuotedTextParsesBackToTheSameText()
        {
            const string original = "line1\nline2 \"quoted\" \\ \u0007";

            Assert.AreEqual(original, Parse(MiniJson.Quote(original)));
        }

        [Test]
        public void TextIsNullForBlankOrNonStringValues()
        {
            Assert.IsNull(MiniJson.Text(null));
            Assert.IsNull(MiniJson.Text("   "));
            Assert.IsNull(MiniJson.Text(5d));
            Assert.AreEqual(" x ", MiniJson.Text(" x "));
        }

        [Test]
        public void ListIsEmptyForNonListValues()
        {
            Assert.AreEqual(0, MiniJson.List(null).Count);
            Assert.AreEqual(0, MiniJson.List("x").Count);
            Assert.AreEqual(1, MiniJson.List(new List<object> { 1d }).Count);
        }

        [Test]
        public void FieldIsNullForMissingKeysAndNonObjects()
        {
            var map = new Dictionary<string, object> { { "k", "v" } };

            Assert.AreEqual("v", MiniJson.Field(map, "k"));
            Assert.IsNull(MiniJson.Field(map, "missing"));
            Assert.IsNull(MiniJson.Field("text", "k"));
            Assert.IsNull(MiniJson.Field(null, "k"));
        }
    }
}
