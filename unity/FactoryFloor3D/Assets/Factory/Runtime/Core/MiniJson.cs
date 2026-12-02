using System.Collections.Generic;
using System.Globalization;
using System.Text;

namespace Factory.Core
{
    /// <summary>
    /// Small strict JSON reader. Objects become Dictionary&lt;string, object&gt;, arrays List&lt;object&gt;,
    /// numbers double, JSON null C# null. JsonUtility cannot represent null objects, hence this parser.
    /// </summary>
    public static class MiniJson
    {
        private const int MaxDepth = 64;

        public static bool TryParse(string json, out object value)
        {
            value = null;
            if (string.IsNullOrEmpty(json)) return false;
            if (new Reader(json).TryReadDocument(out value)) return true;
            value = null;
            return false;
        }

        public static string Quote(string text)
        {
            var builder = new StringBuilder(text == null ? 2 : text.Length + 2);
            builder.Append('"');
            foreach (char c in text ?? string.Empty) AppendEscaped(builder, c);
            return builder.Append('"').ToString();
        }

        /// <summary>Non-blank string or null (mirrors factoryText).</summary>
        public static string Text(object value)
        {
            return value is string text && text.Trim().Length > 0 ? text : null;
        }

        public static IReadOnlyList<object> List(object value)
        {
            return value as List<object> ?? new List<object>();
        }

        public static object Field(object value, string key)
        {
            return value is Dictionary<string, object> map && map.TryGetValue(key, out object found) ? found : null;
        }

        private static void AppendEscaped(StringBuilder builder, char c)
        {
            switch (c)
            {
                case '"': builder.Append("\\\""); break;
                case '\\': builder.Append("\\\\"); break;
                case '\n': builder.Append("\\n"); break;
                case '\r': builder.Append("\\r"); break;
                case '\t': builder.Append("\\t"); break;
                default:
                    if (c < 0x20) builder.Append("\\u").Append(((int)c).ToString("x4", CultureInfo.InvariantCulture));
                    else builder.Append(c);
                    break;
            }
        }

        private sealed class Reader
        {
            private readonly string text;
            private int position;

            public Reader(string text)
            {
                this.text = text;
            }

            public bool TryReadDocument(out object value)
            {
                SkipWhitespace();
                if (!TryReadValue(0, out value)) return false;
                SkipWhitespace();
                return position == text.Length;
            }

            private bool TryReadValue(int depth, out object value)
            {
                value = null;
                if (depth > MaxDepth || position >= text.Length) return false;
                char c = text[position];
                if (c == '{') return TryReadObject(depth, out value);
                if (c == '[') return TryReadArray(depth, out value);
                if (c == '"') return TryReadStringValue(out value);
                if (c == '-' || (c >= '0' && c <= '9')) return TryReadNumber(out value);
                return TryReadLiteral(out value);
            }

            private bool TryReadLiteral(out object value)
            {
                value = null;
                if (Consume("true")) { value = true; return true; }
                if (Consume("false")) { value = false; return true; }
                return Consume("null");
            }

            private bool TryReadNumber(out object value)
            {
                value = null;
                int start = position;
                while (position < text.Length && IsNumberChar(text[position])) position++;
                string token = text.Substring(start, position - start);
                bool parsed = double.TryParse(token, NumberStyles.Float, CultureInfo.InvariantCulture, out double number);
                if (!parsed || double.IsNaN(number) || double.IsInfinity(number)) return false;
                value = number;
                return true;
            }

            private bool TryReadStringValue(out object value)
            {
                value = null;
                if (!TryReadString(out string result)) return false;
                value = result;
                return true;
            }

            private bool TryReadString(out string result)
            {
                result = null;
                position++;
                var builder = new StringBuilder();
                while (position < text.Length)
                {
                    char c = text[position++];
                    if (c == '"') { result = builder.ToString(); return true; }
                    if (c < 0x20) return false;
                    if (c != '\\') { builder.Append(c); continue; }
                    if (!TryReadEscape(builder)) return false;
                }
                return false;
            }

            private bool TryReadEscape(StringBuilder builder)
            {
                if (position >= text.Length) return false;
                char c = text[position++];
                switch (c)
                {
                    case '"': builder.Append('"'); return true;
                    case '\\': builder.Append('\\'); return true;
                    case '/': builder.Append('/'); return true;
                    case 'b': builder.Append('\b'); return true;
                    case 'f': builder.Append('\f'); return true;
                    case 'n': builder.Append('\n'); return true;
                    case 'r': builder.Append('\r'); return true;
                    case 't': builder.Append('\t'); return true;
                    case 'u': return TryReadUnicode(builder);
                    default: return false;
                }
            }

            private bool TryReadUnicode(StringBuilder builder)
            {
                if (position + 4 > text.Length) return false;
                string hex = text.Substring(position, 4);
                bool parsed = int.TryParse(hex, NumberStyles.AllowHexSpecifier, CultureInfo.InvariantCulture, out int code);
                if (!parsed) return false;
                position += 4;
                builder.Append((char)code);
                return true;
            }

            private bool TryReadArray(int depth, out object value)
            {
                value = null;
                var list = new List<object>();
                position++;
                SkipWhitespace();
                if (Consume("]")) { value = list; return true; }
                while (true)
                {
                    SkipWhitespace();
                    if (!TryReadValue(depth + 1, out object item)) return false;
                    list.Add(item);
                    SkipWhitespace();
                    if (Consume("]")) { value = list; return true; }
                    if (!Consume(",")) return false;
                }
            }

            private bool TryReadObject(int depth, out object value)
            {
                value = null;
                var map = new Dictionary<string, object>();
                position++;
                SkipWhitespace();
                if (Consume("}")) { value = map; return true; }
                while (true)
                {
                    if (!TryReadMember(depth, map)) return false;
                    SkipWhitespace();
                    if (Consume("}")) { value = map; return true; }
                    if (!Consume(",")) return false;
                }
            }

            private bool TryReadMember(int depth, Dictionary<string, object> map)
            {
                SkipWhitespace();
                if (position >= text.Length || text[position] != '"') return false;
                if (!TryReadString(out string key)) return false;
                SkipWhitespace();
                if (!Consume(":")) return false;
                SkipWhitespace();
                if (!TryReadValue(depth + 1, out object member)) return false;
                map[key] = member;
                return true;
            }

            private bool Consume(string token)
            {
                if (string.CompareOrdinal(text, position, token, 0, token.Length) != 0) return false;
                position += token.Length;
                return true;
            }

            private void SkipWhitespace()
            {
                while (position < text.Length && (text[position] == ' ' || text[position] == '\t' || text[position] == '\n' || text[position] == '\r')) position++;
            }

            private static bool IsNumberChar(char c)
            {
                return (c >= '0' && c <= '9') || c == '-' || c == '+' || c == '.' || c == 'e' || c == 'E';
            }
        }
    }
}
