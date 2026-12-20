using System.Diagnostics;
using System.Reflection;

namespace CarrierSelector.Avalonia;

public static class AppPaths
{
    public const string GithubUrl = "https://github.com/carrierselector/CarrierSelector";

    public static string DataRoot
    {
        get
        {
            string home = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
            if (OperatingSystem.IsMacOS())
                return Path.Combine(home, "Library", "Application Support", "CarrierSelector");
            if (OperatingSystem.IsWindows())
            {
                string? local = Environment.GetEnvironmentVariable("LOCALAPPDATA");
                if (string.IsNullOrWhiteSpace(local))
                    local = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
                if (string.IsNullOrWhiteSpace(local)) local = home;
                return Path.Combine(local!, "CarrierSelector");
            }
            string? xdg = Environment.GetEnvironmentVariable("XDG_DATA_HOME");
            string data = string.IsNullOrWhiteSpace(xdg) ? Path.Combine(home, ".local", "share") : xdg!;
            return Path.Combine(data, "CarrierSelector");
        }
    }

    public static string ResolveEngineRoot(PrototypeArgs args)
    {
        var candidates = new List<string>();
        if (!string.IsNullOrWhiteSpace(args.EngineRoot))
            candidates.Add(Path.GetFullPath(args.EngineRoot));
        var env = Environment.GetEnvironmentVariable("CS_AV_ENGINE_ROOT");
        if (!string.IsNullOrWhiteSpace(env))
            candidates.Add(Path.GetFullPath(env));
        string baseDir = AppContext.BaseDirectory;
        candidates.Add(Path.GetFullPath(Path.Combine(baseDir, "..", "Resources", "engine")));
        candidates.Add(Path.GetFullPath(Path.Combine(baseDir, "engine")));
        candidates.Add(Path.GetFullPath(Path.Combine(Path.GetDirectoryName(Assembly.GetExecutingAssembly().Location) ?? baseDir, "..", "..", "engine")));
        foreach (var candidate in candidates)
        {
            if (File.Exists(Path.Combine(candidate, "bridge", "adapter.py")) &&
                File.Exists(Path.Combine(candidate, "core", "carrier_app.py")))
                return candidate;
        }
        throw new InvalidOperationException("Engine directory not found (adapter.py / carrier_app.py).");
    }

    public static string PythonExecutable(string engineRoot)
    {
        string[] candidates = OperatingSystem.IsWindows()
            ? new[]
            {
                Path.Combine(engineRoot, "python", "python.exe"),
                Path.Combine(engineRoot, "python", "python3.14.exe")
            }
            : new[]
            {
                Path.Combine(engineRoot, "python", "bin", "python3.14"),
                Path.Combine(engineRoot, "python", "bin", "python3")
            };
        foreach (var path in candidates)
            if (File.Exists(path)) return path;
        throw new FileNotFoundException("Bundled Python was not found.", candidates[0]);
    }

    public static void OpenFolder(string path)
    {
        Directory.CreateDirectory(path);
        if (OperatingSystem.IsWindows())
        {
            var start = new ProcessStartInfo
            {
                FileName = "explorer.exe",
                UseShellExecute = false
            };
            start.ArgumentList.Add(path);
            Process.Start(start);
            return;
        }
        OpenWith(OperatingSystem.IsMacOS() ? "/usr/bin/open" : "xdg-open", path);
    }

    public static void OpenUrl(string url)
    {
        if (OperatingSystem.IsWindows())
        {
            Process.Start(new ProcessStartInfo(url) { UseShellExecute = true });
            return;
        }
        OpenWith(OperatingSystem.IsMacOS() ? "/usr/bin/open" : "xdg-open", url);
    }

    private static void OpenWith(string executable, string argument)
    {
        var start = new ProcessStartInfo
        {
            FileName = executable,
            UseShellExecute = false
        };
        start.ArgumentList.Add(argument);
        Process.Start(start);
    }

    public static string AdapterScript(string engineRoot)
    {
        string path = Path.Combine(engineRoot, "bridge", "adapter.py");
        if (!File.Exists(path)) throw new FileNotFoundException("Adapter script was not found.", path);
        return path;
    }

    public static string DeviceFrontPath(string engineRoot, string product)
    {
        if (string.IsNullOrEmpty(product)) return "";
        foreach (char ch in product)
            if (!(char.IsLetterOrDigit(ch) || ch == ',')) return "";
        var path = Path.Combine(engineRoot, "core", "assets", "device-fronts",
            product.Replace(',', '_') + ".png");
        return File.Exists(path) ? path : "";
    }
}
