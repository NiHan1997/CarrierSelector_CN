using System.Text.Json;
using System.Text.Json.Nodes;
using Avalonia;
using Avalonia.Styling;

namespace CarrierSelector.Avalonia;

public sealed class AppSettings
{
    public const int Schema = 3;
    private string _path = "";
    public string Theme { get; private set; } = "system";
    public bool ExpertMode { get; private set; }
    public string? Language { get; private set; }

    private void ResetDefaults()
    {
        Theme = "system";
        ExpertMode = false;
        Language = null;
    }

    public static AppSettings Load(string dataDir)
    {
        var settings = new AppSettings
        {
            _path = Path.Combine(dataDir, "gui-settings.json")
        };
        try
        {
            if (File.Exists(settings._path))
            {
                using var stream = File.OpenRead(settings._path);
                using var doc = JsonDocument.Parse(stream);
                var root = doc.RootElement;
                if (root.ValueKind != JsonValueKind.Object ||
                    !root.TryGetProperty("settings_schema", out var schema) ||
                    schema.ValueKind != JsonValueKind.Number ||
                    !schema.TryGetInt32(out int schemaVersion) ||
                    (schemaVersion != 2 && schemaVersion != 3) ||
                    !root.TryGetProperty("theme", out var theme) ||
                    theme.ValueKind != JsonValueKind.String ||
                    !root.TryGetProperty("expert_mode", out var expert) ||
                    expert.ValueKind is not (JsonValueKind.True or JsonValueKind.False))
                {
                    settings.ResetDefaults();
                    return settings;
                }
                string? themeValue = theme.GetString();
                if (themeValue is not ("system" or "light" or "dark"))
                {
                    settings.ResetDefaults();
                    return settings;
                }
                string? languageValue = null;
                if (schemaVersion == 3)
                {
                    if (root.TryGetProperty("language", out var language) &&
                        language.ValueKind != JsonValueKind.Null)
                    {
                        if (language.ValueKind != JsonValueKind.String)
                        {
                            settings.ResetDefaults();
                            return settings;
                        }
                        string rawLanguage = (language.GetString() ?? "").Trim();
                        languageValue = rawLanguage.Length == 0 ? null
                            : LanguageResolver.MapTag(rawLanguage);
                    }
                }
                settings.Theme = themeValue;
                settings.ExpertMode = expert.GetBoolean();
                settings.Language = languageValue;
            }
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or JsonException)
        {
            settings.ResetDefaults();
        }
        return settings;
    }

    public void SaveTheme(string theme)
    {
        if (theme is not ("system" or "light" or "dark")) return;
        Theme = theme;
        Save();
    }

    public void SaveExpertMode(bool enabled)
    {
        ExpertMode = enabled;
        Save();
    }

    public void SaveLanguage(string? language)
    {
        if (language is not (null or "en" or "ru")) return;
        Language = language;
        Save();
    }

    private void Save()
    {
        JsonObject root = new();
        try
        {
            if (File.Exists(_path))
            {
                using var stream = File.OpenRead(_path);
                var node = JsonNode.Parse(stream);
                if (node is JsonObject obj) root = obj;
            }
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or JsonException)
        {
            root = new JsonObject();
        }
        root["settings_schema"] = Schema;
        root["theme"] = Theme;
        root["expert_mode"] = ExpertMode;
        root["language"] = Language;
        root.Remove("preset_mode");
        try
        {
            Directory.CreateDirectory(Path.GetDirectoryName(_path)!);
            string temp = _path + ".tmp-" + Environment.ProcessId;
            File.WriteAllText(temp, root.ToJsonString(new JsonSerializerOptions { WriteIndented = true }));
            File.Move(temp, _path, true);
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
        {
            // Application settings are best-effort; never block the UI.
        }
    }

    public void ApplyTheme()
    {
        if (Application.Current is null) return;
        Application.Current.RequestedThemeVariant = Theme switch
        {
            "light" => ThemeVariant.Light,
            "dark" => ThemeVariant.Dark,
            _ => ThemeVariant.Default
        };
    }
}
