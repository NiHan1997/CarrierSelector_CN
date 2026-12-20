using System.Diagnostics;
using System.Globalization;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.RegularExpressions;

namespace CarrierSelector.Avalonia;

public static class LanguageResolver
{
    private static readonly Regex ValidTag = new(@"^[A-Za-z]{2,3}(?:[_-][A-Za-z0-9]{2,8})*$", RegexOptions.Compiled);

    public static string? CanonicalLanguage(string? value)
    {
        if (string.IsNullOrWhiteSpace(value)) return null;
        string text = value.Trim().ToLowerInvariant().Replace('_', '-');
        foreach (string code in Localizer.Supported)
            if (string.Equals(code, text, StringComparison.OrdinalIgnoreCase)) return code;
        return null;
    }

    public static string MapTag(string? tag)
    {
        string text = (tag ?? "").Trim().ToLowerInvariant().Replace('_', '-');
        if (text.StartsWith("ru", StringComparison.Ordinal)) return "ru";
        if (text.StartsWith("zh", StringComparison.Ordinal)) return "zh";
        return "en";
    }

    public static string Resolve(string? saved, string? cli, string? env, IEnumerable<string>? osLanguages)
    {
        string? savedCode = CanonicalLanguage(saved);
        if (savedCode is not null) return savedCode;
        foreach (string? candidate in new[] { cli, env })
        {
            if (string.IsNullOrWhiteSpace(candidate)) continue;
            string text = candidate.Trim();
            if (string.Equals(text, "auto", StringComparison.OrdinalIgnoreCase)) continue;
            return MapTag(text);
        }
        if (osLanguages is not null)
        {
            foreach (string? tag in osLanguages)
            {
                if (string.IsNullOrWhiteSpace(tag)) continue;
                return MapTag(tag);
            }
        }
        return "en";
    }

    public static IReadOnlyList<string> OsLanguages()
    {
        if (OperatingSystem.IsMacOS()) return MacLanguages();
        if (OperatingSystem.IsWindows()) return WindowsLanguages();
        return LinuxEnvironmentLanguages();
    }

    public static IReadOnlyList<string> LinuxEnvironmentLanguages() =>
        LinuxEnvironmentLanguages(Environment.GetEnvironmentVariable);

    internal static IReadOnlyList<string> LinuxEnvironmentLanguages(Func<string, string?> lookup)
    {
        var result = new List<string>();
        string language = lookup("LANGUAGE") ?? "";
        foreach (string raw in language.Split(':', StringSplitOptions.RemoveEmptyEntries))
        {
            string item = StripPosixLocale(raw.Trim());
            if (item.Length == 0 ||
                item.Equals("C", StringComparison.OrdinalIgnoreCase) ||
                item.Equals("POSIX", StringComparison.OrdinalIgnoreCase)) continue;
            if (ValidTag.IsMatch(item))
            {
                result.Add(item);
                break;
            }
        }
        foreach (string name in new[] { "LC_ALL", "LC_MESSAGES", "LANG" })
        {
            string raw = (lookup(name) ?? "").Trim();
            if (raw.Length == 0) continue;
            string tag = StripPosixLocale(raw);
            if (tag.Equals("C", StringComparison.OrdinalIgnoreCase) ||
                tag.Equals("POSIX", StringComparison.OrdinalIgnoreCase)) continue;
            if (ValidTag.IsMatch(tag))
            {
                result.Add(tag);
                break;
            }
        }
        return result;
    }

    private static string StripPosixLocale(string value)
    {
        string tag = value;
        int dot = tag.IndexOf('.');
        if (dot >= 0) tag = tag[..dot];
        int at = tag.IndexOf('@');
        if (at >= 0) tag = tag[..at];
        return tag;
    }

    private static IReadOnlyList<string> MacLanguages()
    {
        try
        {
            var start = new ProcessStartInfo("/usr/bin/defaults")
            {
                UseShellExecute = false,
                RedirectStandardOutput = true,
                RedirectStandardError = true,
                CreateNoWindow = true
            };
            start.ArgumentList.Add("read");
            start.ArgumentList.Add("-g");
            start.ArgumentList.Add("AppleLanguages");
            using var process = Process.Start(start);
            if (process is null) return Array.Empty<string>();
            Task<string> outputTask = process.StandardOutput.ReadToEndAsync();
            Task<string> errorTask = process.StandardError.ReadToEndAsync();
            _ = outputTask.ContinueWith(t => _ = t.Exception, TaskContinuationOptions.OnlyOnFaulted);
            _ = errorTask.ContinueWith(t => _ = t.Exception, TaskContinuationOptions.OnlyOnFaulted);
            if (!process.WaitForExit(400))
            {
                try { if (!process.HasExited) process.Kill(false); } catch (Exception) { }
                return Array.Empty<string>();
            }
            try { process.WaitForExit(); } catch (Exception) { }
            if (!outputTask.Wait(400) || !errorTask.Wait(400)) return Array.Empty<string>();
            if (process.ExitCode != 0) return Array.Empty<string>();
            return Regex.Matches(outputTask.Result, "\"([^\"]+)\"").Select(m => m.Groups[1].Value).ToList();
        }
        catch (Exception)
        {
            return Array.Empty<string>();
        }
    }

    private static IReadOnlyList<string> WindowsLanguages()
    {
        try
        {
            const uint MUI_LANGUAGE_NAME = 0x8;
            uint count = 0;
            uint size = 0;
            GetUserPreferredUILanguages(MUI_LANGUAGE_NAME, out count, null, ref size);
            if (size > 0)
            {
                var buffer = new StringBuilder((int)size);
                if (GetUserPreferredUILanguages(MUI_LANGUAGE_NAME, out count, buffer, ref size))
                {
                    var values = buffer.ToString().Split('\0', StringSplitOptions.RemoveEmptyEntries)
                        .Where(v => !string.IsNullOrWhiteSpace(v)).ToList();
                    if (values.Count > 0) return values;
                }
            }
            ushort lcid = GetUserDefaultUILanguage();
            string? name = null;
            try { name = CultureInfo.GetCultureInfo(lcid).Name; } catch (Exception) { }
            return string.IsNullOrWhiteSpace(name) ? Array.Empty<string>() : new[] { name };
        }
        catch (Exception)
        {
            return Array.Empty<string>();
        }
    }

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern bool GetUserPreferredUILanguages(uint flags, out uint num, StringBuilder? buffer, ref uint size);

    [DllImport("kernel32.dll")]
    private static extern ushort GetUserDefaultUILanguage();
}
