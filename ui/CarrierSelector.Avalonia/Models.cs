using System.Text.Json;
using System.Text.Json.Serialization;

namespace CarrierSelector.Avalonia;

public sealed class ChoiceDto
{
    public string Identifier { get; set; } = "";
    public string Version { get; set; } = "";
    public string Path { get; set; } = "";
}

public sealed class DeviceDto
{
    public string Product { get; set; } = "";
    public string Hardware { get; set; } = "";
    public string Version { get; set; } = "";
    public string Build { get; set; } = "";
    public string Name { get; set; } = "";
}

public sealed class SimLineDto
{
    public string Slot { get; set; } = "";
    public string Operator { get; set; } = "";
    public string Profile { get; set; } = "";
    public string Version { get; set; } = "";
    public string Mcc { get; set; } = "";
    public string Mnc { get; set; } = "";
    public string Status { get; set; } = "";
    public string StatusKey { get; set; } = "";
    public Dictionary<string, string>? StatusFields { get; set; }
    public Dictionary<string, Dictionary<string, string>>? StatusFieldsI18n { get; set; }
    public bool Usable { get; set; }
    public string NativeProfile { get; set; } = "";
    public string BaselineProfile { get; set; } = "";
    public Dictionary<string, string>? OperatorI18n { get; set; }
    public Dictionary<string, string>? ProfileI18n { get; set; }
    public Dictionary<string, string>? StatusI18n { get; set; }
    public Dictionary<string, string>? NativeProfileI18n { get; set; }
}

public sealed class RowDto
{
    public ChoiceDto Choice { get; set; } = new();
    public string Label { get; set; } = "";
    public string Identifier { get; set; } = "";
    public string Country { get; set; } = "";
    public string Version { get; set; } = "";
    public string Cache { get; set; } = "";
    public Dictionary<string, string> Notes { get; set; } = new();
    public List<string> Recommended { get; set; } = new();
    public string Search { get; set; } = "";
    public string Compatibility { get; set; } = "";
    public bool Cached { get; set; }
    public string CacheWarning { get; set; } = "";
    public string Source { get; set; } = "";
    public string SourceShort { get; set; } = "";
    public string SourceIos { get; set; } = "";
    public string SourceBuild { get; set; } = "";
    public string DisplayIdentifier => string.IsNullOrEmpty(SourceShort)
        ? Identifier
        : Identifier + " · " + SourceShort;
}

public sealed class ExpertModeDto
{
    public bool Enabled { get; set; }
}

public sealed class CacheSummaryDto
{
    public int Total { get; set; }
    public int Cached { get; set; }
    public int Missing { get; set; }
    public int Errors { get; set; }
}

public sealed class UsbStatusDto
{
    public int Count { get; set; }
    public bool Changed { get; set; }
    public bool Mismatch { get; set; }
}

public sealed class ApnOperatorDto
{
    public string Id { get; set; } = "";
    public string Label { get; set; } = "";
    public string Text { get; set; } = "";
}

public sealed class ApnCountryDto
{
    public string Id { get; set; } = "";
    public string Label { get; set; } = "";
    public List<ApnOperatorDto> Operators { get; set; } = new();
}

public sealed class ApnDataDto
{
    public string Active { get; set; } = "";
    public bool Available { get; set; }
    public string Message { get; set; } = "";
    public string Prefix { get; set; } = "";
    public string Suffix { get; set; } = "";
    public List<ApnCountryDto> Countries { get; set; } = new();
}

public sealed class ViewData
{
    public DeviceDto Device { get; set; } = new();
    public Dictionary<string, SimLineDto> Lines { get; set; } = new();
    public List<RowDto> Rows { get; set; } = new();
    public CacheSummaryDto? CacheSummary { get; set; }
    public string Warning { get; set; } = "";
    public Dictionary<string, string>? WarningI18n { get; set; }
    public bool CatalogReady { get; set; }
    public int TestSyntheticRows { get; set; }
    public string ApnHelp { get; set; } = "";
    public ApnDataDto? Apn { get; set; }
}

public sealed class LanguageStateDto
{
    public string Language { get; set; } = "";
    public string ApnHelp { get; set; } = "";
    public ApnDataDto? Apn { get; set; }
    public List<RowDto>? Rows { get; set; }
}

public sealed class BindResultDto
{
    public int Code { get; set; }
    public OperationOutcomeDto Outcome { get; set; } = new();
}

public sealed class OperationOutcomeDto
{
    public string Status { get; set; } = "";
    public string Message { get; set; } = "";
    public string MessageKey { get; set; } = "";
    public Dictionary<string, string>? MessageArgs { get; set; }
    public Dictionary<string, string>? MessageI18n { get; set; }
    public Dictionary<string, Dictionary<string, string>>? MessageArgsI18n { get; set; }
}

public sealed class TranslateLogsDto
{
    public List<string> Texts { get; set; } = new();
}

public sealed class HelloDto
{
    public string AppVersion { get; set; } = "";
    public string WindowTitle { get; set; } = "";
    public string Engine { get; set; } = "";
    public string Python { get; set; } = "";
    public string Mode { get; set; } = "";
    public bool WritesEnabled { get; set; }
    public bool ExpertMode { get; set; }
    public string DataDir { get; set; } = "";
    public string CacheDir { get; set; } = "";
    public string LogsDir { get; set; } = "";
    public List<string> Methods { get; set; } = new();
    public Dictionary<string, string> ModelNames { get; set; } = new();
    public List<DeviceModelDto> DeviceModels { get; set; } = new();
    public string ApnHelp { get; set; } = "";
    public ApnDataDto? Apn { get; set; }
    public string Language { get; set; } = "";
}

public sealed class DeviceModelDto
{
    public string Product { get; set; } = "";
    public string Hardware { get; set; } = "";
    public string Name { get; set; } = "";
}

public sealed class AdapterMessage
{
    public string Type { get; set; } = "";
    public long Id { get; set; }
    public bool Success { get; set; }
    public string Code { get; set; } = "";
    public string ErrorCode { get; set; } = "";
    public string Message { get; set; } = "";
    public string RawMessage { get; set; } = "";
    public string Text { get; set; } = "";
    public string Raw { get; set; } = "";
    public string Nonce { get; set; } = "";
    public string Kind { get; set; } = "";
    public string Title { get; set; } = "";
    public string Instruction { get; set; } = "";
    public string Prompt { get; set; } = "";
    public string Summary { get; set; } = "";
    public string Transcript { get; set; } = "";
    public string RawSummary { get; set; } = "";
    public string RawTranscript { get; set; } = "";
    public Dictionary<string, string>? TitleI18n { get; set; }
    public Dictionary<string, string>? InstructionI18n { get; set; }
    public Dictionary<string, string>? SummaryI18n { get; set; }
    public Dictionary<string, string>? TranscriptI18n { get; set; }
    public Dictionary<string, ConfirmCardLangDto>? CardsI18n { get; set; }
    public int Done { get; set; }
    public int Total { get; set; }
    public int Ok { get; set; }
    public int Failed { get; set; }
    public JsonElement Data { get; set; }
}

public sealed class ConfirmInfo
{
    public string Nonce { get; set; } = "";
    public string Kind { get; set; } = "";
    public string Title { get; set; } = "";
    public string Instruction { get; set; } = "";
    public string Prompt { get; set; } = "";
    public string Summary { get; set; } = "";
    public string Transcript { get; set; } = "";
    public string RawSummary { get; set; } = "";
    public string RawTranscript { get; set; } = "";
    public Dictionary<string, string>? TitleI18n { get; set; }
    public Dictionary<string, string>? InstructionI18n { get; set; }
    public Dictionary<string, string>? SummaryI18n { get; set; }
    public Dictionary<string, string>? TranscriptI18n { get; set; }
    public Dictionary<string, ConfirmCardLangDto>? CardsI18n { get; set; }
    public CancellationToken Token { get; set; }
}

public sealed class ConfirmCardRowDto
{
    public string Note { get; set; } = "";
    public string Compatibility { get; set; } = "";
    public string CacheWarning { get; set; } = "";
}

public sealed class ConfirmCardLangDto
{
    public Dictionary<string, string> Lines { get; set; } = new();
    public Dictionary<string, ConfirmCardRowDto> Rows { get; set; } = new();
}

public sealed class ProgressInfo
{
    public int Done { get; init; }
    public int Total { get; init; }
    public int Ok { get; init; }
    public int Failed { get; init; }
}

public sealed class OperationResultDto
{
    public int Code { get; set; }
    public OperationOutcomeDto Outcome { get; set; } = new();
}

public sealed class ProfileDto
{
    public string Label { get; set; } = "";
    public Dictionary<string, string>? LabelI18n { get; set; }
    public string Identifier { get; set; } = "";
    public string Version { get; set; } = "";
    public string Compatibility { get; set; } = "";
    public Dictionary<string, string>? CompatibilityI18n { get; set; }
    public string Channel { get; set; } = "";
    public bool Legacy { get; set; }
}

public sealed class UpdatePlanItemDto
{
    public string Slot { get; set; } = "";
    public SimLineDto Line { get; set; } = new();
    public ProfileDto Profile { get; set; } = new();
    public List<string> Changes { get; set; } = new();
    public Dictionary<string, List<string>>? ChangesI18n { get; set; }
    public List<string> RawChanges { get; set; } = new();
}

public sealed class UpdatePlanDto
{
    public string PlanId { get; set; } = "";
    public List<UpdatePlanItemDto> Updates { get; set; } = new();
    public List<string> Blockers { get; set; } = new();
    public Dictionary<string, List<string>>? BlockersI18n { get; set; }
    public List<string> RawBlockers { get; set; } = new();
    public List<string> NoUpdate { get; set; } = new();
    public Dictionary<string, List<string>>? NoUpdateI18n { get; set; }
    public List<string> RawNoUpdate { get; set; } = new();
    public List<string> Warnings { get; set; } = new();
    public Dictionary<string, List<string>>? WarningsI18n { get; set; }
    public List<string> RawWarnings { get; set; } = new();
}

public sealed class RollbackPlanItemDto
{
    public string Slot { get; set; } = "";
    public SimLineDto Line { get; set; } = new();
    public ProfileDto Profile { get; set; } = new();
    public bool ResumeReset { get; set; }
}

public sealed class RollbackPlanDto
{
    public string PlanId { get; set; } = "";
    public List<RollbackPlanItemDto> Updates { get; set; } = new();
    public List<string> Blockers { get; set; } = new();
    public Dictionary<string, List<string>>? BlockersI18n { get; set; }
    public List<string> RawBlockers { get; set; } = new();
    public List<string> NoRollback { get; set; } = new();
    public Dictionary<string, List<string>>? NoRollbackI18n { get; set; }
    public List<string> RawNoRollback { get; set; } = new();
}

public sealed class FirmwareRecordDto
{
    public string Device { get; set; } = "";
    public string Version { get; set; } = "";
    public string Build { get; set; } = "";
    public string Released { get; set; } = "";
    public string Channel { get; set; } = "";
    public bool Ota { get; set; }
}

public sealed class FirmwareListDto
{
    public string Model { get; set; } = "";
    public List<FirmwareRecordDto> Rows { get; set; } = new();
}

public sealed class TargetDto
{
    public string Product { get; set; } = "";
    public string Hardware { get; set; } = "";
    public string Version { get; set; } = "";
    public string Build { get; set; } = "";
}

public sealed class TargetCacheDto
{
    public TargetDto Target { get; set; } = new();
    public CacheSummaryDto? Summary { get; set; }
}

public sealed class DownloadResultDto
{
    public int Done { get; set; }
    public int Total { get; set; }
    public int Ok { get; set; }
    public int Failed { get; set; }
    public bool Canceled { get; set; }
    public CacheSummaryDto? CacheSummary { get; set; }
    public TargetDto Target { get; set; } = new();
}

public sealed class CacheInventoryRowDto
{
    public string Product { get; set; } = "";
    public string Hardware { get; set; } = "";
    public string Build { get; set; } = "";
    public string Ios { get; set; } = "";
    public int Count { get; set; }
    public int? Total { get; set; }
    public int? Matched { get; set; }
    public string Note { get; set; } = "";
}

public sealed class CacheInventoryDto
{
    public List<CacheInventoryRowDto> Rows { get; set; } = new();
}

public sealed class SavedLogDto
{
    public string Text { get; set; } = "";
}

public sealed class CacheRowItem
{
    public CacheInventoryRowDto Row { get; init; } = new();
    public string Product => Row.Product;
    public string Hardware => Row.Hardware;
    public string Ios => Row.Ios;
    public string Build => Row.Build;
    public string OnDisk => Row.Count.ToString();
    public string InCatalog => Row.Total.HasValue ? $"{Row.Matched ?? 0} / {Row.Total}" : "—";
    public string Note => Row.Note;
}

public sealed class AdapterException : Exception
{
    public string Code { get; }
    public string ErrorCode { get; }
    public string RawMessage { get; }
    public AdapterException(string code, string message, string errorCode = "", string rawMessage = "") : base(message)
    {
        Code = code;
        ErrorCode = errorCode;
        RawMessage = rawMessage;
    }
}

public sealed class JournalEntry
{
    private static long _nextId;
    public long Id { get; init; } = System.Threading.Interlocked.Increment(ref _nextId);
    public string Text { get; init; } = "";
    public string Stamp { get; init; } = "";
    public string SourceText { get; init; } = "";
    public Func<string>? Rebuild { get; init; }
    public string Full => string.IsNullOrEmpty(Text) ? "" : $"[{Stamp}] {Text}";
    public string Compact => string.IsNullOrEmpty(Text) ? "" : (Stamp.Length >= 19 ? $"{Stamp.Substring(11, 8)}  {Text}" : Text);
}

public sealed class RowItem
{
    public RowDto Row { get; init; } = new();
    public string Star { get; init; } = "";
    public string Identifier => Row.Identifier;
    public string DisplayIdentifier => Row.DisplayIdentifier;
    public string Country => Row.Country;
    public string Version => Row.Version;
}

public sealed class LanguageOption
{
    public string Code { get; init; } = "";
    public string Label { get; init; } = "";
    public string Short { get; init; } = "";
}

public sealed class PrototypeArgs
{
    public bool Bench { get; set; }
    public string? EngineRoot { get; set; }
    public string? DataDir { get; set; }
    public string? CaptureUi { get; set; }
    public string? PerfBenchmark { get; set; }
    public int TestLargeRows { get; set; }
    public int TestLogFlood { get; set; }
    public int TestDelayMs { get; set; }
    public int TestCancelConfirmMs { get; set; }
    public int PerfInjectStallMs { get; set; }
    public int PerfBlockAppRenderMs { get; set; }
    public string TestScenario { get; set; } = "";
    public string TestBehaviours { get; set; } = "";
    public string TestRestartMode { get; set; } = "";
    public string TestResetAnswer { get; set; } = "";
    public string TestLogMode { get; set; } = "";
    public int TestAbsentNow { get; set; }
    public int TestDownloadDelayMs { get; set; }
    public bool SelfTest { get; set; }
    public string Theme { get; set; } = "";
    public string Lang { get; set; } = "";

    public static PrototypeArgs Parse(string[] args)
    {
        var result = new PrototypeArgs();
        for (int i = 0; i < args.Length; i++)
        {
            string arg = args[i];
            string Next()
            {
                if (i + 1 >= args.Length) throw new ArgumentException("Missing value for " + arg);
                return args[++i];
            }
            switch (arg)
            {
                case "--bench": result.Bench = true; break;
                case "--engine-root": result.EngineRoot = Next(); break;
                case "--data-dir": result.DataDir = Next(); break;
                case "--capture-ui": result.CaptureUi = Next(); break;
                case "--perf-benchmark": result.PerfBenchmark = Next(); break;
                case "--test-large-rows": result.TestLargeRows = int.Parse(Next()); break;
                case "--test-log-flood": result.TestLogFlood = int.Parse(Next()); break;
                case "--test-delay-ms": result.TestDelayMs = int.Parse(Next()); break;
                case "--test-cancel-confirm-ms": result.TestCancelConfirmMs = int.Parse(Next()); break;
                case "--perf-inject-stall-ms": result.PerfInjectStallMs = int.Parse(Next()); break;
                case "--perf-block-app-render-ms": result.PerfBlockAppRenderMs = int.Parse(Next()); break;
                case "--test-scenario": result.TestScenario = Next(); break;
                case "--test-behaviours": result.TestBehaviours = Next(); break;
                case "--test-restart-mode": result.TestRestartMode = Next(); break;
                case "--test-reset-answer": result.TestResetAnswer = Next(); break;
                case "--test-log-mode": result.TestLogMode = Next(); break;
                case "--test-absent-now": result.TestAbsentNow = int.Parse(Next()); break;
                case "--test-download-delay-ms": result.TestDownloadDelayMs = int.Parse(Next()); break;
                case "--theme": result.Theme = Next(); break;
                case "--lang": result.Lang = Next(); break;
                case "--self-test": result.SelfTest = true; break;
                default: throw new ArgumentException("Unknown argument: " + arg);
            }
        }
        return result;
    }
}
