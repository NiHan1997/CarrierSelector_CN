using System.ComponentModel;
using System.Diagnostics;
using System.Net;
using System.Net.Http;
using System.Runtime.InteropServices;
using System.Security.Cryptography.X509Certificates;
using System.Text;
using System.Text.Json;
using Avalonia.Controls;
using Avalonia.Platform.Storage;

namespace CarrierSelector.Avalonia;

public static class AmdsCodes
{
    public const string Ready = "ready";
    public const string ServiceStopped = "service_stopped";
    public const string Missing = "missing";
    public const string ReadyNoDevice = "ready_no_device";
    public const string UnsupportedPlatform = "unsupported_platform";

    public const string DownloadFailed = "amds_download_failed";
    public const string DownloadTimeout = "amds_download_timeout";
    public const string DownloadCancelled = "amds_download_cancelled";
    public const string OperationCancelled = "amds_operation_cancelled";
    public const string SignatureInvalid = "amds_signature_invalid";
    public const string ExtractFailed = "amds_extract_failed";
    public const string MsiMissing = "amds_msi_missing";
    public const string UacCancelled = "amds_uac_cancelled";
    public const string InstallRebootRequired = "amds_install_reboot_required";
    public const string InstallFailed = "amds_install_failed";
    public const string InstallTimeout = "amds_install_timeout";
    public const string InstallCancelled = "amds_install_cancelled";
}

public sealed class AmdsProbeResult
{
    public string Status { get; init; } = AmdsCodes.UnsupportedPlatform;
    public string Detail { get; init; } = "";
    public bool ServiceInstalled { get; init; }
    public bool ServiceRunning { get; init; }
}

public sealed class AmdsLogEntry
{
    public string Key { get; }
    public (string Name, object? Value)[] Args { get; }
    public AmdsLogEntry(string key, params (string Name, object? Value)[] args)
    {
        Key = key;
        Args = args ?? Array.Empty<(string, object?)>();
    }
    public string Format() => Args.Length == 0 ? Localizer.T(Key) : Localizer.F(Key, Args);
}

public sealed class AmdsProgress
{
    public string Phase { get; init; } = "";
    public long Done { get; init; }
    public long Total { get; init; }
}

public sealed class AmdsProcessResult
{
    public int ExitCode { get; init; } = -1;
    public bool Canceled { get; init; }
    public bool TimedOut { get; init; }
    public string Detail { get; init; } = "";
    public int? ProcessId { get; init; }
    public long? ProcessStartTicksUtc { get; init; }
}

public sealed class AmdsOperationResult
{
    public bool Success { get; init; }
    public bool RebootRequired { get; init; }
    public string ErrorCode { get; init; } = "";
    public string Detail { get; init; } = "";
    public int ExitCode { get; init; }
    public string LogTail { get; init; } = "";
}

public interface IAmdsEnvironment
{
    string SourceUrl { get; }
    Task<AmdsProbeResult> ProbeAsync(int usbDeviceCount, CancellationToken ct = default);
    Task DownloadInstallerAsync(string destinationPath, IProgress<AmdsProgress>? progress, CancellationToken ct);
    Task<bool> VerifyAppleSignatureAsync(string filePath, CancellationToken ct = default);
    Task<AmdsProcessResult> ExtractInstallerAsync(string exePath, string destinationDir, CancellationToken ct = default);
    Task<AmdsProcessResult> RunMsiInstallAsync(string msiPath, string logPath, CancellationToken ct = default);
    Task<string?> PickInstallerAsync(Window owner);
}

public static class AmdsConstants
{
    public const string SourceUrl = "https://www.apple.com/itunes/download/win64";
}

public sealed class WindowsAmdsEnvironment : IAmdsEnvironment
{
    private const string ServiceName = "Apple Mobile Device Service";
    private const uint SC_MANAGER_CONNECT = 0x0001;
    private const uint SERVICE_QUERY_STATUS = 0x0004;
    private const uint SERVICE_STOPPED = 1;
    private const uint SERVICE_RUNNING = 4;
    private const uint SC_STATUS_PROCESS_INFO = 0;
    private static readonly Guid WinTrustActionGenericVerifyV2 =
        new("00AAC56B-CD44-11d0-8CC2-00C04FC295EE");

    public string SourceUrl => AmdsConstants.SourceUrl;

    public Task<AmdsProbeResult> ProbeAsync(int usbDeviceCount, CancellationToken ct = default)
    {
        if (!OperatingSystem.IsWindows())
            return Task.FromResult(new AmdsProbeResult { Status = AmdsCodes.UnsupportedPlatform });
        try
        {
            IntPtr scm = OpenSCManager(null, null, SC_MANAGER_CONNECT);
            if (scm == IntPtr.Zero)
                return Task.FromResult(new AmdsProbeResult { Status = AmdsCodes.Missing, Detail = "OpenSCManager failed" });
            try
            {
                IntPtr service = OpenService(scm, ServiceName, SERVICE_QUERY_STATUS);
                if (service == IntPtr.Zero)
                    return Task.FromResult(new AmdsProbeResult { Status = AmdsCodes.Missing, Detail = "Service not found" });
                try
                {
                    var status = new SERVICE_STATUS_PROCESS();
                    uint size = (uint)Marshal.SizeOf<SERVICE_STATUS_PROCESS>();
                    if (!QueryServiceStatusEx(service, SC_STATUS_PROCESS_INFO, ref status, size, out _))
                        return Task.FromResult(new AmdsProbeResult { Status = AmdsCodes.Missing, Detail = "QueryServiceStatusEx failed" });
                    bool running = status.dwCurrentState == SERVICE_RUNNING;
                    bool stopped = status.dwCurrentState == SERVICE_STOPPED;
                    string code = running
                        ? (usbDeviceCount > 0 ? AmdsCodes.Ready : AmdsCodes.ReadyNoDevice)
                        : (stopped ? AmdsCodes.ServiceStopped : AmdsCodes.ServiceStopped);
                    return Task.FromResult(new AmdsProbeResult
                    {
                        Status = code,
                        ServiceInstalled = true,
                        ServiceRunning = running,
                        Detail = $"service state={status.dwCurrentState}"
                    });
                }
                finally { CloseServiceHandle(service); }
            }
            finally { CloseServiceHandle(scm); }
        }
        catch (Exception ex)
        {
            return Task.FromResult(new AmdsProbeResult { Status = AmdsCodes.Missing, Detail = ex.Message });
        }
    }

    internal static readonly TimeSpan DownloadHeaderTimeout = TimeSpan.FromSeconds(30);
    internal static readonly TimeSpan DownloadReadTimeout = TimeSpan.FromSeconds(30);
    internal static readonly TimeSpan ExtractTimeout = TimeSpan.FromMinutes(2);
    internal static readonly TimeSpan MsiInstallTimeout = TimeSpan.FromMinutes(10);

    public async Task DownloadInstallerAsync(string destinationPath, IProgress<AmdsProgress>? progress,
        CancellationToken ct)
    {
        Directory.CreateDirectory(Path.GetDirectoryName(destinationPath)!);
        using var handler = new HttpClientHandler { AllowAutoRedirect = false };
        using var client = new HttpClient(handler) { Timeout = Timeout.InfiniteTimeSpan };
        client.DefaultRequestHeaders.UserAgent.ParseAdd("CarrierSelector/7.1.1");
        Uri current = new(SourceUrl);
        using var response = await GetWithHttpsRedirectsAsync(client, current, ct).ConfigureAwait(false);
        response.EnsureSuccessStatusCode();
        long total = response.Content.Headers.ContentLength ?? 0;
        await using var input = await WithDownloadTimeoutAsync(
            token => response.Content.ReadAsStreamAsync(token),
            DownloadHeaderTimeout, "AMDS download stream did not open in time.", ct).ConfigureAwait(false);
        await using var output = new FileStream(destinationPath, FileMode.CreateNew, FileAccess.Write, FileShare.None,
            81920, useAsync: true);
        await CopyResponseWithTimeoutAsync(input, output, progress, total, DownloadReadTimeout, ct)
            .ConfigureAwait(false);
    }

    internal static async Task CopyResponseWithTimeoutAsync(Stream input, Stream output,
        IProgress<AmdsProgress>? progress, long total, TimeSpan readTimeout, CancellationToken ct)
    {
        var buffer = new byte[81920];
        long done = 0;
        long lastReport = 0;
        while (true)
        {
            ct.ThrowIfCancellationRequested();
            int read;
            using (var readCts = CancellationTokenSource.CreateLinkedTokenSource(ct))
            {
                if (readTimeout > TimeSpan.Zero) readCts.CancelAfter(readTimeout);
                try
                {
                    read = await input.ReadAsync(buffer, readCts.Token).ConfigureAwait(false);
                }
                catch (OperationCanceledException) when (!ct.IsCancellationRequested)
                {
                    throw new TimeoutException("AMDS download stalled: no data received in time.");
                }
            }
            if (read <= 0) break;
            await output.WriteAsync(buffer.AsMemory(0, read), ct).ConfigureAwait(false);
            done += read;
            if (done - lastReport >= 262144 || done == total)
            {
                progress?.Report(new AmdsProgress { Phase = "downloading", Done = done, Total = total });
                lastReport = done;
            }
        }
        progress?.Report(new AmdsProgress { Phase = "downloading", Done = done, Total = total });
    }

    internal static async Task<T> WithDownloadTimeoutAsync<T>(Func<CancellationToken, Task<T>> operation,
        TimeSpan timeout, string message, CancellationToken ct)
    {
        if (timeout <= TimeSpan.Zero) return await operation(ct).ConfigureAwait(false);
        using var timeoutCts = CancellationTokenSource.CreateLinkedTokenSource(ct);
        timeoutCts.CancelAfter(timeout);
        try
        {
            return await operation(timeoutCts.Token).ConfigureAwait(false);
        }
        catch (OperationCanceledException) when (!ct.IsCancellationRequested && timeoutCts.IsCancellationRequested)
        {
            throw new TimeoutException(message);
        }
    }

    private static async Task<HttpResponseMessage> GetWithHttpsRedirectsAsync(HttpClient client, Uri start,
        CancellationToken ct)
    {
        Uri current = start;
        for (int redirect = 0; redirect <= 10; redirect++)
        {
            if (current.Scheme != Uri.UriSchemeHttps)
                throw new HttpRequestException("Only HTTPS downloads are allowed.");
            using var request = new HttpRequestMessage(HttpMethod.Get, current);
            var response = await WithDownloadTimeoutAsync(
                token => client.SendAsync(request, HttpCompletionOption.ResponseHeadersRead, token),
                DownloadHeaderTimeout, "AMDS download server did not respond in time.", ct).ConfigureAwait(false);
            if ((int)response.StatusCode is 301 or 302 or 303 or 307 or 308 &&
                response.Headers.Location is not null)
            {
                var next = response.Headers.Location.IsAbsoluteUri
                    ? response.Headers.Location
                    : new Uri(current, response.Headers.Location);
                response.Dispose();
                if (next.Scheme != Uri.UriSchemeHttps)
                    throw new HttpRequestException("Redirect to non-HTTPS URL is blocked.");
                current = next;
                continue;
            }
            return response;
        }
        throw new HttpRequestException("Too many redirects.");
    }

    public Task<bool> VerifyAppleSignatureAsync(string filePath, CancellationToken ct = default)
    {
        if (!OperatingSystem.IsWindows())
            return Task.FromResult(false);
        return Task.Run(() =>
        {
            ct.ThrowIfCancellationRequested();
            try
            {
                if (!File.Exists(filePath)) return false;
                if (!WinVerifyTrustFile(filePath)) return false;
#pragma warning disable SYSLIB0057
                using var certificate = new X509Certificate2(X509Certificate.CreateFromSignedFile(filePath));
#pragma warning restore SYSLIB0057
                return IsApplePublisherSubject(certificate.Subject);
            }
            catch (Exception)
            {
                return false;
            }
        }, ct);
    }

    internal static bool IsApplePublisherSubject(string? subject)
    {
        if (string.IsNullOrWhiteSpace(subject)) return false;
        bool hasCommonName = false;
        bool hasOrganization = false;
        int index = 0;
        while (index < subject.Length)
        {
            int start = index;
            bool quoted = false;
            bool escaped = false;
            while (index < subject.Length)
            {
                char ch = subject[index];
                if (escaped) { escaped = false; index++; continue; }
                if (ch == '\\') { escaped = true; index++; continue; }
                if (ch == '"') { quoted = !quoted; index++; continue; }
                if (ch == ',' && !quoted) break;
                index++;
            }
            string part = subject[start..index].Trim();
            if (index < subject.Length && subject[index] == ',') index++;
            if (part.Length == 0) continue;
            int equals = part.IndexOf('=');
            if (equals <= 0) continue;
            string attribute = part[..equals].Trim();
            string value = part[(equals + 1)..].Trim();
            if (value.Length >= 2 && value[0] == '"' && value[^1] == '"')
                value = value[1..^1].Replace("\\\"", "\"").Replace("\\\\", "\\");
            bool isCommonName = attribute.Equals("CN", StringComparison.OrdinalIgnoreCase) ||
                                attribute.Equals("2.5.4.3", StringComparison.Ordinal);
            bool isOrganization = attribute.Equals("O", StringComparison.OrdinalIgnoreCase) ||
                                  attribute.Equals("2.5.4.10", StringComparison.Ordinal);
            if (isCommonName)
            {
                if (!value.Equals("Apple Inc.", StringComparison.OrdinalIgnoreCase)) return false;
                hasCommonName = true;
            }
            else if (isOrganization)
            {
                if (!value.Equals("Apple Inc.", StringComparison.OrdinalIgnoreCase)) return false;
                hasOrganization = true;
            }
        }
        return hasCommonName && hasOrganization;
    }

    private static bool WinVerifyTrustFile(string filePath)
    {
        IntPtr fileInfoPtr = IntPtr.Zero;
        var data = new WinTrustData();
        try
        {
            var fileInfo = new WinTrustFileInfo
            {
                cbStruct = (uint)Marshal.SizeOf<WinTrustFileInfo>(),
                FilePath = filePath,
                hFile = IntPtr.Zero,
                pgKnownSubject = IntPtr.Zero
            };
            fileInfoPtr = Marshal.AllocHGlobal(Marshal.SizeOf<WinTrustFileInfo>());
            Marshal.StructureToPtr(fileInfo, fileInfoPtr, false);
            data.cbStruct = (uint)Marshal.SizeOf<WinTrustData>();
            data.dwUIChoice = 2; // WTD_UI_NONE
            // WTD_REVOKE_NONE: intentionally offline-safe; Authenticode chain and
            // the Apple Inc. publisher check still run, but CRL/OCSP is not fetched.
            data.fdwRevocationChecks = 0;
            data.dwUnionChoice = 1; // WTD_CHOICE_FILE
            data.pFile = fileInfoPtr;
            data.dwStateAction = 1; // WTD_STATEACTION_VERIFY
            data.dwProvFlags = 0;
            Guid action = WinTrustActionGenericVerifyV2;
            uint result = WinVerifyTrust(IntPtr.Zero, ref action, ref data);
            return result == 0;
        }
        finally
        {
            try
            {
                data.dwStateAction = 2; // WTD_STATEACTION_CLOSE
                Guid action = WinTrustActionGenericVerifyV2;
                WinVerifyTrust(IntPtr.Zero, ref action, ref data);
            }
            catch (Exception) { }
            if (fileInfoPtr != IntPtr.Zero) Marshal.FreeHGlobal(fileInfoPtr);
        }
    }

    public static string BuildMsiArguments(string msiPath, string logPath) =>
        $"/i {QuoteArgument(msiPath)} /qn /norestart /l*v {QuoteArgument(logPath)}";

    public static string QuoteArgument(string value)
    {
        if (string.IsNullOrEmpty(value)) return "\"\"";
        var builder = new StringBuilder();
        builder.Append('"');
        int backslashes = 0;
        foreach (char ch in value)
        {
            if (ch == '\\') { backslashes++; continue; }
            if (ch == '"')
            {
                builder.Append('\\', backslashes * 2 + 1);
                builder.Append('"');
                backslashes = 0;
                continue;
            }
            if (backslashes > 0) { builder.Append('\\', backslashes); backslashes = 0; }
            builder.Append(ch);
        }
        if (backslashes > 0) builder.Append('\\', backslashes * 2);
        builder.Append('"');
        return builder.ToString();
    }

    public async Task<AmdsProcessResult> ExtractInstallerAsync(string exePath, string destinationDir,
        CancellationToken ct = default)
    {
        try
        {
            Directory.CreateDirectory(destinationDir);
            var start = new ProcessStartInfo(exePath)
            {
                UseShellExecute = false,
                CreateNoWindow = true,
                WorkingDirectory = Path.GetDirectoryName(exePath) ?? destinationDir
            };
            start.ArgumentList.Add("/extract");
            start.ArgumentList.Add(destinationDir);
            using var process = Process.Start(start);
            if (process is null)
                return new AmdsProcessResult { ExitCode = -1, Detail = "" };
            using var waitCts = CancellationTokenSource.CreateLinkedTokenSource(ct);
            waitCts.CancelAfter(ExtractTimeout);
            try
            {
                await process.WaitForExitAsync(waitCts.Token).ConfigureAwait(false);
            }
            catch (OperationCanceledException)
            {
                try { if (!process.HasExited) process.Kill(entireProcessTree: true); } catch (Exception) { }
                try
                {
                    await process.WaitForExitAsync(CancellationToken.None)
                        .WaitAsync(TimeSpan.FromSeconds(5)).ConfigureAwait(false);
                }
                catch (Exception) { }
                if (!ct.IsCancellationRequested)
                    return new AmdsProcessResult
                    {
                        ExitCode = -1,
                        TimedOut = true,
                        Detail = "AMDS extraction timed out after 2 minutes."
                    };
                throw;
            }
            return new AmdsProcessResult { ExitCode = process.ExitCode };
        }
        catch (OperationCanceledException) { throw; }
        catch (Exception ex)
        {
            return new AmdsProcessResult { ExitCode = -1, Detail = ex.Message };
        }
    }

    public async Task<AmdsProcessResult> RunMsiInstallAsync(string msiPath, string logPath,
        CancellationToken ct = default)
    {
        try
        {
            ct.ThrowIfCancellationRequested();
            string system = Environment.GetFolderPath(Environment.SpecialFolder.System);
            string msiexec = string.IsNullOrEmpty(system) ? "msiexec.exe" : Path.Combine(system, "msiexec.exe");
            var start = new ProcessStartInfo(msiexec)
            {
                UseShellExecute = true,
                Verb = "runas",
                Arguments = BuildMsiArguments(msiPath, logPath)
            };
            using var process = Process.Start(start);
            if (process is null)
                return new AmdsProcessResult { ExitCode = -1, Detail = "" };
            int? pid = null;
            long? startTicksUtc = null;
            try { pid = process.Id; } catch (Exception) { }
            try { startTicksUtc = process.StartTime.ToUniversalTime().Ticks; } catch (Exception) { }
            // Never kill an elevated msiexec mid-transaction: on timeout/cancel stop
            // waiting and report honestly that Windows Installer may still be running.
            Task exitTask = process.WaitForExitAsync(CancellationToken.None);
            Task timeoutTask = Task.Delay(MsiInstallTimeout);
            Task cancelTask = Task.Delay(Timeout.InfiniteTimeSpan, ct);
            Task completed = await Task.WhenAny(exitTask, timeoutTask, cancelTask).ConfigureAwait(false);
            if (ReferenceEquals(completed, exitTask))
                return new AmdsProcessResult { ExitCode = process.ExitCode, ProcessId = pid, ProcessStartTicksUtc = startTicksUtc };
            if (ReferenceEquals(completed, cancelTask))
                return new AmdsProcessResult
                {
                    ExitCode = -1,
                    Canceled = true,
                    Detail = "msiexec installation was canceled while running; the elevated installer may still be running.",
                    ProcessId = pid,
                    ProcessStartTicksUtc = startTicksUtc
                };
            return new AmdsProcessResult
            {
                ExitCode = -1,
                TimedOut = true,
                Detail = "msiexec installation did not finish within 10 minutes; the elevated installer may still be running.",
                ProcessId = pid,
                ProcessStartTicksUtc = startTicksUtc
            };
        }
        catch (Win32Exception ex) when (ex.NativeErrorCode == 1223)
        {
            return new AmdsProcessResult { ExitCode = 1602, Canceled = true, Detail = "" };
        }
        catch (OperationCanceledException) { throw; }
        catch (Exception ex)
        {
            return new AmdsProcessResult { ExitCode = -1, Detail = ex.Message };
        }
    }

    public async Task<string?> PickInstallerAsync(Window owner)
    {
        var files = await owner.StorageProvider.OpenFilePickerAsync(new FilePickerOpenOptions
        {
            Title = Localizer.T("amds.pick_title"),
            AllowMultiple = false,
            FileTypeFilter = new[]
            {
                new FilePickerFileType("iTunes64Setup.exe / AppleMobileDeviceSupport64.msi")
                {
                    Patterns = new[] { "*.exe", "*.msi" }
                }
            }
        }).ConfigureAwait(true);
        return files.Count > 0 ? files[0].TryGetLocalPath() : null;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct SERVICE_STATUS_PROCESS
    {
        public uint dwServiceType;
        public uint dwCurrentState;
        public uint dwControlsAccepted;
        public uint dwWin32ExitCode;
        public uint dwServiceSpecificExitCode;
        public uint dwCheckPoint;
        public uint dwWaitHint;
        public uint dwProcessId;
        public uint dwServiceFlags;
    }

    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    private struct WinTrustFileInfo
    {
        public uint cbStruct;
        [MarshalAs(UnmanagedType.LPWStr)] public string FilePath;
        public IntPtr hFile;
        public IntPtr pgKnownSubject;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct WinTrustData
    {
        public uint cbStruct;
        public IntPtr pPolicyCallbackData;
        public IntPtr pSIPClientData;
        public uint dwUIChoice;
        public uint fdwRevocationChecks;
        public uint dwUnionChoice;
        public IntPtr pFile;
        public uint dwStateAction;
        public IntPtr hWVTStateData;
        public IntPtr pwszURLReference;
        public uint dwProvFlags;
        public uint dwUIContext;
        public IntPtr pSignatureSettings;
    }

    [DllImport("advapi32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern IntPtr OpenSCManager(string? machine, string? database, uint desiredAccess);

    [DllImport("advapi32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern IntPtr OpenService(IntPtr scManager, string serviceName, uint desiredAccess);

    [DllImport("advapi32.dll", SetLastError = true)]
    private static extern bool QueryServiceStatusEx(IntPtr service, uint infoLevel,
        ref SERVICE_STATUS_PROCESS status, uint size, out uint needed);

    [DllImport("advapi32.dll")]
    private static extern bool CloseServiceHandle(IntPtr handle);

    [DllImport("wintrust.dll", ExactSpelling = true, CharSet = CharSet.Unicode)]
    private static extern uint WinVerifyTrust(IntPtr hwnd, ref Guid actionId, ref WinTrustData data);
}

public sealed class MockAmdsEnvironment : IAmdsEnvironment
{
    public string SourceUrl => AmdsConstants.SourceUrl;
    public AmdsProbeResult ProbeResult { get; set; } = new()
    {
        Status = AmdsCodes.Missing, ServiceInstalled = false, ServiceRunning = false,
        Detail = "mock service missing"
    };
    public bool SignatureValidExe { get; set; } = true;
    public bool SignatureValidMsi { get; set; } = true;
    public bool CreateMsiOnExtract { get; set; } = true;
    public string MsiFileName { get; set; } = "AppleMobileDeviceSupport64.msi";
    public int ExtractExitCode { get; set; }
    public bool ExtractCanceled { get; set; }
    public int InstallExitCode { get; set; }
    public bool InstallCanceled { get; set; }
    public bool InstallTimedOut { get; set; }
    public bool InstallRunningCancel { get; set; }
    public bool DownloadThrows { get; set; }
    public bool DownloadTimesOut { get; set; }
    public bool DownloadCanceled { get; set; }
    public int DownloadDelayMs { get; set; }
    public string? PickPath { get; set; }
    public List<string> Calls { get; } = new();
    public string? LastExePath { get; private set; }
    public string? LastMsiPath { get; private set; }
    public string? LastLogPath { get; private set; }

    public Task<AmdsProbeResult> ProbeAsync(int usbDeviceCount, CancellationToken ct = default)
    {
        Calls.Add("probe");
        var result = ProbeResult;
        if (usbDeviceCount > 0 && result.Status == AmdsCodes.ReadyNoDevice)
            return Task.FromResult(new AmdsProbeResult
            {
                Status = AmdsCodes.Ready, ServiceInstalled = true, ServiceRunning = true, Detail = result.Detail
            });
        return Task.FromResult(result);
    }

    public async Task DownloadInstallerAsync(string destinationPath, IProgress<AmdsProgress>? progress,
        CancellationToken ct)
    {
        Calls.Add("download");
        Directory.CreateDirectory(Path.GetDirectoryName(destinationPath)!);
        if (DownloadDelayMs > 0)
            await Task.Delay(DownloadDelayMs, ct).ConfigureAwait(false);
        if (DownloadCanceled)
            throw new OperationCanceledException("mock download cancelled", ct);
        if (DownloadThrows)
            throw new HttpRequestException("mock download failed");
        if (DownloadTimesOut)
            throw new TimeoutException("mock download timed out");
        ct.ThrowIfCancellationRequested();
        await File.WriteAllBytesAsync(destinationPath, Encoding.UTF8.GetBytes("mock-itunes-setup"), ct)
            .ConfigureAwait(false);
        progress?.Report(new AmdsProgress { Phase = "downloading", Done = 10, Total = 17 });
        progress?.Report(new AmdsProgress { Phase = "downloading", Done = 17, Total = 17 });
    }

    public Task<bool> VerifyAppleSignatureAsync(string filePath, CancellationToken ct = default)
    {
        Calls.Add("verify:" + Path.GetFileName(filePath));
        bool valid = filePath.EndsWith(".msi", StringComparison.OrdinalIgnoreCase)
            ? SignatureValidMsi : SignatureValidExe;
        return Task.FromResult(valid);
    }

    public Task<AmdsProcessResult> ExtractInstallerAsync(string exePath, string destinationDir,
        CancellationToken ct = default)
    {
        Calls.Add("extract");
        LastExePath = exePath;
        Directory.CreateDirectory(destinationDir);
        if (ExtractCanceled)
            throw new OperationCanceledException("mock extract cancelled", ct);
        if (ExtractExitCode != 0)
            return Task.FromResult(new AmdsProcessResult { ExitCode = ExtractExitCode, Detail = "mock extract error" });
        if (CreateMsiOnExtract)
        {
            string msi = Path.Combine(destinationDir, MsiFileName);
            File.WriteAllBytes(msi, Encoding.UTF8.GetBytes("mock-msi"));
        }
        return Task.FromResult(new AmdsProcessResult { ExitCode = 0 });
    }

    public Task<AmdsProcessResult> RunMsiInstallAsync(string msiPath, string logPath,
        CancellationToken ct = default)
    {
        Calls.Add("install");
        LastMsiPath = msiPath;
        LastLogPath = logPath;
        Directory.CreateDirectory(Path.GetDirectoryName(logPath)!);
        File.WriteAllText(logPath, "MSI log line — Test cafe\nAction ended: InstallFinalize.\n", Encoding.UTF8);
        if (InstallCanceled)
            return Task.FromResult(new AmdsProcessResult { ExitCode = 1602, Canceled = true, Detail = "mock UAC cancel" });
        if (InstallRunningCancel)
            return Task.FromResult(new AmdsProcessResult { ExitCode = -1, Canceled = true, Detail = "mock mid-install cancel" });
        if (InstallTimedOut)
            return Task.FromResult(new AmdsProcessResult { ExitCode = -1, TimedOut = true, Detail = "mock msiexec timeout" });
        return Task.FromResult(new AmdsProcessResult { ExitCode = InstallExitCode });
    }

    public Task<string?> PickInstallerAsync(Window owner)
    {
        Calls.Add("pick");
        return Task.FromResult(PickPath);
    }
}

public sealed class AmdsWorkflow
{
    private readonly IAmdsEnvironment _env;
    private bool _installerStillRunning;
    private int? _runningProcessId;
    private long? _runningProcessStartTicksUtc;
    public string? LastTempRoot { get; private set; }
    public string? LastLogTail { get; private set; }

    public AmdsWorkflow(IAmdsEnvironment environment)
    {
        _env = environment;
        RecoverDeferredCleanups();
    }

    private static string CreateTempRoot(string? overrideRoot = null)
    {
        string baseDir = overrideRoot ?? Path.GetTempPath();
        string root = Path.Combine(baseDir, "CarrierSelector-AMDS-" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(root);
        return root;
    }

    public async Task<AmdsOperationResult> InstallFromDownloadAsync(IProgress<AmdsProgress>? progress = null,
        Action<AmdsLogEntry>? log = null, CancellationToken ct = default, string? tempBaseOverride = null)
    {
        string tempRoot = CreateTempRoot(tempBaseOverride);
        LastTempRoot = tempRoot;
        _installerStillRunning = false;
        try
        {
            string exePath = Path.Combine(tempRoot, "iTunes64Setup.exe");
            progress?.Report(new AmdsProgress { Phase = "downloading" });
            try
            {
                await _env.DownloadInstallerAsync(exePath, progress, ct).ConfigureAwait(false);
            }
            catch (OperationCanceledException)
            {
                return Fail(AmdsCodes.DownloadCancelled, "");
            }
            catch (TimeoutException)
            {
                log?.Invoke(new AmdsLogEntry("amds.log.download_timeout"));
                return Fail(AmdsCodes.DownloadTimeout, "");
            }
            catch (Exception ex)
            {
                log?.Invoke(new AmdsLogEntry("amds.log.download_failed", ("message", ex.Message)));
                return Fail(AmdsCodes.DownloadFailed, ex.Message);
            }
            return await InstallExeInternalAsync(exePath, tempRoot, progress, log, ct).ConfigureAwait(false);
        }
        finally
        {
            Cleanup(tempRoot, log);
        }
    }

    public async Task<AmdsOperationResult> InstallLocalFileAsync(string path,
        IProgress<AmdsProgress>? progress = null, Action<AmdsLogEntry>? log = null, CancellationToken ct = default,
        string? tempBaseOverride = null)
    {
        if (string.IsNullOrWhiteSpace(path) || !File.Exists(path))
            return Fail(AmdsCodes.ExtractFailed, "");
        _installerStillRunning = false;
        if (path.EndsWith(".msi", StringComparison.OrdinalIgnoreCase))
        {
            string tempRoot = CreateTempRoot(tempBaseOverride);
            LastTempRoot = tempRoot;
            try
            {
                return await VerifyAndInstallMsiAsync(path, tempRoot, progress, log, ct).ConfigureAwait(false);
            }
            finally { Cleanup(tempRoot, log); }
        }
        if (!path.EndsWith(".exe", StringComparison.OrdinalIgnoreCase))
            return Fail(AmdsCodes.ExtractFailed, "");
        string extractRoot = CreateTempRoot(tempBaseOverride);
        LastTempRoot = extractRoot;
        try
        {
            return await InstallExeInternalAsync(path, extractRoot, progress, log, ct).ConfigureAwait(false);
        }
        finally { Cleanup(extractRoot, log); }
    }

    private async Task<AmdsOperationResult> InstallExeInternalAsync(string exePath, string tempRoot,
        IProgress<AmdsProgress>? progress, Action<AmdsLogEntry>? log, CancellationToken ct)
    {
        progress?.Report(new AmdsProgress { Phase = "verifying" });
        if (!await _env.VerifyAppleSignatureAsync(exePath, ct).ConfigureAwait(false))
        {
            log?.Invoke(new AmdsLogEntry("amds.log.signature_failed", ("path", exePath)));
            return Fail(AmdsCodes.SignatureInvalid, "");
        }
        progress?.Report(new AmdsProgress { Phase = "extracting" });
        string extractDir = Path.Combine(tempRoot, "extracted");
        AmdsProcessResult extract;
        try
        {
            extract = await _env.ExtractInstallerAsync(exePath, extractDir, ct).ConfigureAwait(false);
        }
        catch (OperationCanceledException)
        {
            log?.Invoke(new AmdsLogEntry("amds.log.extract_cancelled"));
            return Fail(AmdsCodes.OperationCancelled, "");
        }
        if (extract.Canceled)
        {
            log?.Invoke(new AmdsLogEntry("amds.log.extract_cancelled"));
            return Fail(AmdsCodes.OperationCancelled, "", extract.ExitCode);
        }
        if (extract.ExitCode != 0)
        {
            log?.Invoke(new AmdsLogEntry("amds.log.extract_failed", ("exit", extract.ExitCode), ("detail", extract.Detail)));
            return Fail(AmdsCodes.ExtractFailed, extract.Detail, extract.ExitCode);
        }
        string? msi = Directory.Exists(extractDir)
            ? Directory.EnumerateFiles(extractDir, "AppleMobileDeviceSupport64.msi", SearchOption.AllDirectories)
                .FirstOrDefault()
            : null;
        if (msi is null)
        {
            log?.Invoke(new AmdsLogEntry("amds.log.msi_missing"));
            return Fail(AmdsCodes.MsiMissing, "");
        }
        return await VerifyAndInstallMsiAsync(msi, tempRoot, progress, log, ct).ConfigureAwait(false);
    }

    private async Task<AmdsOperationResult> VerifyAndInstallMsiAsync(string msiPath, string tempRoot,
        IProgress<AmdsProgress>? progress, Action<AmdsLogEntry>? log, CancellationToken ct)
    {
        progress?.Report(new AmdsProgress { Phase = "verifying" });
        if (!await _env.VerifyAppleSignatureAsync(msiPath, ct).ConfigureAwait(false))
        {
            log?.Invoke(new AmdsLogEntry("amds.log.msi_signature_failed", ("path", msiPath)));
            return Fail(AmdsCodes.SignatureInvalid, "");
        }
        progress?.Report(new AmdsProgress { Phase = "installing" });
        string logPath = Path.Combine(tempRoot, "msiexec.log");
        AmdsProcessResult result;
        try
        {
            result = await _env.RunMsiInstallAsync(msiPath, logPath, ct).ConfigureAwait(false);
        }
        catch (OperationCanceledException)
        {
            return Fail(AmdsCodes.OperationCancelled, "");
        }
        LastLogTail = ReadLogTail(logPath);
        if (!string.IsNullOrEmpty(LastLogTail))
            log?.Invoke(new AmdsLogEntry("amds.log.log_tail", ("tail", LastLogTail)));
        log?.Invoke(new AmdsLogEntry("amds.log.msiexec_exit",
            ("exit", result.ExitCode), ("canceled", result.Canceled), ("detail", result.Detail)));
        if (result.ExitCode == 1602)
            return Fail(AmdsCodes.UacCancelled, result.Detail, result.ExitCode);
        if (result.TimedOut)
        {
            _installerStillRunning = true;
            _runningProcessId = result.ProcessId;
            _runningProcessStartTicksUtc = result.ProcessStartTicksUtc;
            return Fail(AmdsCodes.InstallTimeout, result.Detail, result.ExitCode);
        }
        if (result.Canceled)
        {
            _installerStillRunning = true;
            _runningProcessId = result.ProcessId;
            _runningProcessStartTicksUtc = result.ProcessStartTicksUtc;
            return Fail(AmdsCodes.InstallCancelled, result.Detail, result.ExitCode);
        }
        if (result.ExitCode == 3010)
            return new AmdsOperationResult
            {
                Success = true, RebootRequired = true, ErrorCode = AmdsCodes.InstallRebootRequired,
                Detail = result.Detail, ExitCode = result.ExitCode, LogTail = LastLogTail
            };
        if (result.ExitCode == 0)
            return new AmdsOperationResult { Success = true, ExitCode = 0, LogTail = LastLogTail };
        return Fail(AmdsCodes.InstallFailed, result.Detail, result.ExitCode);
    }

    private const string DeferredCleanupPrefix = "CarrierSelector-AMDS-";
    private const string DeferredCleanupSuffix = ".cleanup.pending";
    private static readonly System.Text.RegularExpressions.Regex DeferredDirNameRegex =
        new(@"^CarrierSelector-AMDS-[0-9a-fA-F]{32}$", System.Text.RegularExpressions.RegexOptions.CultureInvariant);
    private static readonly System.Text.RegularExpressions.Regex DeferredMarkerNameRegex =
        new(@"^CarrierSelector-AMDS-[0-9a-fA-F]{32}\.cleanup\.pending$", System.Text.RegularExpressions.RegexOptions.CultureInvariant);
    private static int _deferredRecoveryStarted;

    private sealed class DeferredCleanupMarker
    {
        public int? Pid { get; set; }
        public long? StartTicksUtc { get; set; }
        public string? CreatedUtc { get; set; }
        public string? TargetName { get; set; }
    }

    internal static string DeferredMarkerPath(string tempRoot)
    {
        string trimmed = tempRoot.TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar);
        string name = Path.GetFileName(trimmed) + DeferredCleanupSuffix;
        string? parent = Path.GetDirectoryName(trimmed);
        return string.IsNullOrEmpty(parent) ? Path.Combine(Path.GetTempPath(), name) : Path.Combine(parent, name);
    }

    internal static bool IsReparsePoint(string path)
    {
        try
        {
            var attrs = File.GetAttributes(path);
            return (attrs & FileAttributes.ReparsePoint) != 0;
        }
        catch (Exception) { return false; }
    }

    private static bool IsStrictlyInsideDirectory(string candidatePath, string baseDir)
    {
        try
        {
            string fullBase = Path.GetFullPath(baseDir).TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar);
            string fullCandidate = Path.GetFullPath(candidatePath).TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar);
            if (string.Equals(fullCandidate, fullBase, StringComparison.Ordinal)) return false;
            string prefix = fullBase + Path.DirectorySeparatorChar;
            StringComparison cmp = OperatingSystem.IsWindows() ? StringComparison.OrdinalIgnoreCase : StringComparison.Ordinal;
            return fullCandidate.StartsWith(prefix, cmp);
        }
        catch (Exception) { return false; }
    }

    internal static bool IsProcessDefinitelyExited(int? pid, long? startTicksUtc)
    {
        if (pid is null || pid.Value <= 0) return false;
        try
        {
            using var process = Process.GetProcessById(pid.Value);
            if (process.HasExited) return true;
            if (startTicksUtc is long expectedTicks)
            {
                try
                {
                    long actualTicks = process.StartTime.ToUniversalTime().Ticks;
                    if (actualTicks != expectedTicks) return true;
                }
                catch (Exception)
                {
                    // Cannot confirm process identity; fail closed and keep directory.
                    return false;
                }
            }
            return false;
        }
        catch (ArgumentException)
        {
            // No running process with this PID.
            return true;
        }
        catch (Exception)
        {
            // Access denied or indeterminate state: fail closed.
            return false;
        }
    }

    private static DeferredCleanupMarker? ReadDeferredMarker(string markerPath, string expectedDirName)
    {
        try
        {
            if (!File.Exists(markerPath) || IsReparsePoint(markerPath)) return null;
            var info = new FileInfo(markerPath);
            if (info.Length == 0 || info.Length > 4096) return null;
            string json = File.ReadAllText(markerPath, Encoding.UTF8);
            var marker = JsonSerializer.Deserialize<DeferredCleanupMarker>(json);
            if (marker is null) return null;
            if (!string.Equals(marker.TargetName, expectedDirName, StringComparison.Ordinal)) return null;
            if (marker.Pid is null || marker.Pid.Value <= 0) return null;
            return marker;
        }
        catch (Exception) { return null; }
    }

    private static bool DeleteDirectoryNoReparsePoints(string root)
    {
        if (!Directory.Exists(root)) return true;
        if (IsReparsePoint(root)) return false;
        foreach (var entry in Directory.EnumerateFileSystemEntries(root))
        {
            if (IsReparsePoint(entry)) return false;
            if (Directory.Exists(entry))
            {
                if (!DeleteDirectoryNoReparsePoints(entry)) return false;
            }
            else
            {
                File.Delete(entry);
            }
        }
        Directory.Delete(root, recursive: false);
        return true;
    }

    internal static bool TryRecoverDeferredMarker(string markerPath, string allowedBaseDir)
    {
        try
        {
            string name = Path.GetFileName(markerPath);
            if (!DeferredMarkerNameRegex.IsMatch(name)) return false;
            if (IsReparsePoint(allowedBaseDir) || IsReparsePoint(markerPath)) return false;
            if (!IsStrictlyInsideDirectory(markerPath, allowedBaseDir)) return false;
            string directoryName = name[..^DeferredCleanupSuffix.Length];
            if (!DeferredDirNameRegex.IsMatch(directoryName)) return false;
            string target = Path.Combine(allowedBaseDir, directoryName);
            if (!IsStrictlyInsideDirectory(target, allowedBaseDir)) return false;
            var marker = ReadDeferredMarker(markerPath, directoryName);
            if (marker is null) return false;
            if (!IsProcessDefinitelyExited(marker.Pid, marker.StartTicksUtc)) return false;
            if (Directory.Exists(target))
            {
                if (IsReparsePoint(target)) return false;
                if (!DeleteDirectoryNoReparsePoints(target)) return false;
            }
            if (!IsReparsePoint(markerPath))
                File.Delete(markerPath);
            return true;
        }
        catch (Exception) { return false; }
    }

    private static void WriteDeferredMarker(string tempRoot, int? pid, long? startTicksUtc)
    {
        string trimmed = tempRoot.TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar);
        string dirName = Path.GetFileName(trimmed);
        if (!DeferredDirNameRegex.IsMatch(dirName)) return;
        string markerPath = DeferredMarkerPath(tempRoot);
        if (IsReparsePoint(markerPath)) return;
        var payload = new DeferredCleanupMarker
        {
            Pid = pid,
            StartTicksUtc = startTicksUtc,
            CreatedUtc = DateTime.UtcNow.ToString("O"),
            TargetName = dirName
        };
        string json = JsonSerializer.Serialize(payload);
        using var fs = new FileStream(markerPath, FileMode.CreateNew, FileAccess.Write, FileShare.None);
        byte[] bytes = Encoding.UTF8.GetBytes(json);
        fs.Write(bytes, 0, bytes.Length);
    }

    private static void RecoverDeferredCleanups()
    {
        if (Interlocked.Exchange(ref _deferredRecoveryStarted, 1) != 0) return;
        _ = Task.Run(() =>
        {
            try
            {
                string tempPath = Path.GetFullPath(Path.GetTempPath());
                if (!Directory.Exists(tempPath) || IsReparsePoint(tempPath)) return;
                foreach (var marker in Directory.EnumerateFiles(
                             tempPath, DeferredCleanupPrefix + "*" + DeferredCleanupSuffix))
                {
                    TryRecoverDeferredMarker(marker, tempPath);
                }
            }
            catch (Exception) { }
        });
    }

    private void Cleanup(string tempRoot, Action<AmdsLogEntry>? log)
    {
        if (_installerStillRunning)
        {
            try
            {
                WriteDeferredMarker(tempRoot, _runningProcessId, _runningProcessStartTicksUtc);
            }
            catch (Exception) { }
            log?.Invoke(new AmdsLogEntry("amds.log.cleanup_deferred", ("path", tempRoot)));
            _installerStillRunning = false;
            _runningProcessId = null;
            _runningProcessStartTicksUtc = null;
            return;
        }
        try
        {
            if (Directory.Exists(tempRoot) && !IsReparsePoint(tempRoot))
                DeleteDirectoryNoReparsePoints(tempRoot);
        }
        catch (Exception ex)
        {
            log?.Invoke(new AmdsLogEntry("amds.log.cleanup_failed", ("message", ex.Message)));
        }
    }

    internal static string ReadLogTail(string path)
    {
        try
        {
            if (!File.Exists(path) || IsReparsePoint(path)) return "";
            const int maxBytes = 16384;
            using var stream = new FileStream(path, FileMode.Open, FileAccess.Read,
                FileShare.ReadWrite | FileShare.Delete);
            long length = stream.Length;
            if (length <= 0) return "";
            byte[] bom = new byte[Math.Min(3, length)];
            int bomRead = stream.Read(bom, 0, bom.Length);
            Encoding encoding = Encoding.UTF8;
            int bomLen = 0;
            if (bomRead >= 2 && bom[0] == 0xFF && bom[1] == 0xFE)
            {
                encoding = Encoding.Unicode;
                bomLen = 2;
            }
            else if (bomRead >= 2 && bom[0] == 0xFE && bom[1] == 0xFF)
            {
                encoding = Encoding.BigEndianUnicode;
                bomLen = 2;
            }
            else if (bomRead >= 3 && bom[0] == 0xEF && bom[1] == 0xBB && bom[2] == 0xBF)
            {
                encoding = Encoding.UTF8;
                bomLen = 3;
            }
            long start = Math.Max(bomLen, length - maxBytes);
            if ((encoding == Encoding.Unicode || encoding == Encoding.BigEndianUnicode) &&
                ((start - bomLen) % 2) != 0 && start < length)
            {
                start++;
            }
            int toRead = (int)Math.Min(maxBytes, Math.Max(0, length - start));
            if (toRead <= 0) return "";
            stream.Seek(start, SeekOrigin.Begin);
            byte[] buffer = new byte[toRead];
            int totalRead = 0;
            while (totalRead < toRead)
            {
                int read = stream.Read(buffer, totalRead, toRead - totalRead);
                if (read <= 0) break;
                totalRead += read;
            }
            if (totalRead <= 0) return "";
            string text = encoding.GetString(buffer, 0, totalRead).TrimStart('\uFEFF');
            return text.Length > 4000 ? text[^4000..] : text;
        }
        catch (Exception)
        {
            return "";
        }
    }

    private static AmdsOperationResult Fail(string code, string detail, int exitCode = -1) =>
        new() { Success = false, ErrorCode = code, Detail = detail, ExitCode = exitCode };
}
