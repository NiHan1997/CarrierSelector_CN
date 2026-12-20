using System.Globalization;
using System.Text.Json;
using System.Text.RegularExpressions;

namespace CarrierSelector.Avalonia;

public static class Localizer
{
    public static readonly IReadOnlyList<string> Supported = new[] { "en", "ru", "zh" };
    private static readonly Regex Placeholder = new(@"\{([A-Za-z_][A-Za-z0-9_]*)\}", RegexOptions.Compiled);
    private static readonly Dictionary<string, Dictionary<string, JsonElement>> Cache = new(StringComparer.Ordinal);
    private static string _engineRoot = "";
    private static string _language = "en";
    private static readonly HashSet<string> Missing = new(StringComparer.Ordinal);

    public static string Language => _language;
    public static IReadOnlyCollection<string> MissingKeys => Missing;
    public static string SourceNotePrefix => T("backend.source_prefix") + " ";

    public static void Initialize(string engineRoot, string language)
    {
        _engineRoot = engineRoot ?? "";
        Cache.Clear();
        Missing.Clear();
        LoadLocale("en");
        SetLanguage(language);
    }

    public static string SetLanguage(string language)
    {
        string code = LanguageResolver.CanonicalLanguage(language) ?? LanguageResolver.MapTag(language);
        if (!Supported.Contains(code, StringComparer.Ordinal)) code = "en";
        _language = code;
        LoadLocale(code);
        return code;
    }

    private static void LoadLocale(string language)
    {
        if (Cache.ContainsKey(language)) return;
        string path = Path.Combine(_engineRoot, "locales", language + ".json");
        var map = new Dictionary<string, JsonElement>(StringComparer.Ordinal);
        try
        {
            if (File.Exists(path))
            {
                using var doc = JsonDocument.Parse(File.ReadAllText(path));
                if (doc.RootElement.ValueKind == JsonValueKind.Object)
                {
                    foreach (var property in doc.RootElement.EnumerateObject())
                        map[property.Name] = property.Value.Clone();
                }
            }
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or JsonException)
        {
            // Missing/corrupt locale falls back to English below.
        }
        Cache[language] = map;
    }

    public static bool HasKey(string key, string? language = null)
    {
        string code = language ?? _language;
        LoadLocale(code);
        return Cache.TryGetValue(code, out var map) && map.ContainsKey(key);
    }

    public static string T(string key) => Resolve(key, Array.Empty<(string Name, object? Value)>());

    public static string F(string key, params (string Name, object? Value)[] args) => Resolve(key, args);

    public static string FForLanguage(string language, string key, params (string Name, object? Value)[] args)
    {
        if (!TryGetEntry(language, key, out JsonElement value) || value.ValueKind != JsonValueKind.String)
            return "";
        string template = value.GetString() ?? "";
        var values = new Dictionary<string, string>(StringComparer.Ordinal);
        foreach (var arg in args)
            values[arg.Name] = Convert.ToString(arg.Value, CultureInfo.InvariantCulture) ?? "";
        return Placeholder.Replace(template, match =>
            values.TryGetValue(match.Groups[1].Value, out var replacement) ? replacement : match.Value);
    }

    public static string Plural(string key, long count, params (string Name, object? Value)[] args)
    {
        var all = new List<(string Name, object? Value)>(args.Length + 1) { ("count", count) };
        all.AddRange(args);
        return Resolve(key, all);
    }

    private static string Resolve(string key, IReadOnlyList<(string Name, object? Value)> args)
    {
        string language = _language;
        if (!TryGetEntry(language, key, out JsonElement value))
        {
            if (language != "en" && TryGetEntry("en", key, out value))
            {
                // Track fallback use separately from genuinely missing keys.
            }
            else
            {
                Missing.Add(language + ":" + key);
                return key;
            }
        }
        long? count = null;
        foreach (var arg in args)
        {
            if (arg.Name == "count")
            {
                try { count = Convert.ToInt64(arg.Value ?? 0, CultureInfo.InvariantCulture); }
                catch (Exception) { count = 0; }
                break;
            }
        }
        string? template = null;
        if (value.ValueKind == JsonValueKind.Object)
        {
            string category = PluralCategory(language, count ?? 0);
            if (!TryForm(value, category, out template))
            {
                if (!TryForm(value, "other", out template) && language != "en" &&
                    TryGetEntry("en", key, out var enValue) && enValue.ValueKind == JsonValueKind.Object)
                {
                    TryForm(enValue, PluralCategory("en", count ?? 0), out template);
                    if (template is null) TryForm(enValue, "other", out template);
                }
            }
            if (template is null)
            {
                Missing.Add(language + ":" + key);
                return key;
            }
        }
        else if (value.ValueKind == JsonValueKind.String)
        {
            template = value.GetString();
        }
        if (template is null)
        {
            Missing.Add(language + ":" + key);
            return key;
        }
        var values = new Dictionary<string, string>(StringComparer.Ordinal);
        foreach (var arg in args)
            values[arg.Name] = Convert.ToString(arg.Value, CultureInfo.InvariantCulture) ?? "";
        return Placeholder.Replace(template, match =>
            values.TryGetValue(match.Groups[1].Value, out var replacement) ? replacement : match.Value);
    }

    private static bool TryGetEntry(string language, string key, out JsonElement value)
    {
        LoadLocale(language);
        value = default;
        return Cache.TryGetValue(language, out var map) && map.TryGetValue(key, out value);
    }

    private static bool TryForm(JsonElement value, string form, out string? template)
    {
        template = null;
        if (value.ValueKind != JsonValueKind.Object || !value.TryGetProperty(form, out var element) ||
            element.ValueKind != JsonValueKind.String)
            return false;
        template = element.GetString();
        return !string.IsNullOrEmpty(template);
    }

    public static string PluralCategory(string language, long count)
    {
        long n = Math.Abs(count);
        if (language == "ru")
        {
            if (n % 10 == 1 && n % 100 != 11) return "one";
            if (n % 10 >= 2 && n % 10 <= 4 && !(n % 100 >= 12 && n % 100 <= 14)) return "few";
            return "many";
        }
        if (language == "en") return n == 1 ? "one" : "other";
        return "other";
    }
}
