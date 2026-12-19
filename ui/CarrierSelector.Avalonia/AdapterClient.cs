using System.Diagnostics;
using System.Globalization;
using System.Text;
using System.Text.Json;

namespace CarrierSelector.Avalonia;

public sealed class AdapterClient : IAsyncDisposable
{
    private readonly string _engineRoot;
    private readonly string _python;
    private readonly string _script;
    private readonly string _dataDir;
    private readonly bool _bench;
    private readonly List<string> _extraArgs;
    private readonly Action<string> _onLog;
    private readonly Action<string, string?>? _onStructuredLog;
    private readonly TimeSpan? _operationTimeoutOverride;

    private readonly SemaphoreSlim _activity = new(1, 1);
    private readonly SemaphoreSlim _writeLock = new(1, 1);
    private readonly System.Collections.Concurrent.ConcurrentDictionary<long, TaskCompletionSource<AdapterMessage>> _background = new();
    private readonly HashSet<long> _discardedBackground = new();
    private readonly object _life = new();
    private readonly StringBuilder _stderr = new();
    private Process? _process;
    private long _sequence;
    private long _activeRequestId;
    private Process? _activeProcess;
    private bool _readerActive;
    private volatile bool _closing;
    private volatile bool _inWrite;

    public bool HasActiveReader
    {
        get { lock (_life) return _readerActive; }
    }

    public static readonly JsonSerializerOptions JsonOptions = new()
    {
        PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower,
        PropertyNameCaseInsensitive = true,
        MaxDepth = 40
    };

    private static readonly JsonSerializerOptions WireOptions = new()
    {
        PropertyNamingPolicy = JsonNamingPolicy.CamelCase,
        DefaultIgnoreCondition = System.Text.Json.Serialization.JsonIgnoreCondition.Never
    };

    public AdapterClient(string engineRoot, string dataDir, bool bench, IEnumerable<string>? extraArgs,
        Action<string> onLog, TimeSpan? operationTimeoutOverride = null,
        Action<string, string?>? onStructuredLog = null)
    {
        _engineRoot = engineRoot;
        _dataDir = dataDir;
        _bench = bench;
        _python = AppPaths.PythonExecutable(engineRoot);
        _script = AppPaths.AdapterScript(engineRoot);
        _extraArgs = extraArgs?.ToList() ?? new List<string>();
        _onLog = onLog;
        _onStructuredLog = onStructuredLog;
        _operationTimeoutOverride = operationTimeoutOverride;
    }

    public string DataDir => _dataDir;

    public void SetLanguageArgument(string language)
    {
        if (language is not ("en" or "ru")) return;
        lock (_life)
        {
            int index = _extraArgs.IndexOf("--lang");
            if (index >= 0 && index + 1 < _extraArgs.Count)
                _extraArgs[index + 1] = language;
            else
            {
                _extraArgs.Add("--lang");
                _extraArgs.Add(language);
            }
        }
    }

    public int? ProcessId
    {
        get
        {
            lock (_life)
                return _process is { HasExited: false } p ? p.Id : null;
        }
    }


    private static void ConfigureEnvironment(ProcessStartInfo start, string home)
    {
        start.Environment.Clear();
        string? currentPath = Environment.GetEnvironmentVariable("PATH");
        if (OperatingSystem.IsWindows())
        {
            foreach (var key in new[]
            {
                "SystemRoot", "windir", "SystemDrive", "ComSpec", "PATHEXT", "OS",
                "PROCESSOR_ARCHITECTURE", "NUMBER_OF_PROCESSORS", "ProgramData",
                "ProgramFiles", "ProgramFiles(x86)", "APPDATA", "LOCALAPPDATA",
                "USERNAME", "USERDOMAIN", "HOMEDRIVE", "HOMEPATH"
            })
            {
                string? value = Environment.GetEnvironmentVariable(key);
                if (!string.IsNullOrEmpty(value)) start.Environment[key] = value;
            }
            string systemRoot = Environment.GetEnvironmentVariable("SystemRoot") ?? @"C:\Windows";
            if (string.IsNullOrWhiteSpace(currentPath))
                currentPath = Path.Combine(systemRoot, "System32") + ";" + systemRoot;
            start.Environment["PATH"] = currentPath!;
            string temp = Path.GetTempPath();
            start.Environment["TEMP"] = temp;
            start.Environment["TMP"] = temp;
        }
        else
        {
            foreach (var key in new[]
            {
                "DISPLAY", "WAYLAND_DISPLAY", "XAUTHORITY", "XDG_RUNTIME_DIR",
                "DBUS_SESSION_BUS_ADDRESS", "XDG_CURRENT_DESKTOP",
                "XDG_STATE_HOME", "XDG_CONFIG_HOME"
            })
            {
                string? value = Environment.GetEnvironmentVariable(key);
                if (!string.IsNullOrEmpty(value)) start.Environment[key] = value;
            }
            start.Environment["PATH"] = string.IsNullOrWhiteSpace(currentPath)
                ? "/usr/bin:/bin:/usr/sbin:/sbin" : currentPath!;
            string locale = OperatingSystem.IsMacOS() ? "en_US.UTF-8" : "C.UTF-8";
            start.Environment["LANG"] = locale;
            start.Environment["LC_ALL"] = locale;
            start.Environment["TMPDIR"] = Path.GetTempPath();
            start.Environment["USER"] = Environment.UserName;
        }
        start.Environment["HOME"] = home;
        start.Environment["USERPROFILE"] = home;
    }

    private Process StartLocked()
    {
        if (_closing) throw new ObjectDisposedException(nameof(AdapterClient));
        if (_process is { HasExited: false }) return _process;
        _process?.Dispose();
        string home = _bench
            ? Path.Combine(_dataDir, "home")
            : (OperatingSystem.IsWindows()
                ? Environment.GetEnvironmentVariable("USERPROFILE")
                : Environment.GetEnvironmentVariable("HOME"))
              ?? Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
        var start = new ProcessStartInfo(_python)
        {
            WorkingDirectory = _engineRoot,
            UseShellExecute = false,
            CreateNoWindow = true,
            RedirectStandardInput = true,
            RedirectStandardOutput = true,
            RedirectStandardError = true,
            StandardInputEncoding = new UTF8Encoding(false),
            StandardOutputEncoding = Encoding.UTF8,
            StandardErrorEncoding = Encoding.UTF8
        };
        ConfigureEnvironment(start, home);
        start.ArgumentList.Add("-I");
        start.ArgumentList.Add("-B");
        start.ArgumentList.Add("-P");
        start.ArgumentList.Add("-s");
        start.ArgumentList.Add(_script);
        start.ArgumentList.Add("--data-dir");
        start.ArgumentList.Add(_dataDir);
        if (_bench) start.ArgumentList.Add("--virtual-bench");
        foreach (var extra in _extraArgs) start.ArgumentList.Add(extra);

        var child = Process.Start(start) ?? throw new IOException(Localizer.T("adapter.error.startup_failed"));
        lock (_stderr) _stderr.Clear();
        child.ErrorDataReceived += (_, e) =>
        {
            if (e.Data is null) return;
            lock (_stderr)
            {
                if (_stderr.Length > 8000) _stderr.Remove(0, _stderr.Length - 4000);
                _stderr.AppendLine(e.Data);
            }
        };
        child.BeginErrorReadLine();
        _process = child;
        return child;
    }

    private Process EnsureStarted()
    {
        lock (_life) return StartLocked();
    }

    private Process? Detach()
    {
        lock (_life)
        {
            var old = _process;
            _process = null;
            return old;
        }
    }

    private static async Task WriteMessageAsync(Process p, object payload, CancellationToken ct)
    {
        string encoded = JsonSerializer.Serialize(payload, WireOptions);
        await p.StandardInput.WriteLineAsync(encoded.AsMemory(), ct).ConfigureAwait(false);
        await p.StandardInput.FlushAsync(ct).ConfigureAwait(false);
    }

    public async Task<T> CallBackgroundAsync<T>(string method, object? args = null)
    {
        Process? p;
        long id;
        TaskCompletionSource<AdapterMessage> tcs;
        lock (_life)
        {
            p = _process;
            if (!_readerActive || p is null || p.HasExited)
                throw new AdapterException("unavailable", Localizer.T("outcome.not_complete"), "core_runtime");
            id = Interlocked.Increment(ref _sequence);
            tcs = new TaskCompletionSource<AdapterMessage>(TaskCreationOptions.RunContinuationsAsynchronously);
            _background[id] = tcs;
        }
        bool completed = false;
        try
        {
            await _writeLock.WaitAsync().ConfigureAwait(false);
            try
            {
                await WriteMessageAsync(p, new { id, method, args = args ?? new { } }, CancellationToken.None)
                    .ConfigureAwait(false);
            }
            finally { _writeLock.Release(); }
            using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(15));
            using var registration = timeout.Token.Register(() => tcs.TrySetCanceled());
            var msg = await tcs.Task.ConfigureAwait(false);
            completed = true;
            if (!msg.Success)
                throw new AdapterException(msg.Code, string.IsNullOrEmpty(msg.Message)
                    ? Localizer.T("outcome.not_complete") : msg.Message, msg.ErrorCode, msg.RawMessage);
            if (msg.Data.ValueKind == JsonValueKind.Undefined || msg.Data.ValueKind == JsonValueKind.Null)
                return default!;
            return msg.Data.Deserialize<T>(JsonOptions) ?? throw new InvalidDataException();
        }
        finally
        {
            lock (_life)
            {
                bool stillPending = _background.TryRemove(id, out _);
                if (stillPending || !completed) _discardedBackground.Add(id);
            }
        }
    }

    public async Task SendStopAsync()
    {
        Process? p;
        long id;
        lock (_life)
        {
            p = _activeProcess;
            id = Interlocked.Read(ref _activeRequestId);
        }
        if (p is null || id == 0 || p.HasExited) return;
        try
        {
            await _writeLock.WaitAsync().ConfigureAwait(false);
            try
            {
                await WriteMessageAsync(p, new { id, method = "stop", args = new { } },
                    CancellationToken.None).ConfigureAwait(false);
            }
            finally { _writeLock.Release(); }
        }
        catch (Exception) { }
    }

    private TimeSpan OperationTimeout(string method) => _operationTimeoutOverride ?? method switch
    {
        "hello" => TimeSpan.FromSeconds(30),
        "usb" => TimeSpan.FromSeconds(15),
        "device" or "view" => TimeSpan.FromSeconds(60),
        "refresh" or "firmware_list" or "download" or "update_plan"
            or "rollback_plan" => TimeSpan.FromMinutes(4),
        "update_apply" or "rollback_apply" or "bind" or "reset" => TimeSpan.FromMinutes(10),
        "target_cache" or "cache_inventory" or "cache_delete" or "cache_clear" => TimeSpan.FromMinutes(2),
        _ => TimeSpan.FromMinutes(2)
    };

    public async Task<T> CallAsync<T>(string method, object? args = null,
        Func<ConfirmInfo, Task<bool>>? onConfirm = null, CancellationToken ct = default,
        Action<ProgressInfo>? onProgress = null)
    {
        await _activity.WaitAsync(ct).ConfigureAwait(false);
        bool write = method is "bind" or "reset" or "restore" or "update_apply" or "rollback_apply";
        bool sendAttempted = false;
        Process? p = null;
        try
        {
            ct.ThrowIfCancellationRequested();
            p = await Task.Run(EnsureStarted, ct).ConfigureAwait(false);
            long id = Interlocked.Increment(ref _sequence);
            lock (_life)
            {
                _activeProcess = p;
                Interlocked.Exchange(ref _activeRequestId, id);
            }
            _inWrite = write;
            await _writeLock.WaitAsync(ct).ConfigureAwait(false);
            try
            {
                sendAttempted = true;
                await WriteMessageAsync(p, new { id, method, args = args ?? new { } }, ct).ConfigureAwait(false);
            }
            finally
            {
                _writeLock.Release();
            }
            var timeout = OperationTimeout(method);
            var logBuffer = new StringBuilder();
            var lastLogFlush = Stopwatch.StartNew();
            var logLock = new object();
            void FlushLogs()
            {
                lock (logLock)
                {
                    if (logBuffer.Length == 0) return;
                    _onLog(logBuffer.ToString());
                    logBuffer.Clear();
                    lastLogFlush.Restart();
                }
            }
            using var confirmCts = new CancellationTokenSource();
            using var readCts = CancellationTokenSource.CreateLinkedTokenSource(ct);
            var confirmLock = new object();
            bool finished = false;
            bool awaitingConfirm = false;
            string pendingNonce = "";
            void ResetReadTimer()
            {
                try
                {
                    readCts.CancelAfter(awaitingConfirm ? Timeout.InfiniteTimeSpan : timeout);
                }
                catch (ObjectDisposedException) { }
            }
            async Task DrainBackgroundAsync()
            {
                bool broken = false;
                while (true)
                {
                    bool hasPending;
                    lock (_life) hasPending = _background.Count > 0;
                    if (!hasPending) break;
                    using var drainCts = new CancellationTokenSource(TimeSpan.FromSeconds(5));
                    string? extra;
                    try
                    {
                        extra = await p.StandardOutput.ReadLineAsync().WaitAsync(drainCts.Token).ConfigureAwait(false);
                    }
                    catch (Exception) { broken = true; break; }
                    if (extra is null) { broken = true; break; }
                    AdapterMessage? extraMsg;
                    try { extraMsg = JsonSerializer.Deserialize<AdapterMessage>(extra, JsonOptions); }
                    catch (Exception) { broken = true; break; }
                    if (extraMsg is null) { broken = true; break; }
                    TaskCompletionSource<AdapterMessage>? bg = null;
                    bool handled = false;
                    lock (_life)
                    {
                        if (_background.TryGetValue(extraMsg.Id, out bg))
                        {
                            if (extraMsg.Type == "final") _background.TryRemove(extraMsg.Id, out _);
                            handled = true;
                        }
                        else if (_discardedBackground.Remove(extraMsg.Id))
                        {
                            handled = true;
                        }
                    }
                    if (bg is not null && extraMsg.Type == "final") bg.TrySetResult(extraMsg);
                    if (!handled) { broken = true; break; }
                }
                List<(long Id, TaskCompletionSource<AdapterMessage> Tcs)> leftovers;
                lock (_life)
                {
                    leftovers = _background.ToArray()
                        .Select(pair => (pair.Key, pair.Value)).ToList();
                    foreach (var (failedId, _) in leftovers)
                    {
                        _background.TryRemove(failedId, out _);
                        _discardedBackground.Add(failedId);
                    }
                    _readerActive = false;
                }
                foreach (var (_, failedTcs) in leftovers)
                    failedTcs.TrySetException(new AdapterException("unavailable",
                        Localizer.T("outcome.not_complete"), "core_runtime"));
                if (broken || leftovers.Count > 0)
                {
                    // The pending ReadLineAsync cannot be cancelled safely; retire the
                    // process so the next request starts a fresh reader.
                    var stale = Detach();
                    if (stale is not null)
                        await CloseProcessAsync(stale, write, force: true).ConfigureAwait(false);
                }
            }

            async Task SendAnswerAsync(string nonce, bool approved)
            {
                try
                {
                    await _writeLock.WaitAsync(CancellationToken.None).ConfigureAwait(false);
                    try
                    {
                        await WriteMessageAsync(p,
                            new { id, method = "answer", args = new { nonce, approved } },
                            CancellationToken.None).ConfigureAwait(false);
                    }
                    finally { _writeLock.Release(); }
                }
                catch (Exception) { }
            }
            try
            {
                using var logFlushTimer = new System.Threading.Timer(_ =>
                {
                    lock (logLock)
                    {
                        if (logBuffer.Length > 0 && lastLogFlush.ElapsedMilliseconds >= 150)
                            FlushLogs();
                    }
                }, null, 100, 100);
                readCts.CancelAfter(timeout);
                lock (_life) { _readerActive = true; }
                while (true)
                {
                    string? line;
                    try
                    {
                        // WaitAsync bounds only this wait; the underlying line read is
                        // aborted by killing the process in the outer catch.
                        line = await p.StandardOutput.ReadLineAsync().WaitAsync(readCts.Token).ConfigureAwait(false);
                    }
                    catch (OperationCanceledException) when (!ct.IsCancellationRequested)
                    {
                        throw new TimeoutException();
                    }
                    if (line is null) throw new EndOfStreamException();
                    if (line.Length > 32 * 1024 * 1024) throw new InvalidDataException();
                    var msg = JsonSerializer.Deserialize<AdapterMessage>(line, JsonOptions)
                              ?? throw new InvalidDataException();
                    if (msg.Id != id)
                    {
                        TaskCompletionSource<AdapterMessage>? background = null;
                        bool ignore = false;
                        lock (_life)
                        {
                            if (_background.TryGetValue(msg.Id, out background))
                            {
                                if (msg.Type == "final") _background.TryRemove(msg.Id, out _);
                                ignore = true;
                            }
                            else if (_discardedBackground.Remove(msg.Id))
                            {
                                ignore = true;
                            }
                        }
                        if (background is not null && msg.Type == "final")
                            background.TrySetResult(msg);
                        if (ignore) continue;
                        throw new InvalidDataException();
                    }
                    if (msg.Type == "log")
                    {
                        if (!string.IsNullOrEmpty(msg.Text))
                        {
                            if (_onStructuredLog is not null)
                            {
                                try { _onStructuredLog(msg.Text, string.IsNullOrEmpty(msg.Raw) ? null : msg.Raw); }
                                catch (Exception) { }
                            }
                            else
                            {
                                lock (logLock)
                                {
                                    logBuffer.Append(msg.Text);
                                    if (logBuffer.Length >= 2048 || lastLogFlush.ElapsedMilliseconds >= 150)
                                        FlushLogs();
                                }
                            }
                        }
                    }
                    else if (msg.Type == "progress")
                    {
                        if (onProgress is not null)
                        {
                            try
                            {
                                onProgress(new ProgressInfo
                                {
                                    Done = msg.Done, Total = msg.Total,
                                    Ok = msg.Ok, Failed = msg.Failed
                                });
                            }
                            catch (Exception) { }
                        }
                    }
                    else if (msg.Type == "confirm")
                    {
                        FlushLogs();
                        if (onConfirm is null)
                        {
                            await SendAnswerAsync(msg.Nonce, false).ConfigureAwait(false);
                        }
                        else
                        {
                            var info = new ConfirmInfo
                            {
                                Nonce = msg.Nonce, Kind = msg.Kind, Title = msg.Title,
                                Instruction = msg.Instruction, Prompt = msg.Prompt,
                                Summary = msg.Summary, Transcript = msg.Transcript,
                                RawSummary = msg.RawSummary, RawTranscript = msg.RawTranscript,
                                TitleI18n = msg.TitleI18n, InstructionI18n = msg.InstructionI18n,
                                SummaryI18n = msg.SummaryI18n, TranscriptI18n = msg.TranscriptI18n,
                                CardsI18n = msg.CardsI18n,
                                Token = confirmCts.Token
                            };
                            lock (confirmLock)
                            {
                                pendingNonce = msg.Nonce;
                                awaitingConfirm = true;
                            }
                            ResetReadTimer();
                            Task<bool> task;
                            try { task = onConfirm(info) ?? Task.FromResult(false); }
                            catch (Exception) { task = Task.FromResult(false); }
                            _ = task.ContinueWith(async t =>
                            {
                                bool approved = false;
                                try { approved = t.GetAwaiter().GetResult(); } catch (Exception) { }
                                bool send;
                                lock (confirmLock) { send = !finished && pendingNonce == msg.Nonce; }
                                if (!send) return;
                                await SendAnswerAsync(msg.Nonce, approved).ConfigureAwait(false);
                                lock (confirmLock)
                                {
                                    if (!finished && pendingNonce == msg.Nonce) awaitingConfirm = false;
                                }
                                ResetReadTimer();
                            }, TaskScheduler.Default);
                        }
                    }
                    else if (msg.Type == "final")
                    {
                        FlushLogs();
                        await DrainBackgroundAsync().ConfigureAwait(false);
                        if (!msg.Success)
                            throw new AdapterException(msg.Code, string.IsNullOrEmpty(msg.Message)
                                ? Localizer.T("outcome.not_complete") : msg.Message, msg.ErrorCode, msg.RawMessage);
                        if (msg.Data.ValueKind == JsonValueKind.Undefined || msg.Data.ValueKind == JsonValueKind.Null)
                            return default!;
                        return msg.Data.Deserialize<T>(JsonOptions) ?? throw new InvalidDataException();
                    }
                    else
                    {
                        throw new InvalidDataException();
                    }
                    ResetReadTimer();
                }
            }
            finally
            {
                List<(long Id, TaskCompletionSource<AdapterMessage> Tcs)> unfinished;
                lock (_life)
                {
                    _readerActive = false;
                    unfinished = _background.ToArray().Select(pair => (pair.Key, pair.Value)).ToList();
                    foreach (var (unfinishedId, _) in unfinished)
                    {
                        _background.TryRemove(unfinishedId, out _);
                        _discardedBackground.Add(unfinishedId);
                    }
                }
                foreach (var (_, unfinishedTcs) in unfinished)
                    unfinishedTcs.TrySetException(new AdapterException("unavailable",
                        Localizer.T("outcome.not_complete"), "core_runtime"));
                try { FlushLogs(); } catch (Exception) { }
                lock (confirmLock) { finished = true; pendingNonce = ""; }
                try { confirmCts.Cancel(); } catch (Exception) { }
            }
        }
        catch (AdapterException) { throw; }
        catch (OperationCanceledException)
        {
            var proc = Detach();
            if (proc is not null) await CloseProcessAsync(proc, write, force: true).ConfigureAwait(false);
            if (write && sendAttempted)
                throw new AdapterException("unknown",
                    Localizer.T("adapter.error.write_interrupted_unknown"),
                    "write_interrupted_unknown");
            throw;
        }
        catch (TimeoutException)
        {
            var proc = Detach();
            if (proc is not null) await CloseProcessAsync(proc, write, force: true).ConfigureAwait(false);
            string message = write
                ? Localizer.T("adapter.error.write_timeout_unknown")
                : Localizer.T("adapter.error.core_timeout");
            throw new AdapterException(write ? "unknown" : "timeout", message,
                write ? "write_timeout_unknown" : "core_timeout");
        }
        catch (Exception ex) when (ex is IOException or InvalidDataException or JsonException
                                   or InvalidOperationException or System.ComponentModel.Win32Exception
                                   or UnauthorizedAccessException or ObjectDisposedException)
        {
            var proc = Detach();
            if (proc is not null) await CloseProcessAsync(proc, write, force: false).ConfigureAwait(false);
            string message = write
                ? Localizer.T("adapter.error.write_connection_unknown")
                : Localizer.T("adapter.error.core_runtime");
            throw new AdapterException(write ? "unknown" : "runtime", message,
                write ? "write_connection_unknown" : "core_runtime");
        }
        finally
        {
            lock (_life)
            {
                _activeProcess = null;
                Interlocked.Exchange(ref _activeRequestId, 0);
            }
            _inWrite = false;
            _activity.Release();
        }
    }

    private static async Task CloseProcessAsync(Process p, bool write, bool force = false)
    {
        try
        {
            if (force)
            {
                try { if (!p.HasExited) p.Kill(false); } catch (Exception) { }
            }
            try { p.StandardInput.Close(); } catch (IOException) { } catch (InvalidOperationException) { }
            using var wait = new CancellationTokenSource(force ? 2000 : (write ? 5000 : 2000));
            try { await p.WaitForExitAsync(wait.Token).ConfigureAwait(false); }
            catch (OperationCanceledException)
            {
                try { if (!p.HasExited) p.Kill(false); } catch (Exception) { }
                try { await p.WaitForExitAsync(new CancellationTokenSource(1000).Token).ConfigureAwait(false); }
                catch (Exception) { }
            }
        }
        catch (Exception ex) when (ex is IOException or InvalidOperationException or System.ComponentModel.Win32Exception) { }
        finally { p.Dispose(); }
    }

    public async ValueTask DisposeAsync()
    {
        _closing = true;
        var p = Detach();
        if (p is not null) await CloseProcessAsync(p, _inWrite || _activity.CurrentCount == 0, force: false).ConfigureAwait(false);
    }
}
