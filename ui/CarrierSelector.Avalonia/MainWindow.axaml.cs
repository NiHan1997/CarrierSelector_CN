using System.Collections.ObjectModel;
using System.Diagnostics;
using System.Globalization;
using System.Text;
using System.Text.Json;
using Avalonia;
using Avalonia.Controls;
using Avalonia.Input;
using Avalonia.Input.Platform;
using Avalonia.Layout;
using Avalonia.Interactivity;
using Avalonia.LogicalTree;
using Avalonia.Media;
using Avalonia.Media.Imaging;
using Avalonia.Styling;
using Avalonia.Threading;
using Avalonia.VisualTree;

namespace CarrierSelector.Avalonia;

public partial class MainWindow : Window
{
    private static string Unchanged => Localizer.T("common.unchanged");
    private static readonly FontFamily MacUiFontFamily = new(
        "Helvetica Neue, Helvetica, Arial, sans-serif");
    private static readonly FontFamily WindowsUiFontFamily = new(
        "Segoe UI, Arial, sans-serif");
    private static readonly FontFamily LinuxUiFontFamily = new(
        "DejaVu Sans, Noto Sans, Liberation Sans, sans-serif");
    private const int MaxJournalEntries = 2000;
    private const int MaxPendingLogs = 5000;
    private const string SlotOne = "kOne";
    private const string SlotTwo = "kTwo";

    private readonly PrototypeArgs _args;
    private string _engineRoot = "";
    private string _dataDir = "";
    private AdapterClient? _adapter;
    private AppSettings _settings = new();
    private HelloDto? _hello;
    private string _mode = "real";
    private bool _busy;
    private bool _updatingCombos;
    private bool _journalFollow = true;
    private bool _suppressJournalFollow;
    private bool _autoScrolling;
    private bool _scrollToEndScheduled;
    private int _journalScrollToken;
    private double _journalAutoAnchorOffset;
    private bool _disposed;
    private bool _benchTempDir;
    private TargetDto? _downloadConfirmTarget;
    private string _currentPage = "Пакеты";
    private string _filterMode = "Рекомендации";
    private string _filterSlot = "kOne";
    private string _operationLabel = "";
    private OperationOutcomeDto? _lastOutcome;
    private ViewData? _view;
    private RowDto? _selectedRow;
    private readonly Dictionary<string, Bitmap?> _imageCache = new();
    private readonly object _imageLock = new();
    private Dictionary<string, Dictionary<string, RowDto>> _choiceMaps = CreateChoiceMaps();
    private readonly Dictionary<string, bool> _resetSelected = new() { [SlotOne] = false, [SlotTwo] = false };

    private static Dictionary<string, Dictionary<string, RowDto>> CreateChoiceMaps()
    {
        var shared = new Dictionary<string, RowDto>();
        return new Dictionary<string, Dictionary<string, RowDto>>
        {
            [SlotOne] = shared,
            [SlotTwo] = shared
        };
    }
    private List<string> _planItemsOne = new() { Unchanged };
    private List<string> _planItemsTwo = new() { Unchanged };

    private string _themeMode = "system";
    private string _pendingThemeMode = "system";
    private bool _expertMode;
    private string _language = "en";
    private bool _updatingLanguage;
    private bool _languageSyncPending;
    private bool _viewReadDiscardedForLanguage;
    private bool _syncFlushInProgress;
    private ApnDataDto? _apnData;
    private string _statusKey = "";
    private bool _statusDynamic;
    private bool _statusFromOutcome;
    private (string Name, object? Value)[] _statusArgs = Array.Empty<(string, object?)>();

    private readonly Dictionary<string, DeviceModelDto> _deviceModels = new();
    private readonly Dictionary<string, string> _modelHardware = new();
    private Dictionary<string, FirmwareRecordDto> _firmwareMap = new();
    private bool _updatingDownload;
    private bool _downloadInProgress;
    private bool _downloadCancelRequested;
    private ProgressInfo? _latestDownloadProgress;
    private int _downloadProgressScheduled;
    private readonly ObservableCollection<CacheRowItem> _cacheRows = new();
    private CacheRowItem? _selectedCacheRow;
    private string _savedLogText = "";
    private string _rawSavedLogText = "";
    private string _confirmKind = "adapter";
    private UpdatePlanDto? _activeUpdatePlan;
    private RollbackPlanDto? _activeRollbackPlan;
    private readonly HashSet<string> _planSelection = new();

    private string _apnRaw = "";
    private readonly List<string> _apnPrefix = new();
    private readonly List<string> _apnSuffix = new();
    private readonly Dictionary<string, Dictionary<string, string>> _apnGroups = new()
    {
        ["Россия"] = new Dictionary<string, string>(),
        ["Беларусь"] = new Dictionary<string, string>()
    };
    private readonly Dictionary<string, Button> _apnCountryButtons = new();
    private readonly Dictionary<string, Button> _apnOperatorButtons = new();
    private string _apnCountry = "Россия";
    private string _apnOperator = "";

    private sealed class PendingLog
    {
        public string Text { get; init; } = "";
        public string SourceText { get; init; } = "";
        public Func<string>? Rebuild { get; init; }
    }

    private readonly ObservableCollection<JournalEntry> _journal = new();
    private readonly object _logLock = new();
    private readonly Queue<PendingLog> _pendingLogs = new();
    private int _droppedLogs;
    private readonly DispatcherTimer _logTimer;
    private readonly DispatcherTimer _usbTimer;
    private bool _usbPollInFlight;
    private DateTime _nextUsbRefreshAt = DateTime.MinValue;

    private ScrollViewer? _journalScroller;
    private bool _journalScrollerAttached;
    private int _languageGeneration;
    private List<(int Start, string Key)> _journalPageAnchors = new();

    // Controls
    private Image _logoImage = null!, _aboutLogo = null!, _deviceImage = null!;
    private Button _navPackages = null!, _navReset = null!, _navDownload = null!, _navCache = null!,
        _navApn = null!, _navJournal = null!, _navSettings = null!, _navExpert = null!, _navAbout = null!;
    private readonly Dictionary<string, Button> _navButtons = new();
    private TextBlock _statusText = null!, _deviceLabel = null!;
    private Button _refreshButton = null!;
    private ComboBox _languageCombo = null!;
    private IAmdsEnvironment _amdsEnv = null!;
    private AmdsWorkflow _amdsWorkflow = null!;
    private AmdsProbeResult? _amdsProbe;
    private string _amdsPhaseKey = "";
    private long _amdsDone, _amdsTotal;
    private bool _amdsBusy;
    private bool _amdsLastSuccess;
    private bool _amdsRebootRequired;
    private string _amdsResultCode = "", _amdsResultDetail = "";
    private CancellationTokenSource? _amdsCts;
    private Button _amdsHelpButton = null!, _amdsAutoButton = null!, _amdsCancelButton = null!,
        _amdsPickButton = null!, _amdsCloseButton = null!;
    private Grid _amdsOverlay = null!;
    private StackPanel _amdsProgressPanel = null!;
    private ProgressBar _amdsProgressBar = null!;
    private TextBlock _amdsTitle = null!, _amdsStatusText = null!, _amdsResultText = null!,
        _amdsSourceLabel = null!, _amdsSourceUrl = null!, _amdsSourceNote = null!,
        _amdsPhaseText = null!, _amdsProgressText = null!, _amdsHintText = null!;
    private ListBox _journalList = null!, _rowsList = null!;
    private Control _pagePackages = null!;
    private Control _pageReset = null!, _pageDownload = null!, _pageCache = null!,
        _pageApn = null!, _pageJournal = null!, _pageSettings = null!, _pageExpert = null!, _pageAbout = null!;
    private readonly Dictionary<string, Control> _pages = new();
    private Border _simCard1 = null!, _simCard2 = null!;
    private TextBlock _simTitle1 = null!, _simTitle2 = null!, _simLabel1 = null!, _simLabel2 = null!;
    private TextBox _searchBox = null!;
    private ScrollViewer _packagesScroll = null!;
    private Grid _packagesContent = null!;
    private Border _catalogPanel = null!;
    private Button _modeRecommended = null!, _modeAll = null!, _slotSim1 = null!, _slotSim2 = null!;
    private Grid _filtersRow = null!;
    private TextBlock _tableSummary = null!, _rowNote = null!, _packagesTitle = null!;
    private Button _assignButton = null!, _bindButton = null!, _downloadAllButton = null!,
        _updateBindingsButton = null!, _rollbackBindingsButton = null!;
    private Grid _packageActionsGrid = null!;
    private ComboBox _planSim1 = null!, _planSim2 = null!;

    private Border _resetCard1 = null!, _resetCard2 = null!;
    private Button _resetSim1Button = null!, _resetSim2Button = null!, _resetSubmitButton = null!;
    private TextBlock _resetSim1Label = null!, _resetSim2Label = null!;

    private ComboBox _downloadModel = null!, _downloadFirmware = null!;
    private TextBox _downloadBoard = null!;
    private Button _downloadListButton = null!, _downloadCurrentButton = null!, _downloadCheckCacheButton = null!;
    private Button _downloadButton = null!, _downloadCancelButton = null!;
    private TextBlock _downloadCountTotal = null!, _downloadCountCached = null!,
        _downloadCountMissing = null!, _downloadCountErrors = null!, _downloadTargetText = null!,
        _downloadProgressLabel = null!;
    private Grid _downloadFooterGrid = null!;

    private ListBox _cacheList = null!;
    private Button _cacheRefreshButton = null!, _cacheFolderButton = null!, _cacheDeleteButton = null!,
        _cacheClearButton = null!;
    private TextBlock _cacheSummary = null!, _cacheInventorySummary = null!, _cacheTip = null!;
    private Grid _cacheFooterGrid = null!;

    private TextBlock _apnTitle = null!;
    private Button _apnCountryRussia = null!, _apnCountryBelarus = null!, _apnCopyButton = null!;
    private Grid _apnOperatorsGrid = null!;
    private TextBox _apnText = null!;

    private Button _journalSavedButton = null!, _journalCopyButton = null!, _journalFolderButton = null!;
    private TextBox _journalPageText = null!;
    private ScrollViewer? _journalPageScroller;
    private bool _journalPageScrollerAttached;
    private bool _journalPageFollow = true;
    private bool _journalPageAutoScrolling;
    private int _journalPageScrollToken;
    private double _journalPageAutoAnchorOffset;
    private double _journalPageOffsetY;

    private Button _themeSystem = null!, _themeLight = null!, _themeDark = null!, _settingsApplyButton = null!;
    private Button _expertOff = null!, _expertOn = null!;
    private TextBlock _expertStatus = null!;

    private TextBlock _aboutTitle = null!;
    private Button _aboutRepoButton = null!;

    private Grid _confirmOverlay = null!;
    private TextBlock _confirmTitle = null!, _confirmInstruction = null!, _confirmSummary = null!, _confirmDetails = null!;
    private StackPanel _confirmCardsHost = null!;
    private Border _confirmTranscriptPanel = null!;
    private TextBox _confirmTranscript = null!;
    private Button _confirmCancelButton = null!, _confirmAcceptButton = null!, _confirmDetailsButton = null!;
    private Dictionary<string, ChoiceDto>? _pendingBindChoices;
    private TaskCompletionSource<bool>? _confirmTcs;
    private ConfirmInfo? _pendingConfirm;
    private CancellationTokenRegistration _confirmRegistration;
    private int _injectedStallMs;

    public MainWindow() : this(new PrototypeArgs()) { }

    public MainWindow(PrototypeArgs args)
    {
        _args = args;
        InitializeComponent();
        BindControls();
        _injectedStallMs = args.PerfInjectStallMs;
        _logTimer = new DispatcherTimer { Interval = TimeSpan.FromMilliseconds(16) };
        _logTimer.Tick += (_, _) => DrainLogs();
        _usbTimer = new DispatcherTimer { Interval = TimeSpan.FromMilliseconds(750) };
        _usbTimer.Tick += OnUsbTimerTick;
        Opened += OnOpened;
        Closing += OnClosing;
        KeyDown += OnKeyDown;
        AddHandler(PointerPressedEvent, OnPreviewPointerPressed, RoutingStrategies.Tunnel);
        SizeChanged += (_, _) => { _packagesHeightDirty = true; UpdateAdaptiveLayouts(); };
        WireStaticUi();
    }

    private void OnPreviewPointerPressed(object? sender, PointerPressedEventArgs e)
    {
        if (_injectedStallMs > 0) Thread.Sleep(_injectedStallMs);
    }

    internal int PendingLogCount
    {
        get { lock (_logLock) return _pendingLogs.Count; }
    }

    private T C<T>(string name) where T : Control =>
        this.FindControl<T>(name) ?? throw new InvalidOperationException("Control not found: " + name);

    private void BindControls()
    {
        _logoImage = C<Image>("LogoImage");
        _aboutLogo = C<Image>("AboutLogo");
        _deviceImage = C<Image>("DeviceImage");
        _deviceLabel = C<TextBlock>("DeviceLabel");
        _statusText = C<TextBlock>("StatusText");
        _refreshButton = C<Button>("RefreshButton");
        _languageCombo = C<ComboBox>("LanguageCombo");
        _amdsHelpButton = C<Button>("AmdsHelpButton");
        _amdsOverlay = C<Grid>("AmdsOverlay");
        _amdsTitle = C<TextBlock>("AmdsTitle");
        _amdsStatusText = C<TextBlock>("AmdsStatusText");
        _amdsResultText = C<TextBlock>("AmdsResultText");
        _amdsSourceLabel = C<TextBlock>("AmdsSourceLabel");
        _amdsSourceUrl = C<TextBlock>("AmdsSourceUrl");
        _amdsSourceNote = C<TextBlock>("AmdsSourceNote");
        _amdsAutoButton = C<Button>("AmdsAutoButton");
        _amdsProgressPanel = C<StackPanel>("AmdsProgressPanel");
        _amdsProgressBar = C<ProgressBar>("AmdsProgressBar");
        _amdsPhaseText = C<TextBlock>("AmdsPhaseText");
        _amdsProgressText = C<TextBlock>("AmdsProgressText");
        _amdsCancelButton = C<Button>("AmdsCancelButton");
        _amdsPickButton = C<Button>("AmdsPickButton");
        _amdsHintText = C<TextBlock>("AmdsHintText");
        _amdsCloseButton = C<Button>("AmdsCloseButton");
        _journalList = C<ListBox>("JournalList");
        _rowsList = C<ListBox>("RowsList");
        _navPackages = C<Button>("NavPackages");
        _navReset = C<Button>("NavReset");
        _navDownload = C<Button>("NavDownload");
        _navCache = C<Button>("NavCache");
        _navApn = C<Button>("NavApn");
        _navJournal = C<Button>("NavJournal");
        _navSettings = C<Button>("NavSettings");
        _navExpert = C<Button>("NavExpert");
        _navAbout = C<Button>("NavAbout");
        _navButtons["Пакеты"] = _navPackages;
        _navButtons["Сброс привязок"] = _navReset;
        _navButtons["Загрузка пакетов"] = _navDownload;
        _navButtons["Управление кешем"] = _navCache;
        _navButtons["APN и MMS"] = _navApn;
        _navButtons["Журнал операций"] = _navJournal;
        _navButtons["Настройки"] = _navSettings;
        _navButtons["Экспертный режим"] = _navExpert;
        _navButtons["О программе"] = _navAbout;
        _pagePackages = C<Control>("PagePackages");
        _pageReset = C<Control>("PageReset");
        _pageDownload = C<Control>("PageDownload");
        _pageCache = C<Control>("PageCache");
        _pageApn = C<Control>("PageApn");
        _pageJournal = C<Control>("PageJournal");
        _pageSettings = C<Control>("PageSettings");
        _pageExpert = C<Control>("PageExpert");
        _pageAbout = C<Control>("PageAbout");
        _pages["Пакеты"] = _pagePackages;
        _pages["Сброс привязок"] = _pageReset;
        _pages["Загрузка пакетов"] = _pageDownload;
        _pages["Управление кешем"] = _pageCache;
        _pages["APN и MMS"] = _pageApn;
        _pages["Журнал операций"] = _pageJournal;
        _pages["Настройки"] = _pageSettings;
        _pages["Экспертный режим"] = _pageExpert;
        _pages["О программе"] = _pageAbout;
        _simCard1 = C<Border>("SimCard1");
        _simCard2 = C<Border>("SimCard2");
        _simTitle1 = C<TextBlock>("SimTitle1");
        _simTitle2 = C<TextBlock>("SimTitle2");
        _simLabel1 = C<TextBlock>("SimLabel1");
        _simLabel2 = C<TextBlock>("SimLabel2");
        _searchBox = C<TextBox>("SearchBox");
        _packagesScroll = C<ScrollViewer>("PackagesScroll");
        _packagesContent = C<Grid>("PackagesContent");
        _catalogPanel = C<Border>("CatalogPanel");
        _modeRecommended = C<Button>("ModeRecommended");
        _modeAll = C<Button>("ModeAll");
        _slotSim1 = C<Button>("SlotSim1");
        _slotSim2 = C<Button>("SlotSim2");
        _filtersRow = C<Grid>("FiltersRow");
        _tableSummary = C<TextBlock>("TableSummary");
        _rowNote = C<TextBlock>("RowNote");
        _packagesTitle = C<TextBlock>("PackagesTitle");
        _assignButton = C<Button>("AssignButton");
        _bindButton = C<Button>("BindButton");
        _planSim1 = C<ComboBox>("PlanSim1");
        _planSim2 = C<ComboBox>("PlanSim2");
        _downloadAllButton = C<Button>("DownloadAllButton");
        _updateBindingsButton = C<Button>("UpdateBindingsButton");
        _rollbackBindingsButton = C<Button>("RollbackBindingsButton");
        _packageActionsGrid = C<Grid>("PackageActionsGrid");
        _resetCard1 = C<Border>("ResetCard1");
        _resetCard2 = C<Border>("ResetCard2");
        _resetSim1Button = C<Button>("ResetSim1Button");
        _resetSim2Button = C<Button>("ResetSim2Button");
        _resetSim1Label = C<TextBlock>("ResetSim1Label");
        _resetSim2Label = C<TextBlock>("ResetSim2Label");
        _resetSubmitButton = C<Button>("ResetSubmitButton");
        _downloadModel = C<ComboBox>("DownloadModel");
        _downloadFirmware = C<ComboBox>("DownloadFirmware");
        _downloadBoard = C<TextBox>("DownloadBoard");
        _downloadListButton = C<Button>("DownloadListButton");
        _downloadCurrentButton = C<Button>("DownloadCurrentButton");
        _downloadCheckCacheButton = C<Button>("DownloadCheckCacheButton");
        _downloadButton = C<Button>("DownloadButton");
        _downloadCancelButton = C<Button>("DownloadCancelButton");
        _downloadCountTotal = C<TextBlock>("DownloadCountTotal");
        _downloadCountCached = C<TextBlock>("DownloadCountCached");
        _downloadCountMissing = C<TextBlock>("DownloadCountMissing");
        _downloadCountErrors = C<TextBlock>("DownloadCountErrors");
        _downloadTargetText = C<TextBlock>("DownloadTargetText");
        _downloadProgressLabel = C<TextBlock>("DownloadProgressLabel");
        _downloadFooterGrid = C<Grid>("DownloadFooterGrid");
        _cacheRefreshButton = C<Button>("CacheRefreshButton");
        _cacheFolderButton = C<Button>("CacheFolderButton");
        _cacheDeleteButton = C<Button>("CacheDeleteButton");
        _cacheClearButton = C<Button>("CacheClearButton");
        _cacheSummary = C<TextBlock>("CacheSummary");
        _cacheInventorySummary = C<TextBlock>("CacheInventorySummary");
        _cacheTip = C<TextBlock>("CacheTip");
        _cacheList = C<ListBox>("CacheList");
        _cacheFooterGrid = C<Grid>("CacheFooterGrid");
        _apnTitle = C<TextBlock>("ApnTitle");
        _apnCountryRussia = C<Button>("ApnCountryRussia");
        _apnCountryBelarus = C<Button>("ApnCountryBelarus");
        _apnOperatorsGrid = C<Grid>("ApnOperatorsGrid");
        _apnText = C<TextBox>("ApnText");
        _apnCopyButton = C<Button>("ApnCopyButton");
        _journalSavedButton = C<Button>("JournalSavedButton");
        _journalCopyButton = C<Button>("JournalCopyButton");
        _journalFolderButton = C<Button>("JournalFolderButton");
        _journalPageText = C<TextBox>("JournalPageText");
        _themeSystem = C<Button>("ThemeSystem");
        _themeLight = C<Button>("ThemeLight");
        _themeDark = C<Button>("ThemeDark");
        _settingsApplyButton = C<Button>("SettingsApplyButton");
        _expertOff = C<Button>("ExpertOff");
        _expertOn = C<Button>("ExpertOn");
        _expertStatus = C<TextBlock>("ExpertStatus");
        _aboutTitle = C<TextBlock>("AboutTitle");
        _aboutRepoButton = C<Button>("AboutRepoButton");
        _confirmOverlay = C<Grid>("ConfirmOverlay");
        _confirmTitle = C<TextBlock>("ConfirmTitle");
        _confirmInstruction = C<TextBlock>("ConfirmInstruction");
        _confirmSummary = C<TextBlock>("ConfirmSummary");
        _confirmDetails = C<TextBlock>("ConfirmDetails");
        _confirmCardsHost = C<StackPanel>("ConfirmCardsHost");
        _confirmTranscriptPanel = C<Border>("ConfirmTranscriptPanel");
        _confirmTranscript = C<TextBox>("ConfirmTranscript");
        _confirmCancelButton = C<Button>("ConfirmCancelButton");
        _confirmAcceptButton = C<Button>("ConfirmAcceptButton");
        _confirmDetailsButton = C<Button>("ConfirmDetailsButton");
    }

    private void WireStaticUi()
    {
        _journalList.ItemsSource = _journal;
        _cacheList.ItemsSource = _cacheRows;
        _filtersRow.SizeChanged += (_, _) => UpdateFiltersLayout();
        _packagesScroll.SizeChanged += (_, _) => UpdatePackagesContentHeight();
        LayoutUpdated += (_, _) =>
        {
            if (!_packagesHeightDirty) return;
            _packagesHeightDirty = false;
            UpdatePackagesContentHeight();
        };
        _packageActionsGrid.SizeChanged += (_, _) => UpdatePackageActionsLayout();
        _downloadFooterGrid.SizeChanged += (_, _) => UpdateDownloadFooterLayout();
        _cacheFooterGrid.SizeChanged += (_, _) => UpdateCacheFooterLayout();
        CacheHeader.SizeChanged += (_, _) => UpdateCacheTableLayout();
        _journalList.Loaded += (_, _) =>
        {
            AttachJournalScroller();
            if (_journalScroller is not null && _journalFollow) ScheduleJournalFollow();
        };
        _journalPageText.Loaded += (_, _) => AttachJournalPageScroller();
    }

    private static readonly (string Code, string LabelKey, string ShortKey)[] LanguageEntries =
    {
        ("en", "language.english", "language.short.en"),
        ("ru", "language.russian", "language.short.ru"),
        ("zh", "language.chinese", "language.short.zh")
    };

    private void UpdateLanguageCombo()
    {
        if (_languageCombo is null) return;
        _updatingLanguage = true;
        try
        {
            var items = LanguageEntries.Select(entry => new LanguageOption
            {
                Code = entry.Code,
                Label = Localizer.T(entry.LabelKey),
                Short = Localizer.T(entry.ShortKey)
            }).ToList();
            _languageCombo.ItemsSource = items;
            _languageCombo.SelectedItem = items.FirstOrDefault(item => item.Code == _language);
        }
        finally { _updatingLanguage = false; }
    }

    private static readonly Dictionary<string, string> DynamicTooltipKeys = new(StringComparer.Ordinal)
    {
        ["cache.header_model"] = "cache.tip_model",
        ["cache.header_disk"] = "cache.tip_disk",
        ["cache.header_catalog"] = "cache.tip_catalog"
    };

    private void LocalizeTree(ILogical root)
    {
        foreach (var logical in root.GetLogicalDescendants())
        {
            if (logical is not Control control) continue;
            if (control.Tag is not string tag || !tag.StartsWith("i18n:", StringComparison.Ordinal)) continue;
            string key = tag.Substring("i18n:".Length);
            if (control is TextBlock textBlock)
            {
                if (ReferenceEquals(textBlock, _statusText)) continue;
                textBlock.Text = Localizer.T(key);
                if (DynamicTooltipKeys.TryGetValue(key, out var tipKey))
                    ToolTip.SetTip(textBlock, Localizer.T(tipKey));
            }
            else if (control is Button button) button.Content = Localizer.T(key);
        }
        if (root is TextBlock selfText && selfText.Tag is string selfTag &&
            selfTag.StartsWith("i18n:", StringComparison.Ordinal))
            selfText.Text = Localizer.T(selfTag.Substring("i18n:".Length));
    }

    private FontFamily ResolveUiFontFamily()
    {
        if (OperatingSystem.IsMacOS()) return MacUiFontFamily;
        if (OperatingSystem.IsWindows()) return WindowsUiFontFamily;
        return LinuxUiFontFamily;
    }

    private void ApplyLanguage()
    {
        FontFamily = ResolveUiFontFamily();
        LocalizeTree(this);
        string title = Localizer.T("app.window_title");
        Title = title + (_mode == "bench" ? Localizer.T("app.bench_suffix") : "");
        if (_aboutTitle is not null) _aboutTitle.Text = title;
        UpdateLanguageCombo();
        UpdateThemeButtons();
        UpdateExpertButtons();
        bool showRuOnly = _language == "ru";
        _modeRecommended.IsVisible = showRuOnly;
        if (_navApn is not null) _navApn.IsVisible = showRuOnly;
        if (!showRuOnly && _filterMode == "Рекомендации") _filterMode = "Все пакеты";
        if (!showRuOnly && _currentPage == "APN и MMS")
        {
            if (_pendingConfirm is not null || (_busy && _operationLabel == "Привязка пакетов"))
            {
                SetActivePageVisuals("Пакеты");
                Dispatcher.UIThread.Post(UpdatePackagesContentHeight, DispatcherPriority.Loaded);
            }
            else
            {
                ShowPage("Пакеты");
            }
        }
        ApplyViewLanguageMaps();
        UpdateChoiceButtons();
        RefreshLocalizedDynamicLabels();
        RefreshPendingConfirmLanguage();
        ApplyAmdsUi();
        if (!string.IsNullOrEmpty(_statusKey))
        {
            ApplyStatusFromKey();
        }
        else if (_statusDynamic && _statusFromOutcome && _lastOutcome is not null)
        {
            _statusText.Text = "● " + LocalizedOutcomeMessage(_lastOutcome);
        }
        else if (!_statusDynamic)
        {
            _statusText.Text = Localizer.T("status.connect_prompt");
        }
        _packagesHeightDirty = true;
        UpdateAdaptiveLayouts();
    }

    private static string ChoiceKey(ChoiceDto? choice) => choice is null
        ? ""
        : $"{choice.Identifier}\u001f{choice.Version}\u001f{choice.Path}";

    private void RelocalizeDisplayedRowsPreservingSelection()
    {
        if (_view is null || _rowsList is null) return;
        string selectedKey = ChoiceKey(_selectedRow?.Choice);
        RenderRows();
        if (string.IsNullOrEmpty(selectedKey)) return;
        if (_rowsList.ItemsSource is not IEnumerable<RowItem> items) return;
        var match = items.FirstOrDefault(item => ChoiceKey(item.Row.Choice) == selectedKey);
        if (match is null) return;
        _rowsList.SelectedItem = match;
        OnRowSelectionChanged(_rowsList, null!);
    }

    private void RefreshLocalizedDynamicLabels()
    {
        if (_view is null)
        {
            _tableSummary.Text = Localizer.T("packages.no_fresh_catalog");
            _rowNote.Text = "";
            _deviceLabel.Text = Localizer.T("device.no_fresh");
            _simTitle1.Text = "SIM 1";
            _simTitle2.Text = "SIM 2";
            _simLabel1.Text = Localizer.T("device.no_fresh_short");
            _simLabel2.Text = Localizer.T("device.no_fresh_short");
            _assignButton.Content = Localizer.F("packages.assign_sim",
                ("number", _filterSlot == SlotOne ? 1 : 2));
        }
        else
        {
            var d = _view.Device;
            if (string.IsNullOrEmpty(d.Product))
                _deviceLabel.Text = Localizer.T("device.no_fresh");
            else
            {
                string name = string.IsNullOrEmpty(d.Name) ? d.Product : d.Name;
                string connected = Localizer.F("device.connected_block", ("board", d.Hardware));
                _deviceLabel.Text = $"{name}\n{d.Product}\niOS {d.Version} ({d.Build})\n{connected}";
            }
            for (int i = 1; i <= 2; i++)
            {
                string slot = i == 1 ? SlotOne : SlotTwo;
                bool has = _view.Lines.TryGetValue(slot, out var line) && line is not null;
                TextBlock titleBlock = i == 1 ? _simTitle1 : _simTitle2;
                TextBlock labelBlock = i == 1 ? _simLabel1 : _simLabel2;
                titleBlock.Text = has ? Localizer.F("common.sim_operator", ("number", i), ("operator", LocalizedLineOperator(line)))
                    : Localizer.F("common.sim", ("number", i));
                labelBlock.Text = has
                    ? Localizer.F("device.sim_line", ("profile", LocalizedLineProfile(line)), ("version", line!.Version),
                        ("status", LocalizedLineStatus(line)), ("mcc", line.Mcc), ("mnc", line.Mnc))
                    : Localizer.T("device.line_not_found");
            }
            int shown = (_rowsList.ItemsSource as IEnumerable<RowItem>)?.Count() ?? 0;
            _tableSummary.Text = Localizer.F("packages.shown", ("shown", shown), ("total", _view.Rows.Count));
            _assignButton.Content = Localizer.F("packages.assign_sim",
                ("number", _filterSlot == SlotOne ? 1 : 2));
            if (_selectedRow is null) _rowNote.Text = Localizer.T("packages.select_hint");
        }
        UpdateResetCards();
        UpdateCacheSummary();
        UpdateCacheTip();
        UpdateCacheInventorySummary();
        if (SelectedDownloadTarget() is null)
        {
            _downloadTargetText.Text = Localizer.T("download.not_checked");
            if (!_downloadInProgress) _downloadProgressLabel.Text = Localizer.T("download.not_started");
        }
        UpdateDownloadCounts(_view?.CacheSummary);
        UpdateApnPage();
        if (_currentPage == "Журнал операций") UpdateJournalPageText();
    }

    private void UpdateCacheInventorySummary()
    {
        if (_cacheInventorySummary is null) return;
        if (_cacheRows.Count == 0)
        {
            _cacheInventorySummary.Text = Localizer.T("cache.not_loaded");
            return;
        }
        int records = _cacheRows.Sum(row => row.Row.Count);
        _cacheInventorySummary.Text = Localizer.F("cache.inventory_summary",
            ("sets", _cacheRows.Count), ("records", records));
    }

    private async void OnLanguageChanged(object? sender, SelectionChangedEventArgs e)
    {
        if (_updatingLanguage || _languageCombo is null) return;
        if (_languageCombo.SelectedItem is not LanguageOption option || option.Code == _language) return;
        await ChangeLanguageAsync(option.Code, persist: true);
    }

    private async Task ChangeLanguageAsync(string code, bool persist)
    {
        string selected = Localizer.SetLanguage(code);
        if (selected == _language && !persist) return;
        int generation = ++_languageGeneration;
        _language = selected;
        if (persist) _settings.SaveLanguage(_language);
        _adapter?.SetLanguageArgument(_language);
        ApplyLanguage();
        RetranslateJournalEntries(null);
        if (_adapter is null) return;
        if (_busy || _pendingConfirm is not null)
        {
            if (_adapter.HasActiveReader)
            {
                _languageSyncPending = true;
                await SyncLanguageWhilePendingAsync(generation);
                if (generation == _languageGeneration && !_busy && _pendingConfirm is null)
                    await FlushPendingSyncAsync();
            }
            else
            {
                await SyncLanguageWithAdapterAsync(generation);
            }
            return;
        }
        await SyncLanguageWithAdapterAsync(generation);
    }

    private void DrainAllPendingLogs()
    {
        for (int guard = 0; guard < 2000 && PendingLogCount > 0; guard++) DrainLogs();
    }

    private async Task SyncLanguageWhilePendingAsync(int generation)
    {
        if (_adapter is null) return;
        try
        {
            DrainAllPendingLogs();
            var state = await _adapter.CallBackgroundAsync<LanguageStateDto>("set_language", new { language = _language });
            if (generation != _languageGeneration) return;
            if (state is not null) ApplyLanguageState(state, generation);
            ApplyViewLanguageMaps();
            RelocalizeDisplayedRowsPreservingSelection();
            RefreshLocalizedDynamicLabels();
            RefreshPendingConfirmLanguage();
            RetranslateJournalEntries(null);
            if (!string.IsNullOrEmpty(_rawSavedLogText) || !string.IsNullOrEmpty(_savedLogText))
            {
                await RetranslateSavedLogWhileBusyAsync(generation);
                if (generation != _languageGeneration) return;
            }
            await RetranslateJournalAsync(background: true, generation: generation);
            if (generation != _languageGeneration) return;
            UpdateJournalPageText();
        }
        catch (Exception) { }
    }

    private async Task SyncLanguageWithAdapterAsync(int generation)
    {
        if (_adapter is null) return;
        try
        {
            var state = await _adapter.CallAsync<LanguageStateDto>("set_language", new { language = _language });
            if (generation != _languageGeneration) return;
            ApplyLanguageState(state, generation);
            if (_view is not null) await RefreshViewFromSnapshotAsync(generation);
            else
            {
                UpdateApnPage();
                UpdateControls();
            }
            if (generation != _languageGeneration) return;
            RetranslateJournalEntries(null);
            await RetranslateJournalAsync(generation: generation);
            if (generation != _languageGeneration) return;
            if (!string.IsNullOrEmpty(_savedLogText))
            {
                try
                {
                    string? pageAnchor = (!_journalPageFollow && _currentPage == "Журнал операций")
                        ? FirstVisibleJournalPageAnchorKey() : null;
                    var saved = await _adapter.CallAsync<SavedLogDto>("saved_log", new { });
                    if (generation != _languageGeneration) return;
                    _savedLogText = saved.Text ?? "";
                    _rawSavedLogText = _savedLogText;
                    UpdateJournalPageText(anchorKey: pageAnchor);
                }
                catch (Exception) { }
            }
        }
        catch (AdapterException ex)
        {
            string message = LocalizeAdapterError(ex);
            SetStatus(message, "error");
            LogAdapterError(ex);
        }
    }

    private static bool ContainsCyrillic(string? text)
    {
        if (string.IsNullOrEmpty(text)) return false;
        foreach (char ch in text)
        {
            if ((ch >= '\u0400' && ch <= '\u04FF') || ch == '\u0401' || ch == '\u0451')
                return true;
        }
        return false;
    }

    private async Task RetranslateSavedLogWhileBusyAsync(int generation)
    {
        if (string.IsNullOrEmpty(_rawSavedLogText) && !string.IsNullOrEmpty(_savedLogText))
            _rawSavedLogText = _savedLogText;
        if (string.IsNullOrEmpty(_rawSavedLogText)) return;
        string? pageAnchor = (!_journalPageFollow && _currentPage == "Журнал операций")
            ? FirstVisibleJournalPageAnchorKey() : null;
        string snapshot = _rawSavedLogText;
        if (_language == "ru")
        {
            _savedLogText = snapshot;
            UpdateJournalPageText(anchorKey: pageAnchor);
            return;
        }
        bool hadCyrillic = ContainsCyrillic(snapshot);
        if (hadCyrillic)
        {
            _savedLogText = Localizer.T("journal.saved_loaded_status");
            UpdateJournalPageText(anchorKey: pageAnchor);
        }
        if (_adapter is null) return;
        try
        {
            var lines = snapshot.Replace("\r\n", "\n").Split('\n');
            var payload = new { texts = lines, language = _language };
            var translated = _adapter.HasActiveReader
                ? await _adapter.CallBackgroundAsync<TranslateLogsDto>("translate_logs", payload)
                : await _adapter.CallAsync<TranslateLogsDto>("translate_logs", payload);
            if (generation != _languageGeneration) return;
            if (translated?.Texts is not null && translated.Texts.Count == lines.Length)
            {
                _savedLogText = string.Join("\n", translated.Texts);
                UpdateJournalPageText(anchorKey: pageAnchor);
            }
        }
        catch (Exception)
        {
            if (generation == _languageGeneration && _language != "ru" && hadCyrillic)
            {
                _savedLogText = Localizer.T("journal.saved_loaded_status");
                UpdateJournalPageText(anchorKey: pageAnchor);
            }
        }
    }

    private const int TranslateBatchByteBudget = 768 * 1024;

    internal static List<List<(JournalEntry Entry, string Text)>> BuildTranslateBatches(
        IEnumerable<(JournalEntry Entry, string Text)> items)
    {
        var batches = new List<List<(JournalEntry Entry, string Text)>>();
        var current = new List<(JournalEntry Entry, string Text)>();
        int bytes = 256;
        foreach (var item in items)
        {
            int itemBytes;
            try { itemBytes = JsonSerializer.SerializeToUtf8Bytes(item.Text).Length + 2; }
            catch (Exception) { itemBytes = item.Text.Length * 6 + 2; }
            if (itemBytes + 256 > TranslateBatchByteBudget) continue;
            if (current.Count > 0 && bytes + itemBytes > TranslateBatchByteBudget)
            {
                batches.Add(current);
                current = new List<(JournalEntry Entry, string Text)>();
                bytes = 256;
            }
            current.Add(item);
            bytes += itemBytes;
        }
        if (current.Count > 0) batches.Add(current);
        return batches;
    }

    private async Task RetranslateJournalAsync(bool background = false, int? generation = null)
    {
        DrainAllPendingLogs();
        if (_journal.Count == 0 || _disposed) return;
        var pending = new List<(JournalEntry Entry, string Text)>();
        foreach (var entry in _journal)
        {
            if (!string.IsNullOrEmpty(entry.SourceText))
                pending.Add((entry, entry.SourceText));
        }
        Dictionary<long, string>? translated = null;
        if (_adapter is not null && pending.Count > 0)
        {
            foreach (var batch in BuildTranslateBatches(pending))
            {
                if (generation is int before && before != _languageGeneration) return;
                try
                {
                    var texts = batch.Select(item => item.Text).ToList();
                    var data = background
                        ? await _adapter.CallBackgroundAsync<TranslateLogsDto>("translate_logs", new { texts })
                        : await _adapter.CallAsync<TranslateLogsDto>("translate_logs", new { texts });
                    if (generation is int after && after != _languageGeneration) return;
                    if (data?.Texts is null || data.Texts.Count != batch.Count) continue;
                    translated ??= new Dictionary<long, string>();
                    for (int i = 0; i < batch.Count; i++)
                        translated[batch[i].Entry.Id] = data.Texts[i];
                }
                catch (Exception) { }
            }
        }
        if (generation is int final && final != _languageGeneration) return;
        RetranslateJournalEntries(translated);
    }

    private void RetranslateJournalEntries(Dictionary<long, string>? translatedRaw)
    {
        if (_journal.Count == 0 || _disposed) return;
        bool changed = false;
        int listAnchor = _journalFollow ? -1 : FirstVisibleJournalIndex();
        string? pageAnchor = (_journalPageFollow || _currentPage != "Журнал операций")
            ? null : FirstVisibleJournalPageAnchorKey();
        var replacements = new List<(int Index, JournalEntry Entry)>();
        for (int index = 0; index < _journal.Count; index++)
        {
            var entry = _journal[index];
            string text = entry.Text;
            if (entry.Rebuild is not null)
            {
                try { text = entry.Rebuild(); } catch (Exception) { text = entry.Text; }
            }
            else if (!string.IsNullOrEmpty(entry.SourceText) && translatedRaw is not null &&
                     translatedRaw.TryGetValue(entry.Id, out string? localized))
            {
                text = localized;
            }
            if (!string.Equals(text, entry.Text, StringComparison.Ordinal))
            {
                replacements.Add((index, new JournalEntry
                {
                    Id = entry.Id, Stamp = entry.Stamp, Text = text,
                    SourceText = entry.SourceText, Rebuild = entry.Rebuild
                }));
            }
        }
        if (replacements.Count == 0) return;
        var scroller = _journalScroller;
        bool follow = _journalFollow;
        double offset = scroller?.Offset.Y ?? 0;
        bool pageFollow = _journalPageFollow;
        double pageOffset = _journalPageOffsetY;
        bool pageAuto = _journalPageAutoScrolling;
        _suppressJournalFollow = true;
        try
        {
            foreach (var (index, entry) in replacements)
            {
                _journal[index] = entry;
                changed = true;
            }
        }
        finally
        {
            if (!changed) _suppressJournalFollow = false;
        }
        if (!changed) return;
        UpdateJournalPageText();
        Dispatcher.UIThread.Post(() =>
        {
            bool anchoredList = false;
            try
            {
                if (_journalScroller is not null)
                {
                    if (!follow && listAnchor >= 0 && listAnchor < _journal.Count)
                    {
                        RestoreJournalListAnchor(listAnchor);
                        anchoredList = true;
                    }
                    else
                    {
                        double max = Math.Max(0, _journalScroller.Extent.Height - _journalScroller.Viewport.Height);
                        double target = follow ? max : Math.Min(offset, max);
                        _journalScroller.Offset = new Vector(0, target);
                        _journalAutoAnchorOffset = target;
                    }
                }
                _journalFollow = follow;
                if (_journalPageScroller is not null)
                {
                    if (!pageFollow && pageAnchor is not null && _journalPageAnchors.Any(a => a.Key == pageAnchor))
                    {
                        RestoreJournalPageAnchor(pageAnchor);
                    }
                    else
                    {
                        double max = Math.Max(0, _journalPageScroller.Extent.Height - _journalPageScroller.Viewport.Height);
                        double target = pageFollow ? max : Math.Min(pageOffset, max);
                        _journalPageScroller.Offset = new Vector(0, target);
                        _journalPageOffsetY = target;
                        _journalPageAutoAnchorOffset = target;
                    }
                    _journalPageAutoScrolling = pageAuto;
                }
                _journalPageFollow = pageFollow;
            }
            finally
            {
                if (!anchoredList) _suppressJournalFollow = false;
            }
            if (follow) ScheduleJournalFollow();
        }, DispatcherPriority.Background);
    }

    private int FirstVisibleJournalIndex()
    {
        if (_journalScroller is null || _journal.Count == 0) return -1;
        try
        {
            double viewportBottom = _journalScroller.Viewport.Height;
            int best = -1;
            double bestTop = double.MaxValue;
            foreach (var container in _journalList.GetVisualDescendants().OfType<ListBoxItem>())
            {
                if (container.DataContext is not JournalEntry entry) continue;
                int index = _journal.IndexOf(entry);
                if (index < 0) continue;
                var position = container.TranslatePoint(new Point(0, 0), _journalScroller);
                if (position is null) continue;
                double top = position.Value.Y;
                double bottom = top + container.Bounds.Height;
                if (bottom <= 0.5 || top >= viewportBottom - 0.5) continue;
                if (top < bestTop) { bestTop = top; best = index; }
            }
            return best;
        }
        catch (Exception) { return -1; }
    }

    private void RestoreJournalListAnchor(int index)
    {
        if (_journalScroller is null || index < 0 || index >= _journal.Count) return;
        _journalList.ScrollIntoView(index);
        Dispatcher.UIThread.Post(() =>
        {
            try
            {
                if (_journalScroller is null) return;
                var container = _journalList.ContainerFromIndex(index);
                if (container is null) return;
                var position = container.TranslatePoint(new Point(0, 0), _journalScroller);
                if (position is null) return;
                double max = Math.Max(0, _journalScroller.Extent.Height - _journalScroller.Viewport.Height);
                double target = Math.Clamp(_journalScroller.Offset.Y + position.Value.Y, 0, max);
                _journalScroller.Offset = new Vector(0, target);
                _journalAutoAnchorOffset = target;
            }
            finally
            {
                _suppressJournalFollow = false;
            }
        }, DispatcherPriority.Background);
    }

    private string? FirstVisibleJournalPageAnchorKey()
    {
        if (_journalPageScroller is null || _journalPageAnchors.Count == 0) return null;
        try
        {
            var presenter = _journalPageText.GetVisualDescendants()
                .OfType<global::Avalonia.Controls.Presenters.TextPresenter>().FirstOrDefault();
            var layout = presenter?.TextLayout;
            if (layout is null) return null;
            double offset = _journalPageScroller.Offset.Y;
            double top = 0;
            int charPosition = 0;
            foreach (var line in layout.TextLines)
            {
                double bottom = top + line.Height;
                if (bottom > offset + 0.5)
                {
                    charPosition = line.FirstTextSourceIndex;
                    break;
                }
                top = bottom;
            }
            int best = -1;
            for (int i = 0; i < _journalPageAnchors.Count; i++)
            {
                if (_journalPageAnchors[i].Start <= charPosition) best = i;
                else break;
            }
            return best >= 0 ? _journalPageAnchors[best].Key : null;
        }
        catch (Exception) { return null; }
    }

    private void RestoreJournalPageAnchor(string? key)
    {
        if (_journalPageScroller is null || string.IsNullOrEmpty(key)) return;
        int index = _journalPageAnchors.FindIndex(anchor => anchor.Key == key);
        if (index < 0) return;
        try
        {
            var presenter = _journalPageText.GetVisualDescendants()
                .OfType<global::Avalonia.Controls.Presenters.TextPresenter>().FirstOrDefault();
            var layout = presenter?.TextLayout;
            if (layout is null) return;
            int startOffset = _journalPageAnchors[index].Start;
            double top = 0;
            double target = 0;
            bool found = false;
            foreach (var line in layout.TextLines)
            {
                if (line.FirstTextSourceIndex <= startOffset)
                {
                    target = top;
                    found = true;
                }
                else if (found)
                {
                    break;
                }
                top += line.Height;
            }
            if (!found) return;
            double max = Math.Max(0, _journalPageScroller.Extent.Height - _journalPageScroller.Viewport.Height);
            double clamped = Math.Min(target, max);
            _journalPageScroller.Offset = new Vector(0, clamped);
            _journalPageOffsetY = clamped;
            _journalPageAutoAnchorOffset = clamped;
        }
        catch (Exception) { }
    }

    private static string SavedJournalLineKey(string line, int index, Dictionary<string, int> seen)
    {
        string baseKey;
        if (line.StartsWith('{'))
        {
            try
            {
                using var doc = JsonDocument.Parse(line);
                var root = doc.RootElement;
                static string Field(JsonElement root, string name) =>
                    root.TryGetProperty(name, out var el) && el.ValueKind == JsonValueKind.String
                        ? el.GetString() ?? "" : "";
                string raw = Field(root, "time") + "|" + Field(root, "event") + "|" +
                             Field(root, "slot") + "|" + Field(root, "operation") + "|" +
                             Field(root, "identity");
                baseKey = raw.Trim('|').Length > 0 ? "saved-json:" + raw : "saved-index:" + index;
            }
            catch (JsonException)
            {
                baseKey = "saved-index:" + index;
            }
        }
        else
        {
            baseKey = "saved-index:" + index;
        }
        seen.TryGetValue(baseKey, out int occurrence);
        seen[baseKey] = occurrence + 1;
        return baseKey + "#" + occurrence;
    }

    private void ApplyLocalizedRow(RowDto target, RowDto localized)
    {
        target.Label = localized.Label ?? "";
        target.Notes = localized.Notes is null
            ? new Dictionary<string, string>()
            : new Dictionary<string, string>(localized.Notes);
        target.Recommended = localized.Recommended is null
            ? new List<string>()
            : new List<string>(localized.Recommended);
        target.Cache = localized.Cache ?? "";
        target.Compatibility = localized.Compatibility ?? "";
        target.CacheWarning = localized.CacheWarning ?? "";
        target.Source = localized.Source ?? "";
        target.SourceShort = localized.SourceShort ?? "";
        target.Search = NormalizeSearch($"{target.Label} {target.Identifier} {target.Country} {target.Version}");
    }

    private void ApplyLanguageRowsFromState(LanguageStateDto? state)
    {
        if (state?.Rows is null || _view is null) return;
        var byKey = new Dictionary<string, RowDto>(StringComparer.Ordinal);
        foreach (var row in _view.Rows)
        {
            string key = ChoiceKey(row.Choice);
            if (!string.IsNullOrEmpty(key)) byKey[key] = row;
        }
        foreach (var localized in state.Rows)
        {
            if (localized is null) continue;
            if (byKey.TryGetValue(ChoiceKey(localized.Choice), out var target))
                ApplyLocalizedRow(target, localized);
        }
    }

    private void ApplyLanguageState(LanguageStateDto state) =>
        ApplyLanguageState(state, _languageGeneration);

    private void ApplyLanguageState(LanguageStateDto state, int generation)
    {
        if (state is null || generation != _languageGeneration) return;
        if (!string.IsNullOrEmpty(state.Language)) _language = Localizer.SetLanguage(state.Language);
        if (state.Apn is not null) _apnData = state.Apn;
        if (_hello is not null) _hello.ApnHelp = state.ApnHelp ?? "";
        _apnRaw = state.ApnHelp ?? "";
        if (state.Rows is not null)
        {
            ApplyLanguageRowsFromState(state);
            RelocalizeDisplayedRowsPreservingSelection();
        }
        UpdateApnPage();
    }

    private async void OnOpened(object? sender, EventArgs e)
    {
        try
        {
            _engineRoot = AppPaths.ResolveEngineRoot(_args);
            if (!string.IsNullOrWhiteSpace(_args.DataDir))
            {
                _dataDir = Path.GetFullPath(_args.DataDir);
            }
            else if (_args.Bench || _args.CaptureUi is not null || _args.PerfBenchmark is not null || _args.SelfTest)
            {
                _dataDir = Path.Combine(Path.GetTempPath(), $"cs-av-bench-{Environment.ProcessId}-{DateTime.UtcNow.Ticks}");
                _benchTempDir = true;
            }
            else
            {
                _dataDir = AppPaths.DataRoot;
            }
            Directory.CreateDirectory(_dataDir);
            _settings = AppSettings.Load(_dataDir);
            _expertMode = _settings.ExpertMode;
            _language = LanguageResolver.Resolve(
                _settings.Language, _args.Lang,
                Environment.GetEnvironmentVariable("CARRIERSELECTOR_LANG"),
                LanguageResolver.OsLanguages());
            Localizer.Initialize(_engineRoot, _language);
            _amdsEnv = (_args.SelfTest || _args.CaptureUi is not null)
                ? new MockAmdsEnvironment()
                : new WindowsAmdsEnvironment();
            _amdsWorkflow = new AmdsWorkflow(_amdsEnv);
            ApplyLanguage();
            if (!string.IsNullOrEmpty(_args.Theme) && _args.Theme is "system" or "light" or "dark")
                ApplyThemeMode(_args.Theme, persist: false);
            else
                ApplyThemeMode(_settings.Theme, persist: false);

            LoadLogo();
            var extra = new List<string>();
            extra.Add("--lang");
            extra.Add(_language);
            if (_args.TestLargeRows > 0) { extra.Add("--test-large-rows"); extra.Add(_args.TestLargeRows.ToString(CultureInfo.InvariantCulture)); }
            if (_args.TestLogFlood > 0) { extra.Add("--test-log-flood"); extra.Add(_args.TestLogFlood.ToString(CultureInfo.InvariantCulture)); }
            if (_args.TestDelayMs > 0) { extra.Add("--test-delay-ms"); extra.Add(_args.TestDelayMs.ToString(CultureInfo.InvariantCulture)); }
            int downloadDelayMs = _args.TestDownloadDelayMs;
            if (_args.SelfTest && downloadDelayMs <= 0) downloadDelayMs = 150;
            bool bench = _args.Bench || _args.CaptureUi is not null || _args.PerfBenchmark is not null || _args.SelfTest;
            if (downloadDelayMs > 0 && bench) { extra.Add("--test-download-delay-ms"); extra.Add(downloadDelayMs.ToString(CultureInfo.InvariantCulture)); }
            if (!string.IsNullOrEmpty(_args.TestScenario)) { extra.Add("--test-scenario"); extra.Add(_args.TestScenario); }
            if (!string.IsNullOrEmpty(_args.TestBehaviours)) { extra.Add("--test-behaviours"); extra.Add(_args.TestBehaviours); }
            if (!string.IsNullOrEmpty(_args.TestRestartMode)) { extra.Add("--test-restart-mode"); extra.Add(_args.TestRestartMode); }
            if (!string.IsNullOrEmpty(_args.TestResetAnswer)) { extra.Add("--test-reset-answer"); extra.Add(_args.TestResetAnswer); }
            if (!string.IsNullOrEmpty(_args.TestLogMode)) { extra.Add("--test-log-mode"); extra.Add(_args.TestLogMode); }
            if (_args.TestAbsentNow > 0) { extra.Add("--test-absent-now"); extra.Add(_args.TestAbsentNow.ToString(CultureInfo.InvariantCulture)); }
            int cancelConfirmMs = _args.TestCancelConfirmMs;
            if (_args.SelfTest && cancelConfirmMs <= 0) cancelConfirmMs = 300;
            if (cancelConfirmMs > 0 && bench)
            {
                extra.Add("--test-cancel-confirm-ms");
                extra.Add(cancelConfirmMs.ToString(CultureInfo.InvariantCulture));
            }
            _mode = bench ? "bench" : "real";
            _adapter = new AdapterClient(_engineRoot, _dataDir, bench, extra, EnqueueLog, null, QueueAdapterLog);
            _logTimer.Start();
            bool helloOk = false;
            try
            {
                var hello = await _adapter.CallAsync<HelloDto>("hello", new { });
                ApplyHello(hello);
                if (_expertMode) await SyncExpertModeAsync(true);
                helloOk = true;
            }
            catch (Exception ex)
            {
                SetStatusKey("status.core_unavailable", "error", ("message", ex.Message));
                string message = ex.Message;
                QueueLogLocalized(() => Localizer.F("status.core_launch_error", ("message", message)));
            }
            InitializeBaseUi();
            if (OperatingSystem.IsWindows() || _args.SelfTest || _args.CaptureUi is not null)
                _ = ProbeAmdsAsync();
            if (!helloOk && !bench) StartUsbMonitor();

            if (_args.SelfTest)
            {
                await RunSelfTestAsync();
                return;
            }
            if (_args.CaptureUi is not null)
            {
                await RunCaptureUiAsync(_args.CaptureUi);
                return;
            }
            if (_args.PerfBenchmark is not null)
            {
                await RunPerfBenchmarkAsync(_args.PerfBenchmark);
                return;
            }

            if (_mode == "bench")
            {
                SetStatusKey("status.virtual_bench", "running");
                await RefreshAsync();
            }
            else
            {
                SetStatusKey("status.connect_prompt", "");
                QueueLogLocalized(() => Localizer.T("status.startup_log"));
                StartUsbMonitor();
            }
        }
        catch (Exception ex)
        {
            if (_args.SelfTest)
            {
                Console.Error.WriteLine($"SELFTEST startup error: {ex.GetType().Name}: {ex.Message}");
                ShutdownWith(1);
                return;
            }
            SetStatusKey("status.start_failed", "error", ("message", ex.Message));
            string message = ex.Message;
            QueueLogLocalized(() => Localizer.F("status.start_error", ("message", message)));
        }
    }

    private void ApplyHello(HelloDto hello)
    {
        _hello = hello;
        _mode = hello.Mode == "virtual-bench" ? "bench" : "real";
        string baseTitle = Localizer.T("app.window_title");
        Title = baseTitle + (_mode == "bench" ? Localizer.T("app.bench_suffix") : "");
        _aboutTitle.Text = baseTitle;
        if (hello.Apn is not null) _apnData = hello.Apn;
        if (!string.IsNullOrEmpty(hello.ApnHelp)) _apnRaw = hello.ApnHelp;
        InitDownloadPage();
        UpdateApnPage();
        UpdateThemeButtons();
        UpdateExpertButtons();
        AttachJournalScroller();
    }

    private void InitializeBaseUi()
    {
        InitDownloadPage();
        InitApnPage();
        UpdateThemeButtons();
        UpdateExpertButtons();
        AttachJournalScroller();
        if (_expertMode) _filterMode = "Все пакеты";
        ShowPage("Пакеты");
        UpdateControls();
        UpdateAdaptiveLayouts();
    }

    private async Task<bool> EnsureHelloAsync()
    {
        if (_hello is not null) return true;
        if (_adapter is null) return false;
        try
        {
            var hello = await _adapter.CallAsync<HelloDto>("hello", new { });
            ApplyHello(hello);
            if (_expertMode) await SyncExpertModeAsync(true);
            return true;
        }
        catch (Exception ex)
        {
            SetStatusKey("status.core_unavailable", "error", ("message", ex.Message));
            string message = ex.Message;
            QueueLogLocalized(() => Localizer.F("status.core_reinit", ("message", message)));
            return false;
        }
    }

    private void LoadLogo()
    {
        try
        {
            string path = Path.Combine(_engineRoot, "core", "assets", "logo-rounded-2x.png");
            if (File.Exists(path))
            {
                var bitmap = new Bitmap(path);
                _logoImage.Source = bitmap;
                _aboutLogo.Source = bitmap;
            }
        }
        catch (Exception) { }
    }

    private void AttachJournalScroller()
    {
        if (_journalScrollerAttached) return;
        _journalScroller = _journalList.GetVisualDescendants().OfType<ScrollViewer>().FirstOrDefault();
        if (_journalScroller is null) return;
        _journalScrollerAttached = true;
        _journalScroller.ScrollChanged += OnJournalScrollChanged;
        _journalList.LayoutUpdated += OnJournalLayoutUpdated;
        _journalFollow = true;
        ScheduleJournalFollow();
    }

    private static bool JournalAtBottom(ScrollViewer scroller) =>
        scroller.Offset.Y + scroller.Viewport.Height >= scroller.Extent.Height - 2.5;

    private static bool ScrollGeometryChanged(ScrollChangedEventArgs e) =>
        Math.Abs(e.ExtentDelta.Y) > 0.01 || Math.Abs(e.ViewportDelta.Y) > 0.01;

    private static bool ScrollDetachedFromBottom(ScrollViewer scroller, double autoAnchorOffset)
    {
        double bottom = Math.Max(0, scroller.Extent.Height - scroller.Viewport.Height);
        double expected = Math.Min(autoAnchorOffset, bottom);
        return scroller.Offset.Y < expected - 4;
    }

    private bool JournalDetachedByUser(ScrollViewer scroller) =>
        ScrollDetachedFromBottom(scroller, _journalAutoAnchorOffset);

    private bool JournalPageDetachedByUser(ScrollViewer scroller) =>
        ScrollDetachedFromBottom(scroller, _journalPageAutoAnchorOffset);

    private void OnJournalScrollChanged(object? sender, ScrollChangedEventArgs e)
    {
        if (_journalScroller is null || _disposed || _suppressJournalFollow) return;
        var scroller = _journalScroller;
        bool extentChanged = Math.Abs(e.ExtentDelta.Y) > 0.5;
        bool viewportChanged = Math.Abs(e.ViewportDelta.Y) > 0.5;
        bool geometryChanged = extentChanged || viewportChanged;
        if (_autoScrolling)
        {
            if (_journalFollow && JournalDetachedByUser(scroller))
            {
                CancelJournalFollow();
                return;
            }
            // Virtualized wrapped rows are measured asynchronously: extent growth
            // during an automatic scroll must keep pinning to the last row.
            if (_journalFollow && geometryChanged) ScheduleJournalFollow();
            return;
        }
        if (geometryChanged)
        {
            // Extent/viewport changes (including resize-driven offset adjustment)
            // are layout, not a user scroll.
            if (_journalFollow) ScheduleJournalFollow();
            return;
        }
        if (e.OffsetDelta.Y < -0.5)
        {
            _journalFollow = false;
            return;
        }
        if (Math.Abs(e.OffsetDelta.Y) <= 0.5) return;
        bool atBottom = JournalAtBottom(scroller);
        _journalFollow = atBottom;
        if (atBottom) ScheduleJournalFollow();
    }

    private void CancelJournalFollow()
    {
        _journalFollow = false;
        _journalScrollToken++;
        _autoScrolling = false;
    }

    private void OnJournalLayoutUpdated(object? sender, EventArgs e)
    {
        if (_disposed || _suppressJournalFollow || !_journalFollow || _journalScroller is null) return;
        if (_autoScrolling || _scrollToEndScheduled) return;
        var scroller = _journalScroller;
        if (scroller.Extent.Height > scroller.Viewport.Height && !JournalAtBottom(scroller))
            ScheduleJournalFollow();
    }

    private void ScheduleJournalFollow()
    {
        if (_suppressJournalFollow || !_journalFollow || _scrollToEndScheduled || _disposed) return;
        _scrollToEndScheduled = true;
        Dispatcher.UIThread.Post(() =>
        {
            _scrollToEndScheduled = false;
            if (!_journalFollow || _disposed || _journalScroller is null) return;
            KeepJournalAtEnd();
        }, DispatcherPriority.Render);
    }

    private void KeepJournalAtEnd()
    {
        var scroller = _journalScroller;
        if (scroller is null || _disposed || _suppressJournalFollow) return;
        if (_autoScrolling && _journalFollow && JournalDetachedByUser(scroller))
        {
            CancelJournalFollow();
            return;
        }
        int token = ++_journalScrollToken;
        _autoScrolling = true;
        if (_journal.Count > 0) _journalList.ScrollIntoView(_journal[^1]);
        scroller.ScrollToEnd();
        _journalAutoAnchorOffset = scroller.Offset.Y;
        // Let the virtualizing panel measure the wrapped last item and pin
        // again after that layout pass before releasing _autoScrolling.
        Dispatcher.UIThread.Post(() =>
        {
            if (token != _journalScrollToken || _disposed) return;
            if (_journalFollow && _journalScroller is not null)
            {
                if (JournalDetachedByUser(_journalScroller))
                {
                    CancelJournalFollow();
                    return;
                }
                if (_journal.Count > 0) _journalList.ScrollIntoView(_journal[^1]);
                _journalScroller.ScrollToEnd();
                _journalAutoAnchorOffset = _journalScroller.Offset.Y;
            }
            Dispatcher.UIThread.Post(() =>
            {
                if (token != _journalScrollToken) return;
                if (_journalFollow && _journalScroller is not null &&
                    JournalDetachedByUser(_journalScroller))
                {
                    CancelJournalFollow();
                    return;
                }
                _autoScrolling = false;
                if (_journalFollow && _journalScroller is not null &&
                    _journalScroller.Extent.Height > _journalScroller.Viewport.Height &&
                    !JournalAtBottom(_journalScroller))
                    ScheduleJournalFollow();
            }, DispatcherPriority.Background);
        }, DispatcherPriority.Render);
    }

    private void EnqueueLog(string text) => QueueLog(text);

    private static string TrimLogChunk(string? text)
    {
        if (string.IsNullOrEmpty(text)) return "";
        int end = text.Length;
        while (end > 0 && (text[end - 1] == '\n' || text[end - 1] == '\r')) end--;
        return end == 0 ? "" : text.Substring(0, end);
    }

    private static string[] SplitLogLines(string text) =>
        text.Replace("\r\n", "\n").Replace('\r', '\n').Split('\n');

    private void QueuePending(PendingLog item)
    {
        lock (_logLock)
        {
            if (_pendingLogs.Count >= MaxPendingLogs)
            {
                _pendingLogs.Dequeue();
                _droppedLogs++;
            }
            _pendingLogs.Enqueue(item);
        }
    }

    private void QueueLog(string text)
    {
        string chunk = TrimLogChunk(text);
        if (chunk.Length == 0) return;
        QueuePending(new PendingLog { Text = chunk });
    }

    private void QueueLogLocalized(Func<string> build)
    {
        if (build is null) return;
        QueuePending(new PendingLog { Rebuild = build });
    }

    private void QueueAdapterLog(string text, string? raw)
    {
        string chunk = TrimLogChunk(text);
        if (chunk.Length == 0) return;
        string source = TrimLogChunk(raw);
        QueuePending(new PendingLog { Text = chunk, SourceText = source });
    }

    private static Func<string>? LineRebuilder(Func<string>? builder, int index)
    {
        if (builder is null) return null;
        return () =>
        {
            string[] lines = SplitLogLines(builder());
            return index >= 0 && index < lines.Length ? lines[index] : "";
        };
    }

    private void DrainLogs()
    {
        if (_disposed) return;
        var batch = new List<PendingLog>();
        int dropped;
        lock (_logLock)
        {
            dropped = _droppedLogs;
            _droppedLogs = 0;
            int pending = _pendingLogs.Count;
            int take = pending == 0 ? 0 : Math.Clamp(pending / 12, 1, 32);
            for (int i = 0; i < take; i++) batch.Add(_pendingLogs.Dequeue());
        }
        if (dropped > 0)
            AppendJournal(Localizer.Plural("journal.omitted", dropped));
        if (batch.Count == 0) return;
        string stamp = DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss", CultureInfo.InvariantCulture);
        foreach (var item in batch)
        {
            if (item.Rebuild is not null)
            {
                string[] lines = SplitLogLines(item.Rebuild());
                for (int index = 0; index < lines.Length; index++)
                {
                    if (lines[index].Length == 0) continue;
                    _journal.Add(new JournalEntry
                    {
                        Stamp = stamp, Text = lines[index],
                        Rebuild = LineRebuilder(item.Rebuild, index)
                    });
                }
                continue;
            }
            string[] textLines = SplitLogLines(item.Text);
            string[] sourceLines = string.IsNullOrEmpty(item.SourceText)
                ? Array.Empty<string>() : SplitLogLines(item.SourceText);
            bool aligned = sourceLines.Length == textLines.Length;
            for (int index = 0; index < textLines.Length; index++)
            {
                if (textLines[index].Length == 0) continue;
                _journal.Add(new JournalEntry
                {
                    Stamp = stamp, Text = textLines[index],
                    SourceText = aligned ? sourceLines[index] : ""
                });
            }
        }
        TrimJournal();
        ScheduleJournalFollow();
        UpdateJournalPageText();
    }

    private void AppendJournal(string message, string? stamp = null)
    {
        if (message.Length == 0) return;
        _journal.Add(new JournalEntry { Stamp = stamp ?? DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss", CultureInfo.InvariantCulture), Text = message });
        ScheduleJournalFollow();
    }

    private void TrimJournal()
    {
        int excess = _journal.Count - MaxJournalEntries;
        if (excess <= 0) return;
        for (int i = 0; i < excess; i++) _journal.RemoveAt(0);
    }

    private void LogNow(string text) => QueueLog(text);

    private void LogLocalizedKey(string key) =>
        QueueLogLocalized(() => Localizer.T(key));

    private void LogLocalizedError(string key, Exception ex)
    {
        string message = ex.Message;
        QueueLogLocalized(() => Localizer.F(key, ("message", message)));
    }

    private void LogAdapterError(AdapterException ex)
    {
        string key = string.IsNullOrEmpty(ex.ErrorCode) ? "" : "adapter.error." + ex.ErrorCode;
        if (!string.IsNullOrEmpty(key) && Localizer.HasKey(key))
        {
            LogLocalizedKey(key);
            return;
        }
        if (!string.IsNullOrEmpty(ex.RawMessage)) QueueAdapterLog(ex.Message, ex.RawMessage);
        else QueueLog(ex.Message);
    }

    private void SetStatus(string text, string kind)
    {
        _statusKey = "";
        _statusDynamic = true;
        _statusFromOutcome = false;
        _statusArgs = Array.Empty<(string, object?)>();
        _statusText.Text = text;
        SetStatusClasses(kind);
    }

    private void SetStatusKey(string key, string kind, params (string Name, object? Value)[] args)
    {
        _statusKey = key;
        _statusDynamic = false;
        _statusFromOutcome = false;
        _statusArgs = args;
        _statusText.Text = args.Length == 0 ? Localizer.T(key) : Localizer.F(key, args);
        SetStatusClasses(kind);
    }

    private void SetStatusFromOutcome(string text, string kind)
    {
        SetStatus(text, kind);
        _statusFromOutcome = true;
    }

    private void ApplyStatusFromKey()
    {
        if (string.IsNullOrEmpty(_statusKey)) return;
        _statusText.Text = _statusArgs.Length == 0 ? Localizer.T(_statusKey) : Localizer.F(_statusKey, _statusArgs);
    }

    private void SetStatusClasses(string kind)
    {
        _statusText.Classes.Remove("waiting");
        _statusText.Classes.Remove("running");
        _statusText.Classes.Remove("success");
        _statusText.Classes.Remove("error");
        _statusText.Classes.Remove("cancelled");
        if (!string.IsNullOrEmpty(kind)) _statusText.Classes.Add(kind);
    }

    private void ShowNotice(string title, string text)
    {
        string message = string.IsNullOrEmpty(text) ? title : $"{title}: {text}";
        string first = message.Split('\n')[0];
        if (first.Length > 180) first = first.Substring(0, 180);
        SetStatus(first, "");
        LogNow(message + "\n");
    }

    private void ShowNoticeKeys(string titleKey, string textKey)
    {
        string Build()
        {
            string title = Localizer.T(titleKey), text = Localizer.T(textKey);
            return string.IsNullOrEmpty(text) ? title : $"{title}: {text}";
        }
        string message = Build();
        string first = message.Split('\n')[0];
        if (first.Length > 180) first = first.Substring(0, 180);
        SetStatus(first, "");
        QueueLogLocalized(Build);
    }

    private void SetBusy(bool busy)
    {
        _busy = busy;
        UpdateControls();
        if (!busy && _adapter is not null && _pendingConfirm is null &&
            (_languageSyncPending || (_viewReadDiscardedForLanguage && _view is null)))
            _ = FlushPendingSyncAsync();
    }

    private async Task FlushPendingSyncAsync()
    {
        if (_adapter is null || _busy || _pendingConfirm is not null || _syncFlushInProgress) return;
        _syncFlushInProgress = true;
        try
        {
            while (_languageSyncPending && _adapter is not null && !_busy && _pendingConfirm is null)
            {
                _languageSyncPending = false;
                await SyncLanguageWithAdapterAsync(_languageGeneration);
            }
            if (_viewReadDiscardedForLanguage && _view is null && _adapter is not null &&
                !_busy && _pendingConfirm is null)
            {
                _viewReadDiscardedForLanguage = false;
                SetBusy(true);
                try
                {
                    if (await EnsureHelloAsync())
                        await RefreshInternalAsync(preserveStatus: false);
                }
                finally
                {
                    SetBusy(false);
                }
            }
        }
        finally
        {
            _syncFlushInProgress = false;
            if ((_languageSyncPending || (_viewReadDiscardedForLanguage && _view is null)) &&
                _adapter is not null && !_busy && _pendingConfirm is null)
                _ = FlushPendingSyncAsync();
        }
    }

    private void SetActivePageVisuals(string name)
    {
        _currentPage = name;
        foreach (var (key, page) in _pages)
            page.IsVisible = key == name;
        foreach (var (key, button) in _navButtons)
        {
            if (key == name) button.Classes.Add("active");
            else button.Classes.Remove("active");
        }
    }

    private void ShowPage(string name)
    {
        if (name == "APN и MMS" && _language != "ru") name = "Пакеты";
        if (!_pages.ContainsKey(name)) return;
        if (_pendingConfirm is not null || (_busy && _operationLabel == "Привязка пакетов")) return;
        SetActivePageVisuals(name);
        if (name == "Журнал операций")
        {
            Dispatcher.UIThread.Post(AttachJournalPageScroller, DispatcherPriority.Loaded);
            UpdateJournalPageText(scrollToEnd: false);
        }
        if (name == "Пакеты") Dispatcher.UIThread.Post(UpdatePackagesContentHeight, DispatcherPriority.Loaded);
        if (name == "Управление кешем") _ = RefreshCacheAsync(false);
    }

    private static string? NavPageFromTag(string? tag) => tag switch
    {
        "i18n:nav.packages" => "Пакеты",
        "i18n:nav.reset" => "Сброс привязок",
        "i18n:nav.download" => "Загрузка пакетов",
        "i18n:nav.cache" => "Управление кешем",
        "i18n:nav.apn" => "APN и MMS",
        "i18n:nav.journal" => "Журнал операций",
        "i18n:nav.settings" => "Настройки",
        "i18n:nav.expert" => "Экспертный режим",
        "i18n:nav.about" => "О программе",
        _ => null
    };

    private void OnNavClick(object? sender, RoutedEventArgs e)
    {
        if (sender is Button button && button.Tag is string tag && NavPageFromTag(tag) is string page)
            ShowPage(page);
    }

    private static string OperationKey(string? label) => label switch
    {
        "Привязка пакетов" => "op.bind",
        "Чтение устройства" => "op.read_device",
        "Проверка обновлений привязок" => "op.check_updates",
        "Обновление привязок" => "op.update",
        "Проверка пакета восстановления" => "op.rollback_check",
        "Откат обновления" => "op.rollback",
        "Продолжение отката" => "op.rollback_resume",
        "Сброс привязок" => "op.reset",
        "Получение списка iOS" => "op.list_ios",
        "Проверка кеша прошивки" => "op.check_firmware_cache",
        "Загрузка пакетов" => "op.download",
        "Чтение локального кеша" => "op.read_cache",
        "Удаление комплекта кеша" => "op.delete_cache_set",
        "Очистка кеша" => "op.clear_cache",
        "Чтение сохранённого журнала" => "op.read_saved_log",
        _ => "op.read_device"
    };

    private string OperationLabel(string? label = null) => Localizer.T(OperationKey(label ?? _operationLabel));

    private void SetOperationRunning()
    {
        SetStatusKey("common.operation_running", "running", ("operation", OperationLabel()));
    }

    private void LogOperationStart(string? suffix = null)
    {
        string operationKey = OperationKey(_operationLabel);
        string suffixText = suffix ?? "";
        QueueLogLocalized(() =>
        {
            string text = Localizer.F("common.operation_start", ("operation", Localizer.T(operationKey)));
            if (!string.IsNullOrEmpty(suffixText)) text += " · " + suffixText;
            return text;
        });
    }

    private void OnGithubClick(object? sender, RoutedEventArgs e)
    {
        try
        {
            AppPaths.OpenUrl(AppPaths.GithubUrl);
        }
        catch (Exception ex)
        {
            LogLocalizedError("status.link_open_failed", ex);
        }
    }

    private void OpenFolder(string path)
    {
        try
        {
            AppPaths.OpenFolder(path);
        }
        catch (Exception ex)
        {
            LogLocalizedError("status.folder_open_failed", ex);
        }
    }

    private async void OnRefreshClick(object? sender, RoutedEventArgs e)
    {
        if (_busy || _adapter is null) return;
        await RefreshAsync();
    }

    private void StartUsbMonitor()
    {
        if (_disposed || _usbTimer.IsEnabled) return;
        _usbTimer.Interval = TimeSpan.FromMilliseconds(150);
        _usbTimer.Start();
    }

    private async void OnUsbTimerTick(object? sender, EventArgs e)
    {
        if (_disposed || _mode != "real" || _adapter is null) return;
        if (_usbTimer.Interval.TotalMilliseconds < 700)
            _usbTimer.Interval = TimeSpan.FromMilliseconds(750);
        if (_usbPollInFlight || _busy || _pendingConfirm is not null) return;
        _usbPollInFlight = true;
        try
        {
            var status = await _adapter.CallAsync<UsbStatusDto>("usb", new { });
            if (_disposed || _mode != "real" || _busy || _pendingConfirm is not null) return;
            await ApplyUsbStatusAsync(status);
        }
        catch (AdapterException ex) when (ex.Code == "usb_error")
        {
            if (!_disposed && !_busy && _pendingConfirm is null) HandleUsbProbeError(ex);
        }
        catch (Exception)
        {
            if (!_disposed && !_busy && _pendingConfirm is null) HandleUsbProbeError();
        }
        finally
        {
            _usbPollInFlight = false;
        }
    }

    internal static bool ShouldRefreshForUsbStatus(UsbStatusDto status, ViewData? view,
        DateTime now, DateTime nextRefreshAt)
    {
        if (status.Count != 1) return false;
        if (status.Changed || status.Mismatch) return true;
        bool needsCatalog = view is null || !view.CatalogReady;
        return needsCatalog && now >= nextRefreshAt;
    }

    private async Task ApplyUsbStatusAsync(UsbStatusDto status)
    {
        if (status.Count > 0 && _amdsProbe is not null && _amdsProbe.Status == AmdsCodes.ReadyNoDevice &&
            (OperatingSystem.IsWindows() || _args.SelfTest || _args.CaptureUi is not null))
            _ = ProbeAmdsAsync(status.Count);
        if (status.Count != 1)
        {
            if (_view is not null || status.Changed)
            {
                if (_view is not null) ClearView();
                if (status.Count == 0) SetStatusKey("status.connect_prompt", "");
                else SetStatusKey("status.multiple_iphones", "");
                _nextUsbRefreshAt = DateTime.MinValue;
            }
            return;
        }
        if (ShouldRefreshForUsbStatus(status, _view, DateTime.UtcNow, _nextUsbRefreshAt))
        {
            if (status.Mismatch && _view is not null) ClearView();
            await RefreshAsync();
        }
    }

    private void HandleUsbProbeError(AdapterException? ex = null)
    {
        if (_view is not null) ClearView();
        _nextUsbRefreshAt = DateTime.MinValue;
        if (ex is not null && !string.IsNullOrEmpty(ex.ErrorCode))
        {
            string errorKey = "adapter.error." + ex.ErrorCode;
            string message = LocalizeAdapterError(ex);
            if (Localizer.HasKey(errorKey)) SetStatusKey(errorKey, "");
            else SetStatus(message, "");
            LogAdapterError(ex);
            if (ex.ErrorCode.StartsWith("amds", StringComparison.Ordinal))
            {
                _amdsProbe = new AmdsProbeResult
                {
                    Status = ex.ErrorCode == "amds_stopped" ? AmdsCodes.ServiceStopped : AmdsCodes.Missing,
                    Detail = ex.ErrorCode
                };
                if (OperatingSystem.IsWindows() || _args.SelfTest || _args.CaptureUi is not null)
                    _ = ProbeAmdsAsync();
            }
            else ApplyAmdsUi();
            return;
        }
        SetStatusKey("status.usb_check_failed", "");
    }

    private async Task RefreshAsync()
    {
        if (_busy || _adapter is null) return;
        SetBusy(true);
        try
        {
            if (!await EnsureHelloAsync()) return;
            bool ok = await RefreshInternalAsync(preserveStatus: false);
            if (_mode == "real")
                _nextUsbRefreshAt = ok ? DateTime.MinValue : DateTime.UtcNow.AddSeconds(2);
        }
        finally
        {
            SetBusy(false);
        }
    }

    private async Task RefreshViewFromSnapshotAsync(int? generation = null)
    {
        if (_view is null || _adapter is null) return;
        int effectiveGeneration = _languageGeneration;
        if (generation is int requested && requested != effectiveGeneration) return;
        var previousChoices = SelectedChoices();
        var view = await _adapter.CallAsync<ViewData>("view", new { expert = _expertMode });
        if (effectiveGeneration != _languageGeneration) return;
        string preparedSlot = _filterSlot;
        if (!view.Lines.ContainsKey(SlotOne) && view.Lines.ContainsKey(SlotTwo)) preparedSlot = SlotTwo;
        else if (preparedSlot == SlotTwo && !view.Lines.ContainsKey(SlotTwo)) preparedSlot = SlotOne;
        string preparedMode = _filterMode;
        string preparedQuery = NormalizeSearch(_searchBox.Text);
        var prepared = await Task.Run(() =>
        {
            ExpandTestRows(view);
            var choices = PrepareChoices(view);
            var rows = BuildFilteredRowsFrom(view, preparedSlot, preparedMode, preparedQuery);
            return (Choices: choices, Rows: rows);
        });
        if (effectiveGeneration != _languageGeneration) return;
        var preservedOutcome = _lastOutcome;
        SetView(view, prepared.Choices, prepared.Rows, preparedSlot, logSummary: false);
        _viewReadDiscardedForLanguage = false;
        _lastOutcome = preservedOutcome;
        _updatingCombos = true;
        try
        {
            void RestoreChoice(string slot, ComboBox combo)
            {
                if (!previousChoices.TryGetValue(slot, out var selected) || selected is null) return;
                var items = slot == SlotOne ? _planItemsOne : _planItemsTwo;
                if (!_choiceMaps.TryGetValue(slot, out var map)) return;
                string? label = items.FirstOrDefault(l => l != Unchanged &&
                    map.TryGetValue(l, out var row) &&
                    row.Choice.Identifier == selected.Identifier &&
                    row.Choice.Version == selected.Version &&
                    row.Choice.Path == selected.Path);
                int index = label is null ? -1 : items.IndexOf(label);
                if (index >= 0) combo.SelectedIndex = index;
            }
            RestoreChoice(SlotOne, _planSim1);
            RestoreChoice(SlotTwo, _planSim2);
        }
        finally { _updatingCombos = false; }
        UpdateControls();
    }

    private async Task<bool> RefreshInternalAsync(bool preserveStatus)
    {
        if (_adapter is null) return false;
        int generation = _languageGeneration;
        bool Stale()
        {
            if (generation == _languageGeneration) return false;
            if (_view is null) _viewReadDiscardedForLanguage = true;
            return true;
        }
        if (!preserveStatus)
        {
            ClearView();
            SetStatusKey("status.reading_device", "");
            _operationLabel = "Чтение устройства";
            LogOperationStart();
        }
        try
        {
            if (!preserveStatus)
            {
                var partial = await _adapter.CallAsync<ViewData>("device", new { });
                if (Stale()) return false;
                string partialSlot = _filterSlot;
                if (!partial.Lines.ContainsKey(SlotOne) && partial.Lines.ContainsKey(SlotTwo)) partialSlot = SlotTwo;
                else if (partialSlot == SlotTwo && !partial.Lines.ContainsKey(SlotTwo)) partialSlot = SlotOne;
                string partialQuery = NormalizeSearch(_searchBox.Text);
                string partialMode = _language == "ru" ? _filterMode : "Все пакеты";
                var partialPrepared = await Task.Run(() =>
                {
                    var choices = PrepareChoices(partial);
                    var rows = BuildFilteredRowsFrom(partial, partialSlot, partialMode, partialQuery);
                    LoadBitmap(AppPaths.DeviceFrontPath(_engineRoot, partial.Device.Product));
                    return (Choices: choices, Rows: rows);
                });
                if (Stale()) return false;
                SetView(partial, partialPrepared.Choices, partialPrepared.Rows, partialSlot, logSummary: false);
                _tableSummary.Text = Localizer.T("status.reading_catalogs");
                SetStatusKey("status.reading_catalogs", "");
            }
            var view = await _adapter.CallAsync<ViewData>("refresh", new { expert = _expertMode });
            if (Stale()) return false;
            string preparedSlot = _filterSlot;
            if (!view.Lines.ContainsKey(SlotOne) && view.Lines.ContainsKey(SlotTwo)) preparedSlot = SlotTwo;
            else if (preparedSlot == SlotTwo && !view.Lines.ContainsKey(SlotTwo)) preparedSlot = SlotOne;
            string preparedMode = _language == "ru" ? _filterMode : "Все пакеты";
            string preparedQuery = NormalizeSearch(_searchBox.Text);
            var prepared = await Task.Run(() =>
            {
                ExpandTestRows(view);
                var choices = PrepareChoices(view);
                var rows = BuildFilteredRowsFrom(view, preparedSlot, preparedMode, preparedQuery);
                LoadBitmap(AppPaths.DeviceFrontPath(_engineRoot, view.Device.Product));
                return (Choices: choices, Rows: rows);
            });
            if (Stale()) return false;
            SetView(view, prepared.Choices, prepared.Rows, preparedSlot);
            _viewReadDiscardedForLanguage = false;
            if (!string.IsNullOrEmpty(view.Warning))
            {
                if (!preserveStatus)
                    SetStatusKey(view.CatalogReady ? "status.catalog_incomplete" : "status.catalog_unavailable", "");
            }
            else if (!preserveStatus)
            {
                SetStatusKey(view.CatalogReady ? "status.connected_catalog" : "status.connected_no_catalog", "");
            }
            if (!preserveStatus) QueueLogLocalized(() =>
                Localizer.F("common.operation_finished", ("operation", Localizer.T("op.read_device"))));
            return view.CatalogReady;
        }
        catch (AdapterException ex)
        {
            if (Stale()) return false;
            ClearView();
            string message = LocalizeAdapterError(ex);
            SetStatus(message, "error");
            LogAdapterError(ex);
            if (!string.IsNullOrEmpty(ex.ErrorCode) &&
                (ex.ErrorCode.StartsWith("amds", StringComparison.Ordinal) ||
                 ex.ErrorCode is "usbmux_unavailable" or "trust_pending" or "device_locked"))
            {
                if (OperatingSystem.IsWindows() || _args.SelfTest || _args.CaptureUi is not null)
                    _ = ProbeAmdsAsync();
            }
            return false;
        }
        catch (Exception ex)
        {
            if (Stale()) return false;
            ClearView();
            SetStatusKey("status.read_error", "error", ("message", ex.Message));
            LogLocalizedError("status.read_error", ex);
            return false;
        }
    }

    private void ClearView()
    {
        _view = null;
        _selectedRow = null;
        _lastOutcome = null;
        _rowsList.ItemsSource = null;
        _tableSummary.Text = Localizer.T("packages.no_fresh_catalog");
        _rowNote.Text = "";
        _deviceLabel.Text = Localizer.T("device.no_fresh");
        _deviceImage.Source = null;
        _deviceImage.IsVisible = false;
        _simTitle1.Text = "SIM 1"; _simTitle2.Text = "SIM 2";
        _simLabel1.Text = Localizer.T("device.no_fresh_short"); _simLabel2.Text = Localizer.T("device.no_fresh_short");
        _resetSelected[SlotOne] = false;
        _resetSelected[SlotTwo] = false;
        ResetPlanCombos();
        UpdateSimCardActive();
        UpdateResetCards();
        UpdateCacheSummary();
        UpdateControls();
    }

    private static (List<string> Items, Dictionary<string, RowDto> Map) PrepareChoices(ViewData view)
    {
        var map = new Dictionary<string, RowDto>(view.Rows.Count);
        var items = new List<string>(view.Rows.Count + 1) { Unchanged };
        var counts = new Dictionary<string, int>(StringComparer.Ordinal);
        foreach (var row in view.Rows)
        {
            string baseLabel = row.Identifier + " " + row.Version;
            counts.TryGetValue(baseLabel, out int count);
            counts[baseLabel] = count + 1;
        }
        foreach (var row in view.Rows)
        {
            string baseLabel = row.Identifier + " " + row.Version;
            string label = baseLabel;
            if (counts[baseLabel] > 1)
            {
                string suffix = !string.IsNullOrEmpty(row.Source)
                    ? row.Source
                    : (!string.IsNullOrEmpty(row.SourceShort) ? row.SourceShort : row.Choice.Path);
                label = baseLabel + " · " + suffix;
                if (map.ContainsKey(label)) label = baseLabel + " · " + row.Choice.Path;
            }
            map[label] = row;
            items.Add(label);
        }
        return (items, map);
    }

    private void ResetPlanCombos()
    {
        _updatingCombos = true;
        try
        {
            var shared = new Dictionary<string, RowDto>();
            _choiceMaps = new Dictionary<string, Dictionary<string, RowDto>>
            {
                [SlotOne] = shared, [SlotTwo] = shared
            };
            _planItemsOne = new List<string> { Unchanged };
            _planItemsTwo = _planItemsOne;
            _planSim1.ItemsSource = _planItemsOne;
            _planSim2.ItemsSource = _planItemsOne;
            _planSim1.SelectedIndex = 0;
            _planSim2.SelectedIndex = 0;
        }
        finally { _updatingCombos = false; }
    }

    private void ExpandTestRows(ViewData view)
    {
        int target = view.TestSyntheticRows;
        if (target <= view.Rows.Count || view.Rows.Count == 0) return;
        var baseRow = view.Rows[0];
        var sharedNotes = new Dictionary<string, string> { ["kOne"] = Localizer.T("packages.test_data"), ["kTwo"] = Localizer.T("packages.test_data") };
        var recOne = new List<string> { "kOne" };
        var recTwo = new List<string> { "kTwo" };
        var recNone = new List<string>();
        string country = string.IsNullOrEmpty(baseRow.Country) ? "XX" : baseRow.Country;
        string countryLower = country.ToLowerInvariant();
        int index = 0;
        while (view.Rows.Count < target)
        {
            index++;
            string number = index.ToString("00000", CultureInfo.InvariantCulture);
            string identifier = "TestProfile_" + number;
            int mod = index % 100;
            string version = mod < 10 ? $"99.0{mod}.0" : $"99.{mod}.0";
            string label = Localizer.F("packages.test_bundle", ("number", number));
            string path = "test/synthetic/" + index.ToString(CultureInfo.InvariantCulture);
            view.Rows.Add(new RowDto
            {
                Choice = new ChoiceDto { Identifier = identifier, Version = version, Path = path },
                Label = label,
                Identifier = identifier,
                Country = country,
                Version = version,
                Cache = Localizer.T("backend.cache_bundled"),
                Notes = sharedNotes,
                Recommended = index <= 6 ? (index % 2 == 0 ? recTwo : recOne) : recNone,
                Search = NormalizeSearch($"{label} {identifier} {countryLower} {version}")
            });
        }
    }

    private void SetView(ViewData view, (List<string> Items, Dictionary<string, RowDto> Map)? prepared = null,
        List<RowItem>? preparedRows = null, string? preparedSlot = null, bool logSummary = true)
    {
        ExpandTestRows(view);
        _view = view;
        _lastOutcome = null;
        var d = view.Device;
        string name = string.IsNullOrEmpty(d.Name) ? d.Product : d.Name;
        if (string.IsNullOrEmpty(d.Product))
            _deviceLabel.Text = Localizer.T("device.no_fresh");
        else
            _deviceLabel.Text = $"{name}\n{d.Product}\niOS {d.Version} ({d.Build})\n" +
                Localizer.F("device.connected_block", ("board", d.Hardware));
        string imagePath = AppPaths.DeviceFrontPath(_engineRoot, d.Product);
        _deviceImage.Source = LoadBitmap(imagePath);
        _deviceImage.IsVisible = _deviceImage.Source is not null;

        for (int i = 1; i <= 2; i++)
        {
            string slot = i == 1 ? SlotOne : SlotTwo;
            bool has = view.Lines.TryGetValue(slot, out var line) && line is not null;
            string title = has
                ? Localizer.F("common.sim_operator", ("number", i), ("operator", LocalizedLineOperator(line)))
                : Localizer.F("common.sim", ("number", i));
            string label = has
                ? Localizer.F("device.sim_line", ("profile", LocalizedLineProfile(line)), ("version", line!.Version),
                    ("status", LocalizedLineStatus(line)), ("mcc", line.Mcc), ("mnc", line.Mnc))
                : Localizer.T("device.line_not_found");
            if (i == 1) { _simTitle1.Text = title; _simLabel1.Text = label; }
            else { _simTitle2.Text = title; _simLabel2.Text = label; }
        }
        if (!string.IsNullOrEmpty(preparedSlot)) _filterSlot = preparedSlot;
        else if (!view.Lines.ContainsKey(SlotOne) && view.Lines.ContainsKey(SlotTwo)) _filterSlot = SlotTwo;
        else if (_filterSlot == SlotTwo && !view.Lines.ContainsKey(SlotTwo)) _filterSlot = SlotOne;

        _updatingCombos = true;
        try
        {
            var (items, map) = prepared ?? PrepareChoices(view);
            _choiceMaps = new Dictionary<string, Dictionary<string, RowDto>>
            {
                [SlotOne] = map, [SlotTwo] = map
            };
            _planItemsOne = items;
            _planItemsTwo = items;
            _planSim1.ItemsSource = items;
            _planSim2.ItemsSource = items;
            _planSim1.SelectedIndex = 0;
            _planSim2.SelectedIndex = 0;
        }
        finally { _updatingCombos = false; }

        if (logSummary)
        {
            string warningText = view.Warning ?? "";
            string deviceName = name, product = d.Product, version = d.Version, build = d.Build;
            var simLines = new List<(int Number, string Operator, Dictionary<string, string>? OperatorI18n,
                string Profile, Dictionary<string, string>? ProfileI18n, string Version,
                string StatusKey, string StatusField, Dictionary<string, Dictionary<string, string>>? StatusFieldsI18n,
                string Status, Dictionary<string, string>? StatusI18n)>();
            for (int i = 1; i <= 2; i++)
            {
                string slot = i == 1 ? SlotOne : SlotTwo;
                if (view.Lines.TryGetValue(slot, out var line) && line is not null)
                {
                    string statusField = line.StatusFields is not null &&
                        line.StatusFields.TryGetValue("fields", out var fields) ? fields : "";
                    simLines.Add((i, line.Operator, line.OperatorI18n, line.Profile, line.ProfileI18n,
                        line.Version, line.StatusKey, statusField, line.StatusFieldsI18n, line.Status, line.StatusI18n));
                }
            }
            var warningI18n = view.WarningI18n;
            bool catalogReady = view.CatalogReady;
            int rowCount = view.Rows.Count;
            QueueLogLocalized(() =>
            {
                var summaryLog = new StringBuilder();
                string liveWarning = warningI18n is not null &&
                    warningI18n.TryGetValue(_language, out var translatedWarning) &&
                    !string.IsNullOrEmpty(translatedWarning) ? translatedWarning : warningText;
                if (!string.IsNullOrEmpty(liveWarning))
                    summaryLog.Append(liveWarning).Append('\n');
                summaryLog.Append(Localizer.F("common.device_details", ("name", deviceName), ("product", product),
                    ("version", version), ("build", build))).Append('\n');
                foreach (var sim in simLines)
                {
                    string simOperator = sim.OperatorI18n is not null &&
                        sim.OperatorI18n.TryGetValue(_language, out var operatorValue) &&
                        !string.IsNullOrEmpty(operatorValue) ? operatorValue : sim.Operator;
                    string simProfile = sim.ProfileI18n is not null &&
                        sim.ProfileI18n.TryGetValue(_language, out var profileValue) &&
                        !string.IsNullOrEmpty(profileValue) ? profileValue : sim.Profile;
                    string simStatusFallback = sim.StatusI18n is not null &&
                        sim.StatusI18n.TryGetValue(_language, out var statusValue) &&
                        !string.IsNullOrEmpty(statusValue) ? statusValue : sim.Status;
                    string statusFieldValue = sim.StatusField;
                    if (sim.StatusFieldsI18n is not null &&
                        sim.StatusFieldsI18n.TryGetValue(_language, out var fieldsMap) &&
                        fieldsMap is not null && fieldsMap.TryGetValue("fields", out var translatedField) &&
                        !string.IsNullOrEmpty(translatedField))
                        statusFieldValue = translatedField;
                    string status = !string.IsNullOrEmpty(sim.StatusKey) && Localizer.HasKey(sim.StatusKey)
                        ? (sim.StatusKey == "backend.line_missing"
                            ? Localizer.F("backend.line_missing", ("fields", statusFieldValue))
                            : Localizer.T(sim.StatusKey))
                        : simStatusFallback;
                    summaryLog.Append(Localizer.F("common.sim_operator",
                            ("number", sim.Number), ("operator", simOperator)))
                        .Append($" · {simProfile} {sim.Version} · {status}\n");
                }
                if (catalogReady)
                    summaryLog.Append(Localizer.F("status.catalog_received", ("count", rowCount))).Append('\n');
                return summaryLog.ToString();
            });
        }
        if (preparedRows is not null) ApplyRows(preparedRows);
        else RenderRows();
        UpdateResetCards();
        UpdateCacheSummary();
        if (view.Apn is not null) _apnData = view.Apn;
        if (!string.IsNullOrEmpty(view.ApnHelp)) _apnRaw = view.ApnHelp;
        UpdateApnPage();
        UpdateControls();
    }

    private Bitmap? LoadBitmap(string path)
    {
        if (string.IsNullOrEmpty(path)) return null;
        lock (_imageLock)
        {
            if (_imageCache.TryGetValue(path, out var cached)) return cached;
            try
            {
                if (!File.Exists(path)) { _imageCache[path] = null; return null; }
                var bitmap = new Bitmap(path);
                _imageCache[path] = bitmap;
                return bitmap;
            }
            catch (Exception)
            {
                _imageCache[path] = null;
                return null;
            }
        }
    }

    private static string NormalizeSearch(string? value)
    {
        if (string.IsNullOrEmpty(value)) return "";
        string text = value.Normalize(NormalizationForm.FormKD).ToLowerInvariant();
        var builder = new StringBuilder(text.Length);
        bool pendingSpace = false;
        foreach (char ch in text)
        {
            if (char.IsLetterOrDigit(ch))
            {
                if (pendingSpace && builder.Length > 0) builder.Append(' ');
                pendingSpace = false;
                builder.Append(ch);
            }
            else pendingSpace = true;
        }
        return builder.ToString();
    }

    private static List<RowItem> BuildFilteredRowsFrom(ViewData view, string slot, string mode, string normalizedQuery)
    {
        var result = new List<RowItem>();
        string[] tokens = normalizedQuery.Split(' ', StringSplitOptions.RemoveEmptyEntries);
        var others = mode == "Все пакеты" ? new List<RowItem>() : null;
        foreach (var row in view.Rows)
        {
            bool recommended = row.Recommended.Contains(slot);
            if (mode == "Рекомендации" && !recommended) continue;
            if (tokens.Length > 0)
            {
                string hay = string.IsNullOrEmpty(row.Search)
                    ? NormalizeSearch($"{row.Label} {row.Identifier} {row.Country} {row.Version}")
                    : row.Search;
                bool match = true;
                foreach (var token in tokens)
                    if (!hay.Contains(token, StringComparison.Ordinal)) { match = false; break; }
                if (!match) continue;
            }
            var item = new RowItem { Row = row, Star = recommended ? "★" : "" };
            if (recommended) result.Add(item);
            else others?.Add(item);
        }
        if (others is not null) result.AddRange(others);
        return result;
    }

    private List<RowItem> BuildFilteredRows()
    {
        if (_view is null) return new List<RowItem>();
        string mode = _language == "ru" ? _filterMode : "Все пакеты";
        return BuildFilteredRowsFrom(_view, _filterSlot, mode, NormalizeSearch(_searchBox.Text));
    }

    private void RenderRows()
    {
        if (_view is null)
        {
            _rowsList.ItemsSource = null;
            _tableSummary.Text = Localizer.T("packages.no_fresh_catalog");
            _rowNote.Text = "";
            _selectedRow = null;
            UpdateControls();
            return;
        }
        ApplyRows(BuildFilteredRows());
    }

    private void ApplyRows(List<RowItem> rows)
    {
        if (_view is null) return;
        _rowsList.ItemsSource = rows;
        _tableSummary.Text = Localizer.F("packages.shown", ("shown", rows.Count), ("total", _view.Rows.Count));
        _selectedRow = null;
        _rowsList.SelectedItem = null;
        _rowNote.Text = Localizer.T("packages.select_hint");
        _assignButton.Content = Localizer.F("packages.assign_sim",
            ("number", _filterSlot == SlotOne ? 1 : 2));
        UpdateSimCardActive();
        UpdateControls();
    }

    private void UpdateSimCardActive()
    {
        if (_view is null)
        {
            _simCard1.Classes.Remove("active");
            _simCard2.Classes.Remove("active");
            return;
        }
        if (_filterSlot == SlotOne && _view.Lines.ContainsKey(SlotOne)) _simCard1.Classes.Add("active");
        else _simCard1.Classes.Remove("active");
        if (_filterSlot == SlotTwo && _view.Lines.ContainsKey(SlotTwo)) _simCard2.Classes.Add("active");
        else _simCard2.Classes.Remove("active");
    }

    private void UpdateChoiceButtons()
    {
        SetPrimary(_modeRecommended, _filterMode == "Рекомендации");
        SetPrimary(_modeAll, _filterMode == "Все пакеты");
        SetPrimary(_slotSim1, _filterSlot == SlotOne);
        SetPrimary(_slotSim2, _filterSlot == SlotTwo);
    }

    private static void SetPrimary(Button button, bool primary)
    {
        if (primary) button.Classes.Add("primary");
        else button.Classes.Remove("primary");
    }

    private void UpdateControls()
    {
        bool blocked = _busy || _pendingConfirm is not null;
        bool navBlocked = _pendingConfirm is not null || (_busy && _operationLabel == "Привязка пакетов");
        foreach (var b in _navButtons.Values) b.IsEnabled = !navBlocked;
        _refreshButton.IsEnabled = !blocked;

        bool hasView = _view is not null;
        bool catalogReady = hasView && _view!.CatalogReady;
        bool ready = !blocked && catalogReady;
        bool hasOne = hasView && _view!.Lines.TryGetValue(SlotOne, out var l1) && l1 is not null && l1.Usable;
        bool hasTwo = hasView && _view!.Lines.TryGetValue(SlotTwo, out var l2) && l2 is not null && l2.Usable;
        UpdateChoiceButtons();
        _searchBox.IsEnabled = !blocked;
        _modeRecommended.IsEnabled = !blocked;
        _modeAll.IsEnabled = !blocked;
        _assignButton.IsEnabled = ready && (_filterSlot == SlotOne ? hasOne : hasTwo);
        _bindButton.IsEnabled = ready && SelectedChoices().Count > 0;
        _planSim1.IsEnabled = ready && hasOne;
        _planSim2.IsEnabled = ready && hasTwo;
        _slotSim1.IsEnabled = !blocked && hasView && _view!.Lines.ContainsKey(SlotOne);
        _slotSim2.IsEnabled = !blocked && hasView && _view!.Lines.ContainsKey(SlotTwo);
        _downloadAllButton.IsEnabled = !blocked;
        _updateBindingsButton.IsEnabled = !blocked && hasView;
        _rollbackBindingsButton.IsEnabled = !blocked && hasView;

        UpdateResetCards();
        _resetSubmitButton.IsEnabled = ready && AnyResetSelected();

        _downloadModel.IsEnabled = !blocked;
        _downloadBoard.IsEnabled = !blocked;
        _downloadFirmware.IsEnabled = !blocked;
        _downloadListButton.IsEnabled = !blocked && _downloadModel.SelectedItem is string;
        _downloadCurrentButton.IsEnabled = !blocked && hasView;
        _downloadCheckCacheButton.IsEnabled = !blocked && DownloadFirmwareSelected();
        _downloadButton.IsEnabled = !blocked && !_downloadInProgress && DownloadFirmwareSelected();
        _downloadCancelButton.IsEnabled = _downloadInProgress && !_downloadCancelRequested;

        _cacheRefreshButton.IsEnabled = !blocked;
        _cacheFolderButton.IsEnabled = !blocked;
        _cacheClearButton.IsEnabled = !blocked;
        _cacheDeleteButton.IsEnabled = !blocked && _selectedCacheRow is not null;

        _themeSystem.IsEnabled = !blocked;
        _themeLight.IsEnabled = !blocked;
        _themeDark.IsEnabled = !blocked;
        _settingsApplyButton.IsEnabled = !blocked;
        _expertOff.IsEnabled = !blocked;
        _expertOn.IsEnabled = !blocked;
        UpdateThemeButtons();
        UpdateExpertButtons();
    }

    private void SetFilterMode(string mode)
    {
        if (_filterMode == mode) return;
        _filterMode = mode;
        RenderRows();
    }

    private void SetFilterSlot(string slot)
    {
        if (_filterSlot == slot) return;
        if (_view is null || !_view.Lines.ContainsKey(slot)) return;
        _filterSlot = slot;
        RenderRows();
    }

    private void OnModeClick(object? sender, RoutedEventArgs e)
    {
        if (sender == _modeRecommended) SetFilterMode("Рекомендации");
        else if (sender == _modeAll) SetFilterMode("Все пакеты");
    }

    private void OnSlotClick(object? sender, RoutedEventArgs e)
    {
        if (sender == _slotSim1) SetFilterSlot(SlotOne);
        else if (sender == _slotSim2) SetFilterSlot(SlotTwo);
    }

    private void OnSimCard1Click(object? sender, PointerPressedEventArgs e) => SetFilterSlot(SlotOne);
    private void OnSimCard2Click(object? sender, PointerPressedEventArgs e) => SetFilterSlot(SlotTwo);

    private void OnSearchChanged(object? sender, TextChangedEventArgs e) => RenderRows();

    private void OnClearSearchClick(object? sender, RoutedEventArgs e)
    {
        if (_searchBox.Text?.Length > 0) _searchBox.Text = "";
    }

    private void OnRowSelectionChanged(object? sender, SelectionChangedEventArgs e)
    {
        if (_rowsList.SelectedItem is RowItem item)
        {
            _selectedRow = item.Row;
            string slot = _filterSlot;
            string notes = item.Row.Notes.TryGetValue(slot, out var note) ? note : "";
            string label = item.Row.Label;
            if (!string.IsNullOrEmpty(item.Row.Source))
            {
                string suffix = " · " + item.Row.Source;
                if (label.EndsWith(suffix, StringComparison.Ordinal))
                    label = label[..^suffix.Length];
            }
            _rowNote.Text = string.IsNullOrEmpty(notes) ? label : label + " · " + notes;
        }
        else
        {
            _selectedRow = null;
            _rowNote.Text = Localizer.T("packages.select_hint");
        }
        UpdateControls();
    }

    private void OnAssignClick(object? sender, RoutedEventArgs e)
    {
        if (_busy || _view is null || _selectedRow is null) return;
        string slot = _filterSlot;
        if (!_view.Lines.TryGetValue(slot, out var line) || line is null || !line.Usable) return;
        var combo = slot == SlotOne ? _planSim1 : _planSim2;
        var items = (slot == SlotOne ? _planItemsOne : _planItemsTwo);
        string? label = items.FirstOrDefault(l => l != Unchanged &&
            _choiceMaps[slot].TryGetValue(l, out var row) &&
            row.Choice.Identifier == _selectedRow.Choice.Identifier &&
            row.Choice.Version == _selectedRow.Choice.Version &&
            row.Choice.Path == _selectedRow.Choice.Path);
        int index = label is null ? -1 : items.IndexOf(label);
        if (index >= 0)
        {
            _updatingCombos = true;
            try { combo.SelectedIndex = index; }
            finally { _updatingCombos = false; }
            UpdateControls();
        }
    }

    private void OnPlanSelectionChanged(object? sender, SelectionChangedEventArgs e)
    {
        if (_updatingCombos) return;
        UpdateControls();
    }

    private Dictionary<string, ChoiceDto> SelectedChoices()
    {
        var result = new Dictionary<string, ChoiceDto>();
        if (_view is null) return result;
        void Add(string slot, ComboBox combo)
        {
            if (!_view.Lines.TryGetValue(slot, out var line) || line is null || !line.Usable) return;
            string? label = combo.SelectedItem as string;
            if (string.IsNullOrEmpty(label) || label == Unchanged) return;
            if (_choiceMaps[slot].TryGetValue(label, out var row))
            {
                result[slot] = new ChoiceDto
                {
                    Identifier = row.Choice.Identifier,
                    Version = row.Choice.Version,
                    Path = row.Choice.Path
                };
            }
        }
        Add(SlotOne, _planSim1);
        Add(SlotTwo, _planSim2);
        return result;
    }

    private void OnDownloadAllClick(object? sender, RoutedEventArgs e) => ShowPage("Загрузка пакетов");

    private async void OnUpdateBindingsClick(object? sender, RoutedEventArgs e)
    {
        if (_busy || _pendingConfirm is not null || _adapter is null || _view is null) return;
        _operationLabel = "Проверка обновлений привязок";
        _lastOutcome = null;
        SetBusy(true);
        SetOperationRunning();
        LogOperationStart();
        try
        {
            var plan = await _adapter.CallAsync<UpdatePlanDto>("update_plan", new { expert = _expertMode });
            if (plan.Updates.Count == 0)
            {
                if (plan.Blockers.Count > 0)
                {
                    string detailsLocalized = string.Join("\n", plan.Blockers.Concat(plan.NoUpdate));
                    string detailsRaw = string.Join("\n",
                        (plan.RawBlockers.Count > 0 ? plan.RawBlockers : plan.Blockers)
                        .Concat(plan.RawNoUpdate.Count > 0 ? plan.RawNoUpdate : plan.NoUpdate));
                    ApplyTranslatedOutcome("failed", "confirm.update_blocked", detailsLocalized, detailsRaw);
                    SetStatusKey("confirm.update_blocked_status", "error");
                }
                else
                {
                    string detailsLocalized = string.Join("\n", plan.NoUpdate);
                    string detailsRaw = string.Join("\n",
                        plan.RawNoUpdate.Count > 0 ? plan.RawNoUpdate : plan.NoUpdate);
                    ApplyTranslatedOutcome("unchanged", "confirm.update_none", detailsLocalized, detailsRaw,
                        prefixNewline: true);
                    SetStatusKey("confirm.update_none_status", "success");
                }
                return;
            }
            _activeUpdatePlan = plan;
            var selection = new Dictionary<string, bool>();
            foreach (var item in plan.Updates)
                if (!string.IsNullOrEmpty(item.Slot)) selection[item.Slot] = true;
            var info = new ConfirmInfo
            {
                Kind = "UPDATE",
                Title = Localizer.T("confirm.update_title"),
                Instruction = Localizer.T("confirm.update_instruction"),
                Transcript = string.Join("\n", plan.Warnings.Select(w => "⚠ " + w))
            };
            bool approved = await ShowLocalConfirmAsync(info, "update_plan", plan, null, selection);
            if (!approved)
            {
                ApplyLocalizedOutcome("cancelled", () => Localizer.F("status.operation_cancelled",
                    ("operation", Localizer.T("confirm.update_title"))));
                SetStatusFromOutcome("● " + _lastOutcome!.Message, "cancelled");
                return;
            }
            var slots = _planSelection.Where(s => s == SlotOne || s == SlotTwo).ToList();
            if (slots.Count == 0)
            {
                ApplyLocalizedOutcome("cancelled", () => Localizer.T("confirm.update_no_sim"));
                SetStatusFromOutcome("● " + _lastOutcome!.Message, "cancelled");
                return;
            }
            _operationLabel = "Обновление привязок";
            SetOperationRunning();
            LogOperationStart();
            var result = await _adapter.CallAsync<OperationResultDto>("update_apply",
                new { plan_id = plan.PlanId, slots }, ShowConfirmAsync);
            await RefreshInternalAsync(preserveStatus: true);
            ApplyOutcome(result.Outcome);
            SetStatusFromOutcome("● " + result.Outcome.Message, OutcomeKind(result.Outcome.Status));
        }
        catch (AdapterException ex)
        {
            string message = LocalizeAdapterError(ex);
            _lastOutcome = new OperationOutcomeDto { Status = "error", Message = message };
            SetStatus(message, "error");
            LogAdapterError(ex);
        }
        catch (Exception ex)
        {
            SetStatusKey("status.operation_error", "error", ("message", ex.Message));
            LogLocalizedError("status.operation_error", ex);
        }
        finally
        {
            _activeUpdatePlan = null;
            _operationLabel = "";
            SetBusy(false);
        }
    }

    private async void OnRollbackBindingsClick(object? sender, RoutedEventArgs e)
    {
        if (_busy || _pendingConfirm is not null || _adapter is null || _view is null) return;
        _operationLabel = "Проверка пакета восстановления";
        _lastOutcome = null;
        SetBusy(true);
        SetOperationRunning();
        LogOperationStart();
        try
        {
            var plan = await _adapter.CallAsync<RollbackPlanDto>("rollback_plan", new { expert = _expertMode });
            if (plan.Updates.Count == 0)
            {
                if (plan.Blockers.Count > 0)
                {
                    string detailsLocalized = string.Join("\n", plan.Blockers.Concat(plan.NoRollback));
                    string detailsRaw = string.Join("\n",
                        (plan.RawBlockers.Count > 0 ? plan.RawBlockers : plan.Blockers)
                        .Concat(plan.RawNoRollback.Count > 0 ? plan.RawNoRollback : plan.NoRollback));
                    ApplyTranslatedOutcome("failed", "confirm.rollback_blocked", detailsLocalized, detailsRaw);
                    SetStatusKey("confirm.rollback_blocked_status", "error");
                }
                else if (plan.NoRollback.Count > 0)
                {
                    string detailsLocalized = string.Join("\n", plan.NoRollback);
                    string detailsRaw = string.Join("\n",
                        plan.RawNoRollback.Count > 0 ? plan.RawNoRollback : plan.NoRollback);
                    ApplyTranslatedOutcome("unchanged", "confirm.rollback_none_required",
                        detailsLocalized, detailsRaw);
                    SetStatusKey("confirm.rollback_none_status", "success");
                }
                else
                {
                    ApplyLocalizedOutcome("cancelled", () => Localizer.T("confirm.rollback_unavailable"));
                    SetStatusFromOutcome("● " + _lastOutcome!.Message, "cancelled");
                }
                return;
            }
            _activeRollbackPlan = plan;
            var selection = new Dictionary<string, bool>();
            foreach (var item in plan.Updates)
                if (!string.IsNullOrEmpty(item.Slot)) selection[item.Slot] = true;
            string description;
            if (plan.Updates.All(i => i.ResumeReset))
                description = Localizer.T("confirm.rollback_resume_all");
            else if (plan.Updates.Any(i => i.ResumeReset))
                description = Localizer.T("confirm.rollback_resume_some");
            else
                description = Localizer.T("confirm.rollback_default");
            var info = new ConfirmInfo
            {
                Kind = "ROLLBACK",
                Title = Localizer.T("confirm.rollback_title"),
                Instruction = description
            };
            bool approved = await ShowLocalConfirmAsync(info, "rollback_plan", null, plan, selection);
            if (!approved)
            {
                ApplyLocalizedOutcome("cancelled", () => Localizer.F("status.operation_cancelled",
                    ("operation", Localizer.T("confirm.rollback_title"))));
                SetStatusFromOutcome("● " + _lastOutcome!.Message, "cancelled");
                return;
            }
            var slots = _planSelection.Where(s => s == SlotOne || s == SlotTwo).ToList();
            if (slots.Count == 0)
            {
                ApplyLocalizedOutcome("cancelled", () => Localizer.T("confirm.rollback_no_sim"));
                SetStatusFromOutcome("● " + _lastOutcome!.Message, "cancelled");
                return;
            }
            bool allResume = plan.Updates.Where(i => slots.Contains(i.Slot)).All(i => i.ResumeReset);
            _operationLabel = allResume ? "Продолжение отката" : "Откат обновления";
            SetOperationRunning();
            LogOperationStart();
            var result = await _adapter.CallAsync<OperationResultDto>("rollback_apply",
                new { plan_id = plan.PlanId, slots }, ShowConfirmAsync);
            await RefreshInternalAsync(preserveStatus: true);
            ApplyOutcome(result.Outcome);
            SetStatusFromOutcome("● " + result.Outcome.Message, OutcomeKind(result.Outcome.Status));
        }
        catch (AdapterException ex)
        {
            string message = LocalizeAdapterError(ex);
            _lastOutcome = new OperationOutcomeDto { Status = "error", Message = message };
            SetStatus(message, "error");
            LogAdapterError(ex);
        }
        catch (Exception ex)
        {
            SetStatusKey("status.operation_error", "error", ("message", ex.Message));
            LogLocalizedError("status.operation_error", ex);
        }
        finally
        {
            _activeRollbackPlan = null;
            _operationLabel = "";
            SetBusy(false);
        }
    }

    private async void OnBindClick(object? sender, RoutedEventArgs e)
    {
        if (_busy || _adapter is null || _view is null) return;
        var choices = SelectedChoices();
        if (choices.Count == 0) return;
        _pendingBindChoices = choices;
        SetBusy(true);
        _operationLabel = "Привязка пакетов";
        _lastOutcome = null;
        SetOperationRunning();
        try
        {
            var result = await _adapter.CallAsync<BindResultDto>("bind", new { choices, expert = _expertMode }, ShowConfirmAsync);
            await RefreshInternalAsync(preserveStatus: true);
            ApplyOutcome(result.Outcome);
            if (_lastOutcome is not null)
                SetStatusFromOutcome("● " + _lastOutcome.Message, OutcomeKind(_lastOutcome.Status));
        }
        catch (AdapterException ex)
        {
            string message = LocalizeAdapterError(ex);
            _lastOutcome = new OperationOutcomeDto { Status = "error", Message = message };
            SetStatus(message, "error");
            LogAdapterError(ex);
        }
        catch (Exception ex)
        {
            SetStatusKey("status.operation_error", "error", ("message", ex.Message));
            LogLocalizedError("status.operation_error", ex);
        }
        finally
        {
            _operationLabel = "";
            _pendingBindChoices = null;
            SetBusy(false);
        }
    }

    private void ApplyOutcome(OperationOutcomeDto outcome)
    {
        _lastOutcome = outcome;
        if (outcome is null) return;
        QueueKeyedOutcomeLog(outcome);
    }

    private void ApplyLocalizedOutcome(string status, Func<string> rebuild)
    {
        string message = rebuild();
        _lastOutcome = new OperationOutcomeDto { Status = status, Message = message };
        QueueLogLocalized(rebuild);
    }

    private void ApplyTranslatedOutcome(string status, string key,
        string detailsLocalized, string detailsRaw, bool prefixNewline = false)
    {
        string localizedDetails = prefixNewline && detailsLocalized.Length > 0
            ? "\n" + detailsLocalized : detailsLocalized;
        string rawDetails = prefixNewline && detailsRaw.Length > 0 ? "\n" + detailsRaw : detailsRaw;
        string message = Localizer.F(key, ("details", localizedDetails));
        string rawMessage = Localizer.FForLanguage("ru", key, ("details", rawDetails));
        _lastOutcome = new OperationOutcomeDto { Status = status, Message = message };
        QueueAdapterLog(message, rawMessage);
    }

    private void QueueKeyedOutcomeLog(OperationOutcomeDto outcome)
    {
        if (outcome.MessageI18n is not null && outcome.MessageI18n.Count > 0)
        {
            var messageMap = outcome.MessageI18n;
            var fallback = outcome.Message;
            QueueLogLocalized(() => messageMap.TryGetValue(_language, out var text) &&
                !string.IsNullOrEmpty(text) ? text : fallback);
            return;
        }
        if (!string.IsNullOrEmpty(outcome.MessageKey) && Localizer.HasKey(outcome.MessageKey))
        {
            string key = outcome.MessageKey;
            var argsCopy = outcome.MessageArgs is null
                ? new Dictionary<string, string>()
                : new Dictionary<string, string>(outcome.MessageArgs);
            var argsI18n = outcome.MessageArgsI18n;
            QueueLogLocalized(() =>
            {
                Dictionary<string, string> args = argsCopy;
                if (argsI18n is not null && argsI18n.TryGetValue(_language, out var localizedArgs) &&
                    localizedArgs is not null) args = localizedArgs;
                var pairs = args.Select(pair => (pair.Key, (object?)pair.Value)).ToArray();
                return pairs.Length == 0 ? Localizer.T(key) : Localizer.F(key, pairs);
            });
        }
        else
        {
            QueueLog(outcome.Message);
        }
    }

    private static string OutcomeKind(string? status) => status switch
    {
        "verified" or "unchanged" => "success",
        "cancelled" => "cancelled",
        "failed" or "unconfirmed" => "error",
        _ => "error"
    };

    private Task<bool> ShowConfirmAsync(ConfirmInfo info)
    {
        var tcs = new TaskCompletionSource<bool>(TaskCreationOptions.RunContinuationsAsynchronously);
        Dispatcher.UIThread.Post(() =>
        {
            if (_disposed) { tcs.TrySetResult(false); return; }
            ShowConfirmOnUi(info, tcs, "adapter", null, null, null);
        });
        if (info.Token.CanBeCanceled)
        {
            var registration = info.Token.Register(() =>
            {
                Dispatcher.UIThread.Post(() =>
                {
                    if (!ReferenceEquals(_pendingConfirm, info)) return;
                    _pendingConfirm = null;
                    _confirmTcs = null;
                    _confirmOverlay.IsVisible = false;
                    _confirmRegistration.Dispose();
                    _confirmRegistration = default;
                    SetStatusKey("status.confirm_cancelled", "cancelled");
                    UpdateControls();
                    tcs.TrySetResult(false);
                });
            });
            _confirmRegistration = registration;
        }
        return tcs.Task;
    }

    private Task<bool> ShowLocalConfirmAsync(ConfirmInfo info, string kind,
        UpdatePlanDto? updatePlan = null, RollbackPlanDto? rollbackPlan = null,
        Dictionary<string, bool>? selection = null)
    {
        var tcs = new TaskCompletionSource<bool>(TaskCreationOptions.RunContinuationsAsynchronously);
        if (Dispatcher.UIThread.CheckAccess())
        {
            if (_disposed || _pendingConfirm is not null) { tcs.TrySetResult(false); return tcs.Task; }
            ShowConfirmOnUi(info, tcs, kind, updatePlan, rollbackPlan, selection);
            return tcs.Task;
        }
        Dispatcher.UIThread.Post(() =>
        {
            if (_disposed || _pendingConfirm is not null) { tcs.TrySetResult(false); return; }
            ShowConfirmOnUi(info, tcs, kind, updatePlan, rollbackPlan, selection);
        });
        return tcs.Task;
    }

    private void ShowConfirmOnUi(ConfirmInfo info, TaskCompletionSource<bool> tcs, string kind,
        UpdatePlanDto? updatePlan, RollbackPlanDto? rollbackPlan, Dictionary<string, bool>? selection)
    {
        _pendingConfirm = info;
        _confirmTcs = tcs;
        _confirmKind = kind;
        _activeUpdatePlan = updatePlan;
        _activeRollbackPlan = rollbackPlan;
        _planSelection.Clear();
        if (selection is not null)
            foreach (var (slot, enabled) in selection)
                if (enabled) _planSelection.Add(slot);
        _confirmSummary.IsVisible = false;
        _confirmTranscriptPanel.IsVisible = false;
        RefreshPendingConfirmLanguage();
        _confirmOverlay.IsVisible = true;
        SetStatusKey("status.confirm_required", "waiting");
        UpdateControls();
        _confirmCancelButton.Focus();
    }

    private string LocalizedLineOperator(SimLineDto? line)
    {
        if (line is null) return "";
        if (line.OperatorI18n is not null && line.OperatorI18n.TryGetValue(_language, out var value) &&
            !string.IsNullOrEmpty(value)) return value;
        return line.Operator;
    }

    private string LocalizedLineProfile(SimLineDto? line)
    {
        if (line is null) return "";
        if (line.ProfileI18n is not null && line.ProfileI18n.TryGetValue(_language, out var value) &&
            !string.IsNullOrEmpty(value)) return value;
        return line.Profile;
    }

    private string LocalizedStatusField(SimLineDto? line, string field, string fallback)
    {
        if (line?.StatusFieldsI18n is not null &&
            line.StatusFieldsI18n.TryGetValue(_language, out var fields) && fields is not null &&
            fields.TryGetValue(field, out var localized) && !string.IsNullOrEmpty(localized))
            return localized;
        if (line?.StatusFields is not null && line.StatusFields.TryGetValue(field, out var raw))
            return raw;
        return fallback;
    }

    private string LocalizedLineStatus(SimLineDto? line)
    {
        if (line is null) return "";
        string key = line.StatusKey ?? "";
        if (!string.IsNullOrEmpty(key) && Localizer.HasKey(key))
        {
            if (key == "backend.line_missing")
                return Localizer.F(key, ("fields", LocalizedStatusField(line, "fields", "")));
            return Localizer.T(key);
        }
        if (line.StatusI18n is not null && line.StatusI18n.TryGetValue(_language, out var status) &&
            !string.IsNullOrEmpty(status)) return status;
        return line.Status;
    }

    private void ApplyViewLanguageMaps()
    {
        if (_view is null) return;
        foreach (var line in _view.Lines.Values)
        {
            if (line is null) continue;
            if (line.OperatorI18n is not null && line.OperatorI18n.TryGetValue(_language, out var op) &&
                !string.IsNullOrEmpty(op)) line.Operator = op;
            if (line.ProfileI18n is not null && line.ProfileI18n.TryGetValue(_language, out var profile) &&
                !string.IsNullOrEmpty(profile)) line.Profile = profile;
            if (line.NativeProfileI18n is not null && line.NativeProfileI18n.TryGetValue(_language, out var nativeProfile))
                line.NativeProfile = nativeProfile ?? "";
            string status = LocalizedLineStatus(line);
            if (!string.IsNullOrEmpty(status)) line.Status = status;
        }
    }

    private string LocalizedOutcomeMessage(OperationOutcomeDto outcome)
    {
        if (outcome.MessageI18n is not null &&
            outcome.MessageI18n.TryGetValue(_language, out var localized) && !string.IsNullOrEmpty(localized))
            return localized;
        if (!string.IsNullOrEmpty(outcome.MessageKey) && Localizer.HasKey(outcome.MessageKey))
        {
            Dictionary<string, string>? args = null;
            if (outcome.MessageArgsI18n is not null)
                outcome.MessageArgsI18n.TryGetValue(_language, out args);
            args ??= outcome.MessageArgs;
            if (args is null || args.Count == 0) return Localizer.T(outcome.MessageKey);
            return Localizer.F(outcome.MessageKey,
                args.Select(pair => (pair.Key, (object?)pair.Value)).ToArray());
        }
        return outcome.Message;
    }

    private string PickLocalized(IReadOnlyDictionary<string, string>? map, string fallback)
    {
        if (map is not null && map.TryGetValue(_language, out var value) && !string.IsNullOrEmpty(value))
            return value;
        return fallback;
    }

    private List<string> PickLocalizedList(IReadOnlyDictionary<string, List<string>>? map, List<string> fallback)
    {
        if (map is not null && map.TryGetValue(_language, out var value) && value is not null)
            return value;
        return fallback;
    }

    private void RefreshPendingConfirmLanguage()
    {
        if (_pendingConfirm is null) return;
        var info = _pendingConfirm;
        string title;
        string instruction;
        string summary;
        string transcript;
        if (_confirmKind == "update_plan" && _activeUpdatePlan is not null)
        {
            title = Localizer.T("confirm.update_title");
            instruction = Localizer.T("confirm.update_instruction");
            var warnings = PickLocalizedList(_activeUpdatePlan.WarningsI18n, _activeUpdatePlan.Warnings);
            summary = "";
            transcript = string.Join("\n", warnings.Select(w => "⚠ " + w));
        }
        else if (_confirmKind == "rollback_plan" && _activeRollbackPlan is not null)
        {
            title = Localizer.T("confirm.rollback_title");
            if (_activeRollbackPlan.Updates.All(i => i.ResumeReset))
                instruction = Localizer.T("confirm.rollback_resume_all");
            else if (_activeRollbackPlan.Updates.Any(i => i.ResumeReset))
                instruction = Localizer.T("confirm.rollback_resume_some");
            else
                instruction = Localizer.T("confirm.rollback_default");
            summary = "";
            transcript = "";
        }
        else if (_confirmKind == "download")
        {
            title = Localizer.T("download.confirm_title");
            instruction = Localizer.T("download.confirm_instruction");
            summary = _downloadConfirmTarget is not null
                ? Localizer.F("download.confirm_summary", ("target", TargetLabel(_downloadConfirmTarget)))
                : info.Summary;
            transcript = "";
        }
        else
        {
            title = PickLocalized(info.TitleI18n, info.Title);
            instruction = PickLocalized(info.InstructionI18n, info.Instruction);
            summary = info.SummaryI18n is not null ? PickLocalized(info.SummaryI18n, info.Summary) : info.Summary;
            transcript = info.TranscriptI18n is not null ? PickLocalized(info.TranscriptI18n, info.Transcript) : info.Transcript;
            info.Title = title;
            info.Instruction = instruction;
            info.Summary = summary;
            info.Transcript = transcript;
        }
        if (string.IsNullOrEmpty(title)) title = Localizer.T("confirm.title_default");
        info.Title = title;
        info.Instruction = instruction;
        info.Summary = summary;
        info.Transcript = transcript;
        _confirmTitle.Text = title;
        _confirmInstruction.Text = instruction;
        _confirmSummary.Text = summary;
        _confirmTranscript.Text = transcript;
        _confirmDetailsButton.IsVisible = !string.IsNullOrWhiteSpace(transcript);
        _confirmAcceptButton.Content = title;
        PopulateConfirmCards(info);
    }

    private TextBlock AddConfirmText(string text, string? brushKey = null, double top = 0, double bottom = 0,
        bool bold = false)
    {
        var block = new TextBlock
        {
            Text = text,
            TextWrapping = TextWrapping.Wrap,
            Margin = new Thickness(0, top, 0, bottom)
        };
        if (!string.IsNullOrEmpty(brushKey)) block.Foreground = GetBrush(brushKey);
        if (bold) block.FontWeight = FontWeight.Bold;
        _confirmCardsHost.Children.Add(block);
        return block;
    }

    private static List<string> ExtractBindSummaryLines(ConfirmInfo info)
    {
        var result = new List<string>();
        var seen = new HashSet<string>(StringComparer.Ordinal);
        bool useSummary = !string.IsNullOrEmpty(info.Summary);
        string display = (useSummary ? info.Summary : info.Transcript).Replace("\r\n", "\n");
        string raw = (useSummary
            ? (string.IsNullOrEmpty(info.RawSummary) ? info.Summary : info.RawSummary)
            : (string.IsNullOrEmpty(info.RawTranscript) ? info.Transcript : info.RawTranscript))
            .Replace("\r\n", "\n");
        if (string.IsNullOrEmpty(display) && string.IsNullOrEmpty(raw)) return result;
        string[] displayLines = display.Split('\n');
        string[] rawLines = raw.Split('\n');
        bool aligned = displayLines.Length == rawLines.Length;
        int count = aligned ? rawLines.Length : displayLines.Length;
        for (int index = 0; index < count; index++)
        {
            string rawLine = aligned ? rawLines[index].Trim() : "";
            string line = displayLines[index].Trim();
            if (line.Length == 0) continue;
            string check = aligned ? rawLine : line;
            if (check == "План:") continue;
            if (check.StartsWith("SIM 1 →", StringComparison.Ordinal) ||
                check.StartsWith("SIM 2 →", StringComparison.Ordinal) ||
                check.StartsWith("SIM 1 ->", StringComparison.Ordinal) ||
                check.StartsWith("SIM 2 ->", StringComparison.Ordinal)) continue;
            if (seen.Add(line)) result.Add(line);
        }
        return result;
    }

    private void PopulateConfirmCards(ConfirmInfo info)
    {
        _confirmCardsHost.Children.Clear();
        string details = "";
        if (_view is not null && !string.IsNullOrEmpty(_view.Device.Product))
        {
            var d = _view.Device;
            string name = string.IsNullOrEmpty(d.Name) ? d.Product : d.Name;
            details = Localizer.F("common.device_details", ("name", name), ("product", d.Product),
                ("version", d.Version), ("build", d.Build));
        }
        _confirmDetails.Text = details;
        _confirmDetails.IsVisible = !string.IsNullOrEmpty(details);
        if (_confirmKind == "update_plan" && _activeUpdatePlan is not null)
        {
            PopulateUpdateConfirmCards(_activeUpdatePlan);
            return;
        }
        if (_confirmKind == "rollback_plan" && _activeRollbackPlan is not null)
        {
            PopulateRollbackConfirmCards(_activeRollbackPlan);
            return;
        }
        if (_confirmKind == "download")
        {
            if (!string.IsNullOrWhiteSpace(info.Summary)) AddConfirmText(info.Summary);
            return;
        }
        bool bind = info.Kind is "INSTALL" or "RETRY" ||
            info.Title == Localizer.T("confirm.action.INSTALL.title") ||
            info.Title == Localizer.T("confirm.action.RETRY.title") ||
            info.Title.Contains("Привязать", StringComparison.OrdinalIgnoreCase) ||
            info.Title.Contains("Повторить", StringComparison.OrdinalIgnoreCase);
        if (!bind || _view is null)
        {
            if (!string.IsNullOrWhiteSpace(info.Summary)) AddConfirmText(info.Summary);
            return;
        }
        foreach (var line in ExtractBindSummaryLines(info))
        {
            bool warning = line.StartsWith("⚠", StringComparison.Ordinal) ||
                           line.StartsWith("ВНИМАНИЕ:", StringComparison.Ordinal) ||
                           line.StartsWith("WARNING:", StringComparison.Ordinal) ||
                           line.StartsWith("Предупреждение:", StringComparison.Ordinal) ||
                           line.StartsWith("Warning:", StringComparison.Ordinal) ||
                           line.Contains("несовместим", StringComparison.OrdinalIgnoreCase) ||
                           line.Contains("incompatib", StringComparison.OrdinalIgnoreCase) ||
                           line.Contains("нет;", StringComparison.Ordinal);
            AddConfirmText(line, top: 5, bold: warning);
        }
        var choices = _pendingBindChoices ?? new Dictionary<string, ChoiceDto>();
        ConfirmCardLangDto? cardLang = null;
        if (info.CardsI18n is not null && info.CardsI18n.TryGetValue(_language, out var foundCardLang))
            cardLang = foundCardLang;
        foreach (var (slot, number) in new[] { (SlotOne, 1), (SlotTwo, 2) })
        {
            if (!_view.Lines.TryGetValue(slot, out var line) || line is null || !line.Usable) continue;
            string cardOperator = LocalizedLineOperator(line);
            if (cardLang is not null && cardLang.Lines.TryGetValue(slot, out var cardOperatorValue) &&
                !string.IsNullOrEmpty(cardOperatorValue))
                cardOperator = cardOperatorValue;
            string title = $"SIM {number}" + (string.IsNullOrEmpty(cardOperator) ? "" : $" · {cardOperator}");
            AddConfirmText(title, bold: true, top: 7);
            string current = $"{LocalizedLineProfile(line)} {line.Version}".Trim();
            if (!choices.TryGetValue(slot, out var choice) || choice is null)
            {
                AddConfirmText(Localizer.T("confirm.no_changes"), "MutedBrush");
                AddConfirmText(Localizer.F("common.current", ("value", current)));
                AddConfirmText(Localizer.T("confirm.not_selected"), "MutedBrush", bottom: 7);
                continue;
            }
            string identifier = choice.Identifier.StartsWith("com.apple.", StringComparison.Ordinal)
                ? choice.Identifier.Substring("com.apple.".Length) : choice.Identifier;
            string proposed = $"{identifier} {choice.Version}".Trim();
            var row = _view.Rows.FirstOrDefault(r =>
                r.Choice.Identifier == choice.Identifier &&
                r.Choice.Version == choice.Version &&
                r.Choice.Path == choice.Path);
            string note = "";
            if (row is not null && row.Notes.TryGetValue(slot, out var rowNote)) note = rowNote;
            string rowCompatibility = row?.Compatibility ?? "";
            string rowCacheWarning = row is not null && row.Cached ? (row.CacheWarning ?? "") : "";
            if (cardLang is not null && cardLang.Rows.TryGetValue(slot, out var cardRow) && cardRow is not null)
            {
                if (!string.IsNullOrEmpty(cardRow.Note)) note = cardRow.Note;
                if (!string.IsNullOrEmpty(cardRow.Compatibility)) rowCompatibility = cardRow.Compatibility;
                if (!string.IsNullOrEmpty(cardRow.CacheWarning)) rowCacheWarning = cardRow.CacheWarning;
            }
            AddConfirmText(Localizer.T("confirm.will_install"), "MutedBrush");
            AddConfirmText(Localizer.F("common.current", ("value", current)) + "\n" +
                Localizer.F("common.proposed", ("value", proposed)));
            bool cacheWarning = row is not null && row.Cached && !string.IsNullOrEmpty(rowCacheWarning);
            string compatibility = cacheWarning
                ? rowCacheWarning
                : !string.IsNullOrEmpty(rowCompatibility)
                    ? rowCompatibility
                    : Localizer.T("confirm.bundle_compatible");
            string combined = string.IsNullOrEmpty(info.RawSummary) && string.IsNullOrEmpty(info.RawTranscript)
                ? (info.Summary ?? "") + "\n" + (info.Transcript ?? "")
                : (info.RawSummary ?? "") + "\n" + (info.RawTranscript ?? "");
            bool noRollbackPackage = combined.Contains("без заранее подготовленного пакета отката", StringComparison.OrdinalIgnoreCase);
            string rollback = noRollbackPackage
                ? Localizer.T("confirm.rollback_not_prepared")
                : Localizer.T("confirm.rollback_original");
            AddConfirmText(Localizer.F("common.compatibility", ("value", compatibility)) + "\n" +
                Localizer.F("common.rollback", ("value", rollback)),
                cacheWarning || noRollbackPackage ? "StatusErrorBrush" : null);
            if (!string.IsNullOrEmpty(note)) AddConfirmText(note, "MutedBrush", bottom: 7);
            else AddConfirmText("", bottom: 7);
        }
    }

    private void AddPlanSlotCard(string slot, int number, SimLineDto? line, string current, string proposed,
        string compatibility, string rollback, string status, List<string>? details, bool selectable,
        string? reason, string? extra)
    {
        string headerOperator = LocalizedLineOperator(line);
        string header = $"SIM {number}" + (!string.IsNullOrEmpty(headerOperator) ? $" · {headerOperator}" : "");
        var card = new Border { Margin = new Thickness(0, 6, 0, 0), Padding = new Thickness(8) };
        card.Classes.Add("field");
        var panel = new StackPanel();
        if (selectable)
        {
            bool selected = _planSelection.Contains(slot);
            var toggle = new Button
            {
                Content = (selected ? "☑ " : "☐ ") + header,
                Height = 31,
                HorizontalAlignment = HorizontalAlignment.Stretch,
                HorizontalContentAlignment = HorizontalAlignment.Left,
                Tag = slot
            };
            if (selected) toggle.Classes.Add("primary");
            toggle.Click += OnConfirmPlanSlotClick;
            panel.Children.Add(toggle);
        }
        else
        {
            panel.Children.Add(new TextBlock { Text = header, FontWeight = FontWeight.Bold, Margin = new Thickness(4, 4, 4, 2) });
        }
        panel.Children.Add(new TextBlock
        {
            Text = Localizer.F("common.current", ("value", current)) + "\n" +
                Localizer.F("common.proposed", ("value", proposed)),
            TextWrapping = TextWrapping.Wrap,
            Margin = new Thickness(4, 4, 4, 0)
        });
        if (!string.IsNullOrEmpty(compatibility) && compatibility != "—")
            panel.Children.Add(new TextBlock { Text = Localizer.F("common.compatibility", ("value", compatibility)), TextWrapping = TextWrapping.Wrap, Margin = new Thickness(4, 2, 4, 0) });
        if (!string.IsNullOrEmpty(rollback) && rollback != "—")
            panel.Children.Add(new TextBlock { Text = Localizer.F("common.rollback", ("value", rollback)), TextWrapping = TextWrapping.Wrap, Margin = new Thickness(4, 2, 4, 0) });
        panel.Children.Add(new TextBlock
        {
            Text = string.IsNullOrEmpty(status) ? "—" : Localizer.F("common.status", ("value", status)),
            TextWrapping = TextWrapping.Wrap,
            Foreground = GetBrush("MutedBrush"),
            Margin = new Thickness(4, 2, 4, 0)
        });
        if (details is not null)
            foreach (var detail in details)
                if (!string.IsNullOrWhiteSpace(detail))
                    panel.Children.Add(new TextBlock { Text = "• " + detail, TextWrapping = TextWrapping.Wrap, Margin = new Thickness(4, 2, 4, 0) });
        if (!string.IsNullOrEmpty(reason))
            panel.Children.Add(new TextBlock { Text = reason, TextWrapping = TextWrapping.Wrap, Foreground = GetBrush("MutedBrush"), Margin = new Thickness(4, 2, 4, 0) });
        if (!string.IsNullOrEmpty(extra))
            panel.Children.Add(new TextBlock { Text = extra, TextWrapping = TextWrapping.Wrap, Margin = new Thickness(4, 4, 4, 0) });
        card.Child = panel;
        _confirmCardsHost.Children.Add(card);
    }

    private void PopulateUpdateConfirmCards(UpdatePlanDto plan)
    {
        var updates = plan.Updates ?? new List<UpdatePlanItemDto>();
        var blockers = PickLocalizedList(plan.BlockersI18n, plan.Blockers ?? new List<string>());
        var noUpdate = PickLocalizedList(plan.NoUpdateI18n, plan.NoUpdate ?? new List<string>());
        foreach (var (slot, number) in new[] { (SlotOne, 1), (SlotTwo, 2) })
        {
            var item = updates.FirstOrDefault(u => SlotsEqual(u.Slot, slot));
            SimLineDto? line = null;
            if (_view is not null) _view.Lines.TryGetValue(slot, out line);
            if (item is not null)
            {
                var displayLine = item.Line ?? line ?? new SimLineDto();
                string current = $"{LocalizedLineProfile(displayLine)} {displayLine.Version}".Trim();
                if (string.IsNullOrEmpty(current) && line is not null) current = $"{LocalizedLineProfile(line)} {line.Version}".Trim();
                var profile = item.Profile ?? new ProfileDto();
                string profileLabel = profile.LabelI18n is not null
                    ? PickLocalized(profile.LabelI18n, profile.Label) : profile.Label;
                string proposed = !string.IsNullOrEmpty(profileLabel) ? profileLabel
                    : $"{profile.Identifier.Replace("com.apple.", "")} {profile.Version}".Trim();
                string profileCompat = profile.CompatibilityI18n is not null
                    ? PickLocalized(profile.CompatibilityI18n, profile.Compatibility) : profile.Compatibility;
                string compat = string.IsNullOrEmpty(profileCompat)
                    ? Localizer.T("confirm.technically_compatible") : profileCompat;
                string currentVersion = displayLine.Version;
                if (string.IsNullOrEmpty(currentVersion) && line is not null) currentVersion = line.Version;
                string status = UpdateVersionStatus(currentVersion, profile.Version);
                var changes = PickLocalizedList(item.ChangesI18n, item.Changes ?? new List<string>());
                AddPlanSlotCard(slot, number, line ?? displayLine, current, proposed, compat,
                    Localizer.T("confirm.update_detail_signed"),
                    status, changes, true, null, null);
            }
            else if (line is not null)
            {
                string prefix = $"SIM {number}";
                var reasons = blockers.Concat(noUpdate).Where(x => x.StartsWith(prefix, StringComparison.Ordinal)).ToList();
                AddPlanSlotCard(slot, number, line, $"{LocalizedLineProfile(line)} {line.Version}".Trim(),
                    Localizer.T("common.unchanged"), "—", "—",
                    reasons.Count > 0 ? Localizer.T("confirm.update_not_participating") : Localizer.T("confirm.no_changes"),
                    null, false,
                    reasons.Count > 0 ? string.Join("; ", reasons) : Localizer.T("confirm.update_no_applicable"), null);
            }
        }
        if (blockers.Count > 0) AddConfirmText(string.Join("\n", blockers), "MutedBrush", top: 6);
        foreach (var warning in PickLocalizedList(plan.WarningsI18n, plan.Warnings ?? new List<string>()))
            if (!string.IsNullOrWhiteSpace(warning)) AddConfirmText("⚠ " + warning, top: 6);
    }

    private static string UpdateVersionStatus(string? currentVersion, string? proposedVersion)
    {
        int? comparison = CompareCarrierVersions(proposedVersion, currentVersion);
        return comparison switch
        {
            1 => Localizer.T("confirm.status_newer"),
            -1 => Localizer.T("confirm.status_downgrade"),
            0 => Localizer.T("confirm.status_reinstall"),
            _ => Localizer.T("confirm.status_change")
        };
    }

    private static int? CompareCarrierVersions(string? left, string? right)
    {
        var a = ParseCarrierVersion(left);
        var b = ParseCarrierVersion(right);
        if (a.Count == 0 || b.Count == 0) return null;
        int count = Math.Max(a.Count, b.Count);
        for (int i = 0; i < count; i++)
        {
            int av = i < a.Count ? a[i] : 0;
            int bv = i < b.Count ? b[i] : 0;
            if (av != bv) return av < bv ? -1 : 1;
        }
        return 0;
    }

    private static List<int> ParseCarrierVersion(string? value)
    {
        var parts = new List<int>();
        foreach (var raw in (value ?? "").Trim().Split('.'))
        {
            var part = raw.Trim();
            int digits = 0;
            while (digits < part.Length && char.IsDigit(part[digits])) digits++;
            if (digits == 0) break;
            if (!int.TryParse(part.AsSpan(0, digits), NumberStyles.None,
                    CultureInfo.InvariantCulture, out int number)) break;
            parts.Add(number);
        }
        return parts;
    }

    private void PopulateRollbackConfirmCards(RollbackPlanDto plan)
    {
        var updates = plan.Updates ?? new List<RollbackPlanItemDto>();
        var blockers = PickLocalizedList(plan.BlockersI18n, plan.Blockers ?? new List<string>());
        var noRollback = PickLocalizedList(plan.NoRollbackI18n, plan.NoRollback ?? new List<string>());
        foreach (var (slot, number) in new[] { (SlotOne, 1), (SlotTwo, 2) })
        {
            var item = updates.FirstOrDefault(u => SlotsEqual(u.Slot, slot));
            SimLineDto? line = null;
            if (_view is not null) _view.Lines.TryGetValue(slot, out line);
            if (item is not null)
            {
                var displayLine = item.Line ?? line ?? new SimLineDto();
                string current = $"{LocalizedLineProfile(displayLine)} {displayLine.Version}".Trim();
                if (string.IsNullOrEmpty(current) && line is not null) current = $"{LocalizedLineProfile(line)} {line.Version}".Trim();
                var profile = item.Profile ?? new ProfileDto();
                string profileLabel = profile.LabelI18n is not null
                    ? PickLocalized(profile.LabelI18n, profile.Label) : profile.Label;
                string proposed = !string.IsNullOrEmpty(profileLabel) ? profileLabel
                    : $"{profile.Identifier.Replace("com.apple.", "")} {profile.Version}".Trim();
                string rollback = item.ResumeReset ? Localizer.T("confirm.rollback_resume_label") : Localizer.T("confirm.rollback_reset_restore");
                string status = item.ResumeReset ? Localizer.T("confirm.rollback_confirmed_status") : Localizer.T("confirm.rollback_independent_status");
                AddPlanSlotCard(slot, number, line ?? displayLine, current, proposed, Localizer.T("confirm.rollback_exact"),
                    rollback, status,
                    new List<string> { item.ResumeReset ? Localizer.T("confirm.rollback_resume_detail") : Localizer.T("confirm.rollback_reset_detail") },
                    true, null, null);
            }
            else if (line is not null)
            {
                string prefix = $"SIM {number}";
                var reasons = blockers.Concat(noRollback).Where(x => x.StartsWith(prefix, StringComparison.Ordinal)).ToList();
                if (reasons.Count > 0)
                    AddPlanSlotCard(slot, number, line, $"{LocalizedLineProfile(line)} {line.Version}".Trim(),
                        Localizer.T("common.unchanged"), "—", "—",
                        Localizer.T("confirm.rollback_not_participating"), null, false, string.Join("; ", reasons), null);
                else
                    AddPlanSlotCard(slot, number, line, $"{LocalizedLineProfile(line)} {line.Version}".Trim(),
                        Localizer.T("common.unchanged"), "—", "—",
                        Localizer.T("confirm.no_changes"), null, false,
                        Localizer.T("confirm.rollback_no_recovery"), null);
            }
        }
        var globalBlockers = blockers.Where(x => !x.StartsWith("SIM ", StringComparison.Ordinal)).ToList();
        if (globalBlockers.Count > 0) AddConfirmText(string.Join("\n", globalBlockers), "MutedBrush", top: 6);
    }

    private static bool SlotsEqual(string? a, string? b) =>
        string.Equals(a ?? "", b ?? "", StringComparison.OrdinalIgnoreCase);

    private void OnConfirmPlanSlotClick(object? sender, RoutedEventArgs e)
    {
        if (sender is not Button button || button.Tag is not string slot) return;
        if (_confirmKind is not ("update_plan" or "rollback_plan")) return;
        if (_planSelection.Contains(slot)) _planSelection.Remove(slot);
        else _planSelection.Add(slot);
        if (_pendingConfirm is not null) PopulateConfirmCards(_pendingConfirm);
        UpdateControls();
    }

    private IBrush GetBrush(string key) =>
        this.TryFindResource(key, out var value) && value is IBrush brush ? brush : Brushes.Gray;

    private void OnConfirmDetailsClick(object? sender, RoutedEventArgs e)
    {
        _confirmTranscriptPanel.IsVisible = !_confirmTranscriptPanel.IsVisible;
    }

    private void CompleteConfirm(bool approved)
    {
        var tcs = _confirmTcs;
        var pending = _pendingConfirm;
        _confirmRegistration.Dispose();
        _confirmRegistration = default;
        _confirmTcs = null;
        _pendingConfirm = null;
        _confirmOverlay.IsVisible = false;
        if (approved && _busy)
            SetOperationRunning();
        else if (!approved)
            SetStatus(Localizer.F("status.operation_cancelled",
                ("operation", pending?.Title ?? Localizer.T("confirm.title_default"))), "cancelled");
        UpdateControls();
        tcs?.TrySetResult(approved);
    }

    private void OnConfirmCancelClick(object? sender, RoutedEventArgs e) => CompleteConfirm(false);
    private void OnConfirmAcceptClick(object? sender, RoutedEventArgs e)
    {
        if (_confirmKind is "update_plan" or "rollback_plan" && _planSelection.Count == 0)
        {
            SetStatusKey("status.no_sim_selected", "waiting");
            return;
        }
        CompleteConfirm(true);
    }

    private void OnKeyDown(object? sender, KeyEventArgs e)
    {
        if (e.Key == Key.Escape && _confirmOverlay.IsVisible)
        {
            CompleteConfirm(false);
            e.Handled = true;
        }
    }

    // ---------- Reset page ----------
    private void OnResetCardButtonClick(object? sender, RoutedEventArgs e)
    {
        if (sender is Button b && b.Tag is string slot) ToggleResetSlot(slot);
    }

    private void OnResetCardBorderPressed(object? sender, PointerPressedEventArgs e)
    {
        if (sender is not Border border || border.Tag is not string slot) return;
        if (e.Source is Visual visual && (visual is Button || visual.FindAncestorOfType<Button>() is not null)) return;
        ToggleResetSlot(slot);
        e.Handled = true;
    }

    private void ToggleResetSlot(string slot)
    {
        if (_busy || _view is null) return;
        if (!_view.Lines.TryGetValue(slot, out var line) || line is null || !line.Usable) return;
        _resetSelected[slot] = !_resetSelected.GetValueOrDefault(slot);
        UpdateControls();
    }

    private bool AnyResetSelected()
    {
        if (_view is null) return false;
        foreach (var slot in new[] { SlotOne, SlotTwo })
        {
            if (_resetSelected.GetValueOrDefault(slot) &&
                _view.Lines.TryGetValue(slot, out var line) && line is not null && line.Usable)
                return true;
        }
        return false;
    }

    private void UpdateResetCards()
    {
        UpdateResetCard(SlotOne, _resetCard1, _resetSim1Button, _resetSim1Label);
        UpdateResetCard(SlotTwo, _resetCard2, _resetSim2Button, _resetSim2Label);
    }

    private void UpdateResetCard(string slot, Border card, Button title, TextBlock label)
    {
        SimLineDto? line = null;
        bool hasView = _view is not null;
        if (hasView) _view!.Lines.TryGetValue(slot, out line);
        int number = slot == SlotOne ? 1 : 2;
        title.Content = line is not null
            ? Localizer.F("common.sim_operator", ("number", number), ("operator", line.Operator))
            : Localizer.F("common.sim", ("number", number));
        if (!hasView) label.Text = Localizer.T("device.no_fresh_short");
        else if (line is null) label.Text = Localizer.T("device.line_not_found");
        else
        {
            string current = $"{line.Profile} {line.Version}".Trim();
            string native = string.IsNullOrEmpty(line.NativeProfile)
                ? Localizer.T("reset.unknown") : line.NativeProfile;
            string text = Localizer.F("reset.current_profile", ("profile", current)) + "\n" +
                Localizer.F("reset.native_profile", ("profile", native));
            if (!string.IsNullOrEmpty(line.BaselineProfile))
                text += "\n" + Localizer.F("reset.baseline_profile", ("profile", line.BaselineProfile));
            if (!line.Usable) text += "\n" + Localizer.T("reset.line_unavailable");
            label.Text = text;
        }
        bool usable = !_busy && hasView && line is not null && line.Usable;
        title.IsEnabled = usable;
        bool selected = usable && _resetSelected.GetValueOrDefault(slot);
        if (selected) card.Classes.Add("active"); else card.Classes.Remove("active");
        if (selected) label.Classes.Add("selected"); else label.Classes.Remove("selected");
        SetPrimary(title, selected);
    }

    private async void OnResetSubmitClick(object? sender, RoutedEventArgs e)
    {
        if (!_resetSubmitButton.IsEnabled || _busy || _pendingConfirm is not null || _adapter is null || _view is null) return;
        var slots = new List<string>();
        foreach (var slot in new[] { SlotOne, SlotTwo })
            if (_resetSelected.GetValueOrDefault(slot) &&
                _view.Lines.TryGetValue(slot, out var line) && line is not null && line.Usable)
                slots.Add(slot);
        if (slots.Count == 0) return;
        _operationLabel = "Сброс привязок";
        _lastOutcome = null;
        SetBusy(true);
        SetOperationRunning();
        LogOperationStart();
        try
        {
            var result = await _adapter.CallAsync<OperationResultDto>("reset", new { slots, expert = _expertMode }, ShowConfirmAsync);
            await RefreshInternalAsync(preserveStatus: true);
            if (result.Outcome.Status is "verified" or "unchanged")
            {
                _resetSelected[SlotOne] = false;
                _resetSelected[SlotTwo] = false;
                UpdateResetCards();
            }
            ApplyOutcome(result.Outcome);
            SetStatusFromOutcome("● " + result.Outcome.Message, OutcomeKind(result.Outcome.Status));
        }
        catch (AdapterException ex)
        {
            string message = LocalizeAdapterError(ex);
            _lastOutcome = new OperationOutcomeDto { Status = "error", Message = message };
            SetStatus(message, "error");
            LogAdapterError(ex);
        }
        catch (Exception ex)
        {
            SetStatusKey("status.operation_error", "error", ("message", ex.Message));
            LogLocalizedError("status.operation_error", ex);
        }
        finally
        {
            _operationLabel = "";
            SetBusy(false);
            UpdateControls();
        }
    }

    // ---------- Download page ----------
    private void InitDownloadPage()
    {
        _deviceModels.Clear();
        _modelHardware.Clear();
        var products = new List<string>();
        if (_hello is not null)
        {
            foreach (var model in _hello.DeviceModels)
            {
                if (string.IsNullOrEmpty(model.Product)) continue;
                products.Add(model.Product);
                _deviceModels[model.Product] = model;
                _modelHardware[model.Product] = model.Hardware;
            }
        }
        _firmwareMap = new Dictionary<string, FirmwareRecordDto>();
        _updatingDownload = true;
        try
        {
            _downloadModel.ItemsSource = products;
            _downloadModel.SelectedIndex = -1;
            _downloadBoard.Text = "";
            _downloadFirmware.ItemsSource = Array.Empty<string>();
            _downloadFirmware.SelectedIndex = -1;
        }
        finally { _updatingDownload = false; }
        ResetDownloadTarget();
    }

    private void ResetDownloadTarget()
    {
        _downloadCountTotal.Text = "—";
        _downloadCountCached.Text = "—";
        _downloadCountMissing.Text = "—";
        _downloadCountErrors.Text = "—";
        _downloadTargetText.Text = Localizer.T("download.not_checked");
        _downloadProgressLabel.Text = Localizer.T("download.not_started");
    }

    private bool DownloadFirmwareSelected() =>
        _downloadFirmware.SelectedItem is string text && !string.IsNullOrWhiteSpace(text) &&
        _firmwareMap.ContainsKey(text);

    private void OnDownloadModelChanged(object? sender, SelectionChangedEventArgs e)
    {
        if (_updatingDownload) return;
        string product = _downloadModel.SelectedItem as string ?? "";
        _downloadBoard.Text = !string.IsNullOrEmpty(product) && _modelHardware.TryGetValue(product, out var hw) ? hw : "";
        _firmwareMap.Clear();
        _updatingDownload = true;
        try
        {
            _downloadFirmware.ItemsSource = Array.Empty<string>();
            _downloadFirmware.SelectedIndex = -1;
        }
        finally { _updatingDownload = false; }
        ResetDownloadTarget();
        UpdateControls();
    }

    private void OnDownloadFirmwareChanged(object? sender, SelectionChangedEventArgs e)
    {
        if (_updatingDownload) return;
        ResetDownloadTarget();
        UpdateControls();
    }

    private void OnDownloadCurrentClick(object? sender, RoutedEventArgs e)
    {
        if (_view is null || string.IsNullOrEmpty(_view.Device.Product))
        {
            ShowNoticeKeys("download.current_button", "download.no_iphone");
            return;
        }
        var d = _view.Device;
        if (!_deviceModels.TryGetValue(d.Product, out var model) ||
            !string.Equals(model.Hardware, d.Hardware, StringComparison.OrdinalIgnoreCase))
        {
            ShowNoticeKeys("download.model", "download.model_mismatch");
            return;
        }
        string key = $"{d.Version} ({d.Build})";
        _firmwareMap = new Dictionary<string, FirmwareRecordDto>
        {
            [key] = new FirmwareRecordDto
            {
                Device = d.Product, Version = d.Version, Build = d.Build,
                Released = "", Channel = "stable"
            }
        };
        _updatingDownload = true;
        try
        {
            _downloadModel.SelectedItem = d.Product;
            _downloadBoard.Text = d.Hardware;
            _downloadFirmware.ItemsSource = new List<string> { key };
            _downloadFirmware.SelectedIndex = 0;
        }
        finally { _updatingDownload = false; }
        ResetDownloadTarget();
        UpdateControls();
    }

    private TargetDto? SelectedDownloadTarget()
    {
        string product = _downloadModel.SelectedItem as string ?? "";
        string board = _downloadBoard.Text?.Trim() ?? "";
        if (string.IsNullOrEmpty(product) || string.IsNullOrEmpty(board)) return null;
        if (!_modelHardware.TryGetValue(product, out var expected) ||
            !string.Equals(expected, board, StringComparison.OrdinalIgnoreCase)) return null;
        if (_downloadFirmware.SelectedItem is not string key || !_firmwareMap.TryGetValue(key, out var record))
            return null;
        if (string.IsNullOrEmpty(record.Version) || string.IsNullOrEmpty(record.Build)) return null;
        return new TargetDto
        {
            Product = product, Hardware = board, Version = record.Version, Build = record.Build
        };
    }

    private void UpdateDownloadCounts(CacheSummaryDto? summary)
    {
        _downloadCountTotal.Text = summary is null ? "—" : summary.Total.ToString(CultureInfo.InvariantCulture);
        _downloadCountCached.Text = summary is null ? "—" : summary.Cached.ToString(CultureInfo.InvariantCulture);
        _downloadCountMissing.Text = summary is null ? "—" : summary.Missing.ToString(CultureInfo.InvariantCulture);
        _downloadCountErrors.Text = summary is null ? "—" : summary.Errors.ToString(CultureInfo.InvariantCulture);
    }

    private static string TargetLabel(TargetDto target) =>
        $"{target.Product} · {target.Hardware} · iOS {target.Version} ({target.Build})";

    private async void OnDownloadListClick(object? sender, RoutedEventArgs e)
    {
        if (_busy || _pendingConfirm is not null || _adapter is null) return;
        string model = _downloadModel.SelectedItem as string ?? "";
        if (string.IsNullOrEmpty(model))
        {
            ShowNoticeKeys("download.list_button", "download.choose_model");
            return;
        }
        _operationLabel = "Получение списка iOS";
        SetBusy(true);
        SetOperationRunning();
        LogOperationStart();
        try
        {
            var data = await _adapter.CallAsync<FirmwareListDto>("firmware_list", new { model });
            if (!string.Equals(_downloadModel.SelectedItem as string, model, StringComparison.Ordinal))
                return;
            var map = new Dictionary<string, FirmwareRecordDto>();
            var keys = new List<string>();
            foreach (var row in data.Rows)
            {
                string key = $"{row.Version} ({row.Build})";
                string displayKey = row.Ota ? key + " · OTA" : key;
                if (map.ContainsKey(displayKey)) continue;
                map[displayKey] = row;
                keys.Add(displayKey);
            }
            _firmwareMap = map;
            _updatingDownload = true;
            try
            {
                _downloadFirmware.ItemsSource = keys;
                _downloadFirmware.SelectedIndex = keys.Count > 0 ? 0 : -1;
            }
            finally { _updatingDownload = false; }
            ResetDownloadTarget();
            if (keys.Count == 0)
            {
                SetStatusKey("download.no_firmware", "cancelled");
                string modelCopy = model;
                QueueLogLocalized(() => Localizer.F("download.list_empty_log", ("model", modelCopy)));
            }
            else
            {
                SetStatusKey("download.list_received", "success", ("count", keys.Count));
                string modelCopy = model;
                int countCopy = keys.Count;
                QueueLogLocalized(() => Localizer.F("download.list_received_log",
                    ("model", modelCopy), ("count", countCopy)));
            }
        }
        catch (AdapterException ex)
        {
            string message = LocalizeAdapterError(ex);
            SetStatus(message, "error");
            LogAdapterError(ex);
        }
        catch (Exception ex)
        {
            SetStatusKey("download.list_error", "error", ("message", ex.Message));
            LogLocalizedError("download.list_error", ex);
        }
        finally
        {
            _operationLabel = "";
            SetBusy(false);
        }
    }

    private async void OnDownloadCheckCacheClick(object? sender, RoutedEventArgs e)
    {
        if (_busy || _pendingConfirm is not null || _adapter is null) return;
        var target = SelectedDownloadTarget();
        if (target is null)
        {
            ShowNoticeKeys("download.check_cache_button", "download.choose_target");
            return;
        }
        _operationLabel = "Проверка кеша прошивки";
        SetBusy(true);
        SetOperationRunning();
        try
        {
            var data = await _adapter.CallAsync<TargetCacheDto>("target_cache", new { target });
            var current = SelectedDownloadTarget();
            if (current is null || current.Product != target.Product || current.Hardware != target.Hardware ||
                current.Version != target.Version || current.Build != target.Build) return;
            UpdateDownloadCounts(data.Summary);
            _downloadTargetText.Text = data.Summary is null
                ? Localizer.T("download.index_missing")
                : Localizer.F("download.cache_summary_target", ("target", TargetLabel(target)),
                    ("cached", data.Summary.Cached), ("total", data.Summary.Total));
            if (data.Summary is null)
            {
                SetStatusKey("download.cache_index_missing_status", "error");
                var targetCopy = target;
                QueueLogLocalized(() => Localizer.F("download.cache_index_missing_log",
                    ("target", TargetLabel(targetCopy))));
            }
            else
            {
                SetStatusKey("download.cache_checked_status", "success",
                    ("cached", data.Summary.Cached), ("total", data.Summary.Total));
                var targetCopy = target;
                var summaryCopy = data.Summary;
                QueueLogLocalized(() => Localizer.F("download.cache_checked_log",
                    ("target", TargetLabel(targetCopy)),
                    ("total", summaryCopy.Total), ("cached", summaryCopy.Cached),
                    ("missing", summaryCopy.Missing), ("errors", summaryCopy.Errors)));
            }
        }
        catch (AdapterException ex)
        {
            string message = LocalizeAdapterError(ex);
            SetStatus(message, "error");
            LogAdapterError(ex);
        }
        catch (Exception ex)
        {
            SetStatusKey("download.cache_error", "error", ("message", ex.Message));
            LogLocalizedError("download.cache_error", ex);
        }
        finally
        {
            _operationLabel = "";
            SetBusy(false);
        }
    }

    private async void OnDownloadClick(object? sender, RoutedEventArgs e)
    {
        if (_busy || _pendingConfirm is not null || _adapter is null) return;
        var target = SelectedDownloadTarget();
        if (target is null)
        {
            ShowNoticeKeys("download.title", "download.choose_target");
            return;
        }
        var info = new ConfirmInfo
        {
            Kind = "DOWNLOAD",
            Title = Localizer.T("download.confirm_title"),
            Instruction = Localizer.T("download.confirm_instruction"),
            Summary = Localizer.F("download.confirm_summary", ("target", TargetLabel(target)))
        };
        _operationLabel = "Загрузка пакетов";
        _lastOutcome = null;
        SetBusy(true);
        _downloadConfirmTarget = target;
        bool approved = await ShowLocalConfirmAsync(info, "download");
        _downloadConfirmTarget = null;
        if (!approved)
        {
            _operationLabel = "";
            SetBusy(false);
            return;
        }
        _downloadInProgress = true;
        _downloadCancelRequested = false;
        _downloadProgressLabel.Text = "0 / —";
        SetOperationRunning();
        LogOperationStart(TargetLabel(target));
        try
        {
            void OnProgress(ProgressInfo p)
            {
                // Coalesce bursts from large catalogs; input and scrolling keep priority.
                Volatile.Write(ref _latestDownloadProgress, p);
                if (Interlocked.Exchange(ref _downloadProgressScheduled, 1) != 0) return;
                Dispatcher.UIThread.Post(() =>
                {
                    Interlocked.Exchange(ref _downloadProgressScheduled, 0);
                    if (_disposed) return;
                    var latest = Volatile.Read(ref _latestDownloadProgress);
                    if (latest is null || !_downloadInProgress) return;
                    _downloadProgressLabel.Text = latest.Total > 0
                        ? Localizer.F("download.progress_processed", ("done", latest.Done), ("total", latest.Total),
                            ("ok", latest.Ok), ("failed", latest.Failed))
                        : Localizer.F("download.progress_checked", ("ok", latest.Ok), ("failed", latest.Failed));
                }, DispatcherPriority.Background);
            }
            var result = await _adapter.CallAsync<DownloadResultDto>("download", new { target },
                ShowConfirmAsync, CancellationToken.None, OnProgress);
            UpdateDownloadCounts(result.CacheSummary);
            if (_view is not null)
            {
                try
                {
                    await RefreshViewFromSnapshotAsync();
                }
                catch (Exception ex)
                {
                    LogLocalizedError("download.refresh_catalog_failed", ex);
                    if (_view.Device.Product == target.Product &&
                        _view.Device.Build == target.Build &&
                        result.CacheSummary is not null)
                    {
                        _view.CacheSummary = result.CacheSummary;
                        UpdateCacheSummary();
                    }
                }
            }
            if (result.Canceled)
            {
                _downloadProgressLabel.Text = Localizer.F("download.cancelled_progress",
                    ("done", result.Done), ("total", result.Total));
                _lastOutcome = new OperationOutcomeDto
                {
                    Status = "cancelled",
                    Message = Localizer.F("download.cancelled_message", ("ok", result.Ok),
                        ("failed", result.Failed), ("done", result.Done), ("total", result.Total)),
                    MessageKey = "download.cancelled_message",
                    MessageArgs = new Dictionary<string, string>
                    {
                        ["ok"] = result.Ok.ToString(), ["failed"] = result.Failed.ToString(),
                        ["done"] = result.Done.ToString(), ["total"] = result.Total.ToString()
                    }
                };
                SetStatusFromOutcome("● " + _lastOutcome.Message, "cancelled");
            }
            else if (result.Failed > 0)
            {
                _downloadProgressLabel.Text = Localizer.F("download.failed_progress",
                    ("ok", result.Ok), ("failed", result.Failed), ("done", result.Done), ("total", result.Total));
                _lastOutcome = new OperationOutcomeDto
                {
                    Status = "failed",
                    Message = Localizer.F("download.failed_message", ("ok", result.Ok),
                        ("failed", result.Failed), ("done", result.Done), ("total", result.Total)),
                    MessageKey = "download.failed_message",
                    MessageArgs = new Dictionary<string, string>
                    {
                        ["ok"] = result.Ok.ToString(), ["failed"] = result.Failed.ToString(),
                        ["done"] = result.Done.ToString(), ["total"] = result.Total.ToString()
                    }
                };
                SetStatusFromOutcome("● " + _lastOutcome.Message + " · " + Localizer.T("status.see_log"), "error");
            }
            else
            {
                _downloadProgressLabel.Text = Localizer.F("download.completed_progress",
                    ("ok", result.Ok), ("done", result.Done), ("total", result.Total));
                _lastOutcome = new OperationOutcomeDto
                {
                    Status = "verified",
                    Message = Localizer.F("download.completed_message", ("ok", result.Ok), ("total", result.Total)),
                    MessageKey = "download.completed_message",
                    MessageArgs = new Dictionary<string, string>
                    {
                        ["ok"] = result.Ok.ToString(), ["total"] = result.Total.ToString()
                    }
                };
                SetStatusFromOutcome("● " + _lastOutcome.Message, "success");
            }
            _downloadTargetText.Text = result.CacheSummary is null
                ? Localizer.T("download.index_missing")
                : Localizer.F("download.cache_summary_target", ("target", TargetLabel(target)),
                    ("cached", result.CacheSummary.Cached), ("total", result.CacheSummary.Total));
            if (_lastOutcome is not null)
            {
                QueueKeyedOutcomeLog(_lastOutcome);
            }
            else
            {
                QueueLogLocalized(() => Localizer.T("download.completed_default"));
            }
        }
        catch (AdapterException ex)
        {
            string message = LocalizeAdapterError(ex);
            _lastOutcome = new OperationOutcomeDto { Status = "error", Message = message };
            SetStatus(message, "error");
            LogAdapterError(ex);
        }
        catch (Exception ex)
        {
            SetStatusKey("download.error", "error", ("message", ex.Message));
            LogLocalizedError("download.error", ex);
        }
        finally
        {
            _downloadInProgress = false;
            _downloadCancelRequested = false;
            _operationLabel = "";
            SetBusy(false);
        }
    }

    private async void OnDownloadCancelClick(object? sender, RoutedEventArgs e)
    {
        if (!_downloadInProgress || _downloadCancelRequested || _adapter is null) return;
        _downloadCancelRequested = true;
        _downloadProgressLabel.Text = Localizer.T("download.cancel_requested_progress");
        QueueLogLocalized(() => Localizer.T("download.cancel_requested_log"));
        UpdateControls();
        try { await _adapter.SendStopAsync(); }
        catch (Exception) { }
    }

    // ---------- Cache page ----------
    private static string FormatCache(CacheSummaryDto? summary) =>
        summary is null
            ? Localizer.T("cache.index_missing")
            : Localizer.F("cache.summary_format", ("total", summary.Total), ("cached", summary.Cached),
                ("missing", summary.Missing), ("errors", summary.Errors));

    private void UpdateCacheSummary()
    {
        if (_view is null)
        {
            _cacheSummary.Text = Localizer.T("cache.summary_disconnected");
            return;
        }
        var d = _view.Device;
        _cacheSummary.Text = Localizer.F("cache.summary_connected", ("product", d.Product),
            ("build", d.Build), ("summary", FormatCache(_view.CacheSummary)));
    }

    private void OnCacheSelectionChanged(object? sender, SelectionChangedEventArgs e)
    {
        _selectedCacheRow = _cacheList.SelectedItem as CacheRowItem;
        UpdateCacheTip();
        UpdateControls();
    }

    private void UpdateCacheTip()
    {
        if (_selectedCacheRow is null)
            _cacheTip.Text = Localizer.T("cache.select_one");
        else
        {
            var row = _selectedCacheRow.Row;
            _cacheTip.Text = Localizer.F("cache.selected", ("product", row.Product),
                ("hardware", row.Hardware), ("build", row.Build));
        }
    }

    private async Task LoadCacheRowsAsync()
    {
        if (_adapter is null) return;
        var data = await _adapter.CallAsync<CacheInventoryDto>("cache_inventory", new { });
        _cacheRows.Clear();
        foreach (var row in data.Rows)
            _cacheRows.Add(new CacheRowItem { Row = row });
        _cacheList.SelectedItem = null;
        _selectedCacheRow = null;
        int records = data.Rows.Sum(r => r.Count);
        _cacheInventorySummary.Text = data.Rows.Count == 0
            ? Localizer.T("cache.empty_summary")
            : Localizer.F("cache.inventory_summary", ("sets", data.Rows.Count), ("records", records));
        _cacheTip.Text = Localizer.T("cache.select_one");
        UpdateControls();
    }

    private async Task RefreshCacheAsync(bool userInitiated)
    {
        if (_adapter is null) return;
        if (_busy || _pendingConfirm is not null) return;
        _operationLabel = "Чтение локального кеша";
        SetBusy(true);
        if (userInitiated) SetOperationRunning();
        try
        {
            await LoadCacheRowsAsync();
            if (userInitiated)
            {
                int count = _cacheRows.Count;
                if (count == 0) SetStatusKey("cache.local_read_empty", "success");
                else SetStatusKey("cache.local_read_sets", "success", ("count", count));
            }
        }
        catch (AdapterException ex)
        {
            if (userInitiated) SetStatus(ex.Message, "error");
            LogAdapterError(ex);
        }
        catch (Exception ex)
        {
            if (userInitiated) SetStatusKey("cache.read_error", "error", ("message", ex.Message));
            LogLocalizedError("cache.read_error", ex);
        }
        finally
        {
            _operationLabel = "";
            SetBusy(false);
        }
    }

    private async void OnCacheRefreshClick(object? sender, RoutedEventArgs e)
        => await RefreshCacheAsync(true);

    private async void OnCacheDeleteClick(object? sender, RoutedEventArgs e)
    {
        if (_busy || _pendingConfirm is not null || _adapter is null || _selectedCacheRow is null) return;
        var row = _selectedCacheRow.Row;
        var target = new Dictionary<string, string>
        {
            ["product"] = row.Product,
            ["hardware"] = row.Hardware,
            ["build"] = row.Build,
            ["version"] = row.Ios == "—" ? "" : row.Ios
        };
        await RunCacheMutationAsync("cache_delete", "Удаление комплекта кеша", new { target });
    }

    private async void OnCacheClearClick(object? sender, RoutedEventArgs e)
    {
        if (_busy || _pendingConfirm is not null || _adapter is null) return;
        await RunCacheMutationAsync("cache_clear", "Очистка кеша", new { });
    }

    private async Task RunCacheMutationAsync(string method, string label, object args)
    {
        if (_adapter is null) return;
        _operationLabel = label;
        _lastOutcome = null;
        SetBusy(true);
        SetOperationRunning();
        LogOperationStart();
        try
        {
            var result = await _adapter.CallAsync<OperationResultDto>(method, args, ShowConfirmAsync);
            if (result.Outcome.Status != "cancelled")
            {
                ResetDownloadTarget();
                if (_view is not null)
                    await RefreshInternalAsync(preserveStatus: true);
                await LoadCacheRowsAsync();
            }
            ApplyOutcome(result.Outcome);
            SetStatusFromOutcome("● " + result.Outcome.Message, OutcomeKind(result.Outcome.Status));
        }
        catch (AdapterException ex)
        {
            string message = LocalizeAdapterError(ex);
            _lastOutcome = new OperationOutcomeDto { Status = "error", Message = message };
            SetStatus(message, "error");
            LogAdapterError(ex);
        }
        catch (Exception ex)
        {
            SetStatusKey("cache.mutation_error", "error", ("message", ex.Message));
            LogLocalizedError("cache.mutation_error", ex);
        }
        finally
        {
            _operationLabel = "";
            SetBusy(false);
        }
    }

    private void OnCacheFolderClick(object? sender, RoutedEventArgs e)
    {
        string path = _hello?.CacheDir ?? "";
        if (string.IsNullOrEmpty(path)) path = Path.Combine(_dataDir, "cdn-cache");
        OpenFolder(path);
    }

    // ---------- APN page ----------
    private void InitApnPage()
    {
        if (_hello?.Apn is not null) _apnData = _hello.Apn;
        UpdateApnPage();
    }

    private void UpdateApnPage()
    {
        if (_apnOperatorsGrid is null || _apnTitle is null || _apnText is null) return;
        _apnOperatorsGrid.Children.Clear();
        _apnOperatorsGrid.RowDefinitions.Clear();
        _apnOperatorButtons.Clear();
        _apnCountryButtons.Clear();
        var data = _apnData;
        _apnCountryRussia.IsVisible = false;
        _apnCountryBelarus.IsVisible = false;
        if (data is null || !data.Available || data.Countries.Count == 0)
        {
            _apnTitle.Text = Localizer.T("apn.title_generic");
            _apnText.Text = !string.IsNullOrEmpty(data?.Message)
                ? data!.Message : Localizer.T("apn.neutral_message");
            _apnText.CaretIndex = 0;
            _apnCountry = "";
            _apnOperator = "";
            return;
        }
        _apnTitle.Text = Localizer.T("apn.title_region");
        var buttons = new[] { _apnCountryRussia, _apnCountryBelarus };
        var countries = data.Countries;
        if (!countries.Any(country => country.Id == _apnCountry))
        {
            _apnCountry = countries[0].Id;
            _apnOperator = "";
        }
        for (int i = 0; i < Math.Min(buttons.Length, countries.Count); i++)
        {
            var country = countries[i];
            var button = buttons[i];
            button.Content = country.Label;
            button.Tag = country.Id;
            button.IsVisible = true;
            _apnCountryButtons[country.Id] = button;
        }
        var current = countries.FirstOrDefault(country => country.Id == _apnCountry) ?? countries[0];
        SetPrimary(_apnCountryRussia, _apnCountryRussia.Tag as string == current.Id);
        SetPrimary(_apnCountryBelarus, _apnCountryBelarus.Tag as string == current.Id);
        var operators = current.Operators;
        if (!operators.Any(op => op.Id == _apnOperator))
            _apnOperator = operators.FirstOrDefault()?.Id ?? "";
        int rows = Math.Max(1, (operators.Count + 1) / 2);
        for (int i = 0; i < rows; i++)
            _apnOperatorsGrid.RowDefinitions.Add(new RowDefinition(GridLength.Auto));
        int index = 0;
        foreach (var op in operators)
        {
            var button = new Button
            {
                Content = op.Label,
                MinHeight = 31,
                HorizontalAlignment = HorizontalAlignment.Stretch,
                Margin = new Thickness(2),
                Tag = op.Id
            };
            button.Click += OnApnOperatorClick;
            Grid.SetRow(button, index / 2);
            Grid.SetColumn(button, index % 2);
            _apnOperatorsGrid.Children.Add(button);
            _apnOperatorButtons[op.Id] = button;
            index++;
        }
        UpdateApnOperatorStyles();
        UpdateApnText();
    }

    private void OnApnCountryClick(object? sender, RoutedEventArgs e)
    {
        if (sender is Button button && button.Tag is string country && _apnCountryButtons.ContainsKey(country))
        {
            _apnCountry = country;
            _apnOperator = "";
            UpdateApnPage();
        }
    }

    private void OnApnOperatorClick(object? sender, RoutedEventArgs e)
    {
        if (sender is Button button && button.Tag is string name)
        {
            _apnOperator = name;
            UpdateApnOperatorStyles();
            UpdateApnText();
        }
    }

    private void UpdateApnOperatorStyles()
    {
        foreach (var (name, button) in _apnOperatorButtons)
            SetPrimary(button, name == _apnOperator);
    }

    private string ApnDisplayText()
    {
        var data = _apnData;
        if (data is null || !data.Available)
            return !string.IsNullOrEmpty(data?.Message) ? data!.Message : Localizer.T("apn.neutral_message");
        var country = data.Countries.FirstOrDefault(item => item.Id == _apnCountry);
        var op = country?.Operators.FirstOrDefault(item => item.Id == _apnOperator);
        if (country is null || op is null)
            return string.IsNullOrEmpty(data.Message) ? data.Prefix : data.Message;
        var parts = new List<string>();
        if (!string.IsNullOrEmpty(data.Prefix)) parts.Add(data.Prefix);
        if (!string.IsNullOrEmpty(op.Text)) parts.Add(op.Text);
        if (!string.IsNullOrEmpty(data.Suffix)) parts.Add(data.Suffix);
        return string.Join("\n\n", parts);
    }

    private void UpdateApnText()
    {
        _apnText.Text = ApnDisplayText();
        _apnText.CaretIndex = 0;
    }

    private async void OnApnCopyClick(object? sender, RoutedEventArgs e)
    {
        string text = ApnDisplayText();
        try
        {
            var clipboard = TopLevel.GetTopLevel(this)?.Clipboard;
            if (clipboard is not null) await clipboard.SetTextAsync(text);
        }
        catch (Exception ex)
        {
            LogLocalizedError("status.copy_settings_failed", ex);
        }
    }

    // ---------- Journal page ----------
    private void AttachJournalPageScroller()
    {
        if (_journalPageScrollerAttached) return;
        var scroller = _journalPageText.GetVisualDescendants().OfType<ScrollViewer>().FirstOrDefault();
        if (scroller is null) return;
        _journalPageScroller = scroller;
        _journalPageScrollerAttached = true;
        scroller.ScrollChanged += OnJournalPageScrollChanged;
    }

    private void OnJournalPageScrollChanged(object? sender, ScrollChangedEventArgs e)
    {
        if (_journalPageScroller is null) return;
        var scroller = _journalPageScroller;
        bool extentChanged = Math.Abs(e.ExtentDelta.Y) > 0.5;
        bool viewportChanged = Math.Abs(e.ViewportDelta.Y) > 0.5;
        bool geometryChanged = extentChanged || viewportChanged;
        if (_journalPageAutoScrolling)
        {
            if (_journalPageFollow && JournalPageDetachedByUser(scroller))
            {
                _journalPageFollow = false;
                _journalPageOffsetY = scroller.Offset.Y;
                _journalPageScrollToken++;
                _journalPageAutoScrolling = false;
            }
            return;
        }
        if (geometryChanged)
        {
            // Text/layout or viewport changes must not disable page follow.
            if (_journalPageFollow) Dispatcher.UIThread.Post(ScrollJournalPageToEnd, DispatcherPriority.Background);
            return;
        }
        if (e.OffsetDelta.Y < -0.5)
        {
            _journalPageFollow = false;
            _journalPageOffsetY = scroller.Offset.Y;
            return;
        }
        if (Math.Abs(e.OffsetDelta.Y) <= 0.5) return;
        bool atBottom = JournalAtBottom(scroller);
        _journalPageFollow = atBottom;
        if (!atBottom) _journalPageOffsetY = scroller.Offset.Y;
    }

    private void ScrollJournalPageToEnd() => ScrollJournalPageToEnd(false);

    private void ScrollJournalPageToEnd(bool force)
    {
        if (!force && !_journalPageFollow)
        {
            _journalPageAutoScrolling = false;
            return;
        }
        AttachJournalPageScroller();
        var scroller = _journalPageScroller;
        if (scroller is null)
        {
            if (_currentPage == "Журнал операций" && (force || _journalPageFollow))
                Dispatcher.UIThread.Post(() => ScrollJournalPageToEnd(force), DispatcherPriority.Loaded);
            else
                _journalPageAutoScrolling = false;
            return;
        }
        if (_journalPageAutoScrolling && _journalPageFollow && JournalPageDetachedByUser(scroller))
        {
            _journalPageFollow = false;
            _journalPageOffsetY = scroller.Offset.Y;
            _journalPageScrollToken++;
            _journalPageAutoScrolling = false;
            return;
        }
        int token = ++_journalPageScrollToken;
        _journalPageAutoScrolling = true;
        scroller.ScrollToEnd();
        _journalPageAutoAnchorOffset = scroller.Offset.Y;
        Dispatcher.UIThread.Post(() =>
        {
            if (token != _journalPageScrollToken) return;
            if (_journalPageFollow && JournalPageDetachedByUser(scroller))
            {
                _journalPageFollow = false;
                _journalPageOffsetY = scroller.Offset.Y;
                _journalPageScrollToken++;
                _journalPageAutoScrolling = false;
                return;
            }
            _journalPageAutoScrolling = false;
            if (_journalPageFollow && !JournalAtBottom(scroller))
                Dispatcher.UIThread.Post(ScrollJournalPageToEnd, DispatcherPriority.Background);
        }, DispatcherPriority.Background);
    }

    private void UpdateJournalPageText(bool scrollToEnd = false, string? anchorKey = null)
    {
        if (_currentPage != "Журнал операций") return;
        AttachJournalPageScroller();
        var builder = new StringBuilder();
        var anchors = new List<(int Start, string Key)>();
        if (!string.IsNullOrEmpty(_savedLogText))
        {
            int savedBase = builder.Length;
            string saved = _savedLogText;
            var savedSeen = new Dictionary<string, int>();
            int pos = 0;
            int lineIndex = 0;
            while (true)
            {
                int newline = saved.IndexOf('\n', pos);
                string lineText = newline < 0 ? saved[pos..] : saved.Substring(pos, newline - pos);
                anchors.Add((savedBase + pos, SavedJournalLineKey(lineText, lineIndex, savedSeen)));
                lineIndex++;
                if (newline < 0) break;
                pos = newline + 1;
                if (pos > saved.Length) break;
                if (pos == saved.Length)
                {
                    anchors.Add((savedBase + pos, SavedJournalLineKey("", lineIndex, savedSeen)));
                    break;
                }
            }
            builder.Append(saved).Append("\n\n");
            anchors.Add((builder.Length, "session-header"));
            builder.Append(Localizer.T("journal.current_session_header")).Append('\n');
        }
        foreach (var entry in _journal)
        {
            anchors.Add((builder.Length, "entry:" + entry.Id));
            builder.Append(entry.Full).Append('\n');
        }
        string value = builder.ToString();
        _journalPageAnchors = anchors;
        if (!string.Equals(_journalPageText.Text, value, StringComparison.Ordinal))
        {
            _journalPageAutoScrolling = true;
            _journalPageText.Text = value;
            Dispatcher.UIThread.Post(() =>
            {
                AttachJournalPageScroller();
                if (scrollToEnd || _journalPageFollow)
                {
                    ScrollJournalPageToEnd(scrollToEnd);
                    return;
                }
                if (anchorKey is not null && _journalPageAnchors.Any(a => a.Key == anchorKey))
                {
                    RestoreJournalPageAnchor(anchorKey);
                }
                else
                {
                    var scroller = _journalPageScroller;
                    if (scroller is not null)
                    {
                        double max = Math.Max(0, scroller.Extent.Height - scroller.Viewport.Height);
                        scroller.Offset = new Vector(0, Math.Min(_journalPageOffsetY, max));
                    }
                }
                Dispatcher.UIThread.Post(() => _journalPageAutoScrolling = false, DispatcherPriority.Background);
            }, DispatcherPriority.Background);
        }
        else if (scrollToEnd || _journalPageFollow)
        {
            Dispatcher.UIThread.Post(() => ScrollJournalPageToEnd(scrollToEnd), DispatcherPriority.Background);
        }
    }

    private async void OnJournalSavedClick(object? sender, RoutedEventArgs e)
    {
        if (_busy || _pendingConfirm is not null || _adapter is null) return;
        _operationLabel = "Чтение сохранённого журнала";
        SetBusy(true);
        SetOperationRunning();
        int generation = _languageGeneration;
        try
        {
            var data = await _adapter.CallAsync<SavedLogDto>("saved_log", new { });
            if (generation != _languageGeneration)
            {
                generation = _languageGeneration;
                data = await _adapter.CallAsync<SavedLogDto>("saved_log", new { });
                if (generation != _languageGeneration) return;
            }
            _savedLogText = data.Text ?? "";
            _rawSavedLogText = _savedLogText;
            UpdateJournalPageText(scrollToEnd: true);
            SetStatusKey("journal.saved_loaded_status", "success");
        }
        catch (AdapterException ex)
        {
            if (generation != _languageGeneration) return;
            string message = LocalizeAdapterError(ex);
            SetStatus(message, "error");
            LogAdapterError(ex);
        }
        catch (Exception ex)
        {
            if (generation != _languageGeneration) return;
            SetStatusKey("journal.saved_error", "error", ("message", ex.Message));
            LogLocalizedError("journal.saved_error", ex);
        }
        finally
        {
            _operationLabel = "";
            SetBusy(false);
        }
    }

    private async void OnJournalCopyClick(object? sender, RoutedEventArgs e)
    {
        try
        {
            var clipboard = TopLevel.GetTopLevel(this)?.Clipboard;
            if (clipboard is not null) await clipboard.SetTextAsync(_journalPageText.Text ?? "");
        }
        catch (Exception ex)
        {
            LogLocalizedError("status.copy_journal_failed", ex);
        }
    }

    private void OnJournalFolderClick(object? sender, RoutedEventArgs e)
    {
        string path = _hello?.LogsDir ?? "";
        if (string.IsNullOrEmpty(path)) path = Path.Combine(_dataDir, "logs");
        OpenFolder(path);
    }

    // ---------- Settings page ----------
    private void SelectThemeChoice(string mode)
    {
        if (mode is not ("system" or "light" or "dark")) mode = "system";
        _pendingThemeMode = mode;
        UpdateThemeButtons();
    }

    private void UpdateThemeButtons()
    {
        SetPrimary(_themeSystem, _pendingThemeMode == "system");
        SetPrimary(_themeLight, _pendingThemeMode == "light");
        SetPrimary(_themeDark, _pendingThemeMode == "dark");
    }

    private void OnThemeClick(object? sender, RoutedEventArgs e)
    {
        if (sender == _themeSystem) SelectThemeChoice("system");
        else if (sender == _themeLight) SelectThemeChoice("light");
        else if (sender == _themeDark) SelectThemeChoice("dark");
    }

    private void OnSettingsApplyClick(object? sender, RoutedEventArgs e)
    {
        ApplyThemeMode(_pendingThemeMode, persist: true);
    }

    private void ApplyThemeMode(string mode, bool persist)
    {
        if (mode is not ("system" or "light" or "dark")) mode = "system";
        _themeMode = mode;
        _pendingThemeMode = mode;
        if (persist) _settings.SaveTheme(mode);
        if (Application.Current is not null)
        {
            Application.Current.RequestedThemeVariant = mode switch
            {
                "light" => ThemeVariant.Light,
                "dark" => ThemeVariant.Dark,
                _ => ThemeVariant.Default
            };
        }
        UpdateThemeButtons();
    }

    private async Task<bool> SyncExpertModeAsync(bool enabled)
    {
        if (_adapter is null) return false;
        var result = await _adapter.CallAsync<ExpertModeDto>("expert_mode", new { enabled });
        return result is not null && result.Enabled == enabled;
    }

    private void UpdateExpertButtons()
    {
        if (_expertOff is null || _expertOn is null || _expertStatus is null) return;
        SetPrimary(_expertOff, !_expertMode);
        SetPrimary(_expertOn, _expertMode);
        _expertStatus.Text = Localizer.T(_expertMode ? "expert.status_on" : "expert.status_off");
    }

    private async void OnExpertChoiceClick(object? sender, RoutedEventArgs e)
    {
        if (_busy || _pendingConfirm is not null || _adapter is null) return;
        bool enable = ReferenceEquals(sender, _expertOn);
        await SetExpertModeAsync(enable, persist: true);
    }

    private async Task SetExpertModeAsync(bool enabled, bool persist)
    {
        if (_adapter is null || _busy) return;
        SetBusy(true);
        try
        {
            if (!await EnsureHelloAsync()) return;
            if (!await SyncExpertModeAsync(enabled))
                throw new InvalidOperationException(Localizer.T("expert.confirm_error"));
            _expertMode = enabled;
            if (persist) _settings.SaveExpertMode(_expertMode);
            _filterMode = enabled || _language != "ru" ? "Все пакеты" : "Рекомендации";
            UpdateChoiceButtons();
            UpdateExpertButtons();
            string expertLogKey = enabled ? "expert.log_on" : "expert.log_off";
            QueueLogLocalized(() => Localizer.T(expertLogKey));
            if (_view is not null) await RefreshInternalAsync(preserveStatus: true);
        }
        catch (AdapterException ex)
        {
            string message = LocalizeAdapterError(ex);
            SetStatus(message, "error");
            LogAdapterError(ex);
        }
        catch (Exception ex)
        {
            SetStatusKey("status.core_switch_error", "error", ("message", ex.Message));
            LogLocalizedError("status.core_switch_error", ex);
        }
        finally
        {
            SetBusy(false);
        }
    }

    // ---------- AMDS helper (Windows) ----------
    private async Task ProbeAmdsAsync(int usbDeviceCount = 0)
    {
        if (_amdsEnv is null) return;
        try
        {
            _amdsProbe = await _amdsEnv.ProbeAsync(usbDeviceCount);
        }
        catch (Exception ex)
        {
            _amdsProbe = new AmdsProbeResult { Status = AmdsCodes.UnsupportedPlatform, Detail = ex.Message };
        }
        ApplyAmdsUi();
    }

    private static string AmdsStatusKey(string? status) => status switch
    {
        AmdsCodes.Ready => "amds.status.ready",
        AmdsCodes.ServiceStopped => "amds.status.service_stopped",
        AmdsCodes.Missing => "amds.status.missing",
        AmdsCodes.ReadyNoDevice => "amds.status.ready_no_device",
        _ => "amds.status.unsupported_platform"
    };

    private string LocalizeAdapterError(AdapterException ex)
    {
        if (!string.IsNullOrEmpty(ex.ErrorCode))
        {
            string key = "adapter.error." + ex.ErrorCode;
            if (Localizer.HasKey(key)) return Localizer.T(key);
        }
        return ex.Message;
    }

    private static void SetAmdsButtonLabel(Button button, string text)
    {
        button.Content = new TextBlock
        {
            Text = text, TextWrapping = TextWrapping.Wrap,
            TextAlignment = TextAlignment.Center, HorizontalAlignment = HorizontalAlignment.Stretch
        };
    }

    internal static string AmdsButtonLabel(Button button) =>
        button.Content is TextBlock block ? block.Text ?? "" : button.Content as string ?? "";

    private void ApplyAmdsUi()
    {
        if (_amdsTitle is null) return;
        string status = _amdsProbe?.Status ?? "";
        bool showHelp = status is AmdsCodes.Missing or AmdsCodes.ServiceStopped or AmdsCodes.ReadyNoDevice;
        _amdsHelpButton.IsVisible = showHelp;
        _amdsHelpButton.Content = Localizer.T("amds.help_button");
        _amdsTitle.Text = Localizer.T("amds.title");
        _amdsSourceLabel.Text = Localizer.T("amds.source_label");
        _amdsSourceUrl.Text = _amdsEnv?.SourceUrl ?? AmdsConstants.SourceUrl;
        _amdsSourceNote.Text = Localizer.T("amds.source_note");
        if (_amdsBusy)
        {
            string phaseKey = string.IsNullOrEmpty(_amdsPhaseKey) ? "verifying" : _amdsPhaseKey;
            _amdsStatusText.Text = Localizer.T("amds.phase." + phaseKey);
            _amdsResultText.Text = "";
        }
        else
        {
            _amdsStatusText.Text = Localizer.T(AmdsStatusKey(status));
            if (_amdsLastSuccess && _amdsRebootRequired)
                _amdsResultText.Text = Localizer.T("amds.error.amds_install_reboot_required");
            else if (_amdsLastSuccess)
                _amdsResultText.Text = Localizer.T("amds.result.ok");
            else if (!string.IsNullOrEmpty(_amdsResultCode) && _amdsResultCode is AmdsCodes.DownloadCancelled)
                _amdsResultText.Text = Localizer.T("amds.result.cancelled");
            else if (!string.IsNullOrEmpty(_amdsResultCode))
            {
                string key = "amds.error." + _amdsResultCode;
                _amdsResultText.Text = Localizer.HasKey(key)
                    ? Localizer.T(key) : Localizer.T("amds.error.amds_install_failed");
            }
            else _amdsResultText.Text = "";
        }
        SetAmdsButtonLabel(_amdsAutoButton, Localizer.T("amds.option.auto"));
        SetAmdsButtonLabel(_amdsPickButton, Localizer.T("amds.option.pick"));
        SetAmdsButtonLabel(_amdsCancelButton, Localizer.T("amds.cancel"));
        SetAmdsButtonLabel(_amdsCloseButton, Localizer.T("amds.close"));
        _amdsHintText.Text = status switch
        {
            AmdsCodes.ReadyNoDevice => Localizer.T("amds.hint.ready_no_device"),
            AmdsCodes.Ready => Localizer.T("amds.hint.ready"),
            _ => ""
        };
        _amdsProgressPanel.IsVisible = _amdsBusy;
        if (_amdsBusy)
        {
            string phaseKey = string.IsNullOrEmpty(_amdsPhaseKey) ? "verifying" : _amdsPhaseKey;
            _amdsPhaseText.Text = Localizer.T("amds.phase." + phaseKey);
            if (_amdsTotal > 0)
            {
                _amdsProgressBar.IsIndeterminate = false;
                _amdsProgressBar.Value = Math.Clamp(_amdsDone * 100.0 / _amdsTotal, 0, 100);
                _amdsProgressText.Text = Localizer.F("amds.progress.bytes",
                    ("phase", Localizer.T("amds.phase." + phaseKey)),
                    ("done", _amdsDone), ("total", _amdsTotal));
            }
            else
            {
                _amdsProgressBar.IsIndeterminate = true;
                _amdsProgressText.Text = "";
            }
        }
        else
        {
            _amdsProgressBar.IsIndeterminate = false;
        }
        _amdsAutoButton.IsEnabled = !_amdsBusy;
        _amdsPickButton.IsEnabled = !_amdsBusy;
        _amdsCancelButton.IsVisible = _amdsBusy;
        _amdsCancelButton.IsEnabled = _amdsBusy;
        _amdsCloseButton.IsEnabled = !_amdsBusy;
    }

    private void OnAmdsHelpClick(object? sender, RoutedEventArgs e)
    {
        _amdsOverlay.IsVisible = true;
        if (_amdsProbe is null || _amdsProbe.Status == AmdsCodes.UnsupportedPlatform)
            _ = ProbeAmdsAsync();
        else ApplyAmdsUi();
    }

    private void OnAmdsCloseClick(object? sender, RoutedEventArgs e)
    {
        if (_amdsBusy) return;
        _amdsOverlay.IsVisible = false;
        ApplyAmdsUi();
    }

    private void OnAmdsCancelClick(object? sender, RoutedEventArgs e)
    {
        try { _amdsCts?.Cancel(); } catch (Exception) { }
    }

    private async void OnAmdsAutoClick(object? sender, RoutedEventArgs e)
    {
        await RunAmdsOperationAsync(download: true, path: null);
    }

    private async void OnAmdsPickClick(object? sender, RoutedEventArgs e)
    {
        if (_amdsBusy || _amdsEnv is null) return;
        string? path = null;
        try { path = await _amdsEnv.PickInstallerAsync(this); }
        catch (Exception ex)
        {
            string error = ex.Message;
            QueueLogLocalized(() => Localizer.F("amds.log.prefix", ("message",
                Localizer.F("amds.log.picker_failed", ("message", error)))));
            return;
        }
        if (string.IsNullOrWhiteSpace(path)) return;
        await RunAmdsOperationAsync(download: false, path: path);
    }

    private async Task RunAmdsOperationAsync(bool download, string? path)
    {
        if (_amdsBusy || _amdsWorkflow is null) return;
        _amdsBusy = true;
        _amdsLastSuccess = false;
        _amdsRebootRequired = false;
        _amdsResultCode = "";
        _amdsResultDetail = "";
        _amdsDone = 0;
        _amdsTotal = 0;
        _amdsPhaseKey = download ? "downloading" : "verifying";
        _amdsCts = new CancellationTokenSource();
        ApplyAmdsUi();
        var progress = new Progress<AmdsProgress>(item =>
        {
            if (_disposed) return;
            _amdsPhaseKey = item.Phase;
            _amdsDone = item.Done;
            _amdsTotal = item.Total;
            ApplyAmdsUi();
        });
        void Log(AmdsLogEntry entry)
        {
            if (entry is null) return;
            Dispatcher.UIThread.Post(() =>
                QueueLogLocalized(() => Localizer.F("amds.log.prefix", ("message", entry.Format()))));
        }
        try
        {
            var result = download
                ? await _amdsWorkflow.InstallFromDownloadAsync(progress, Log, _amdsCts.Token)
                : await _amdsWorkflow.InstallLocalFileAsync(path!, progress, Log, _amdsCts.Token);
            _amdsLastSuccess = result.Success;
            _amdsRebootRequired = result.RebootRequired;
            _amdsResultCode = result.ErrorCode;
            _amdsResultDetail = result.Detail;
            if (!string.IsNullOrEmpty(result.ErrorCode) || !string.IsNullOrEmpty(result.Detail))
                Log(new AmdsLogEntry("amds.log.result",
                    ("code", result.ErrorCode), ("exit", result.ExitCode), ("detail", result.Detail)));
            if (result.Success) await ProbeAmdsAsync(0);
        }
        catch (OperationCanceledException)
        {
            _amdsResultCode = _amdsPhaseKey == "downloading" ? AmdsCodes.DownloadCancelled : AmdsCodes.OperationCancelled;
            Log(new AmdsLogEntry("amds.log.operation_cancelled"));
        }
        catch (Exception ex)
        {
            _amdsResultCode = AmdsCodes.InstallFailed;
            _amdsResultDetail = ex.Message;
            Log(new AmdsLogEntry("amds.log.unexpected_error", ("message", ex.Message)));
        }
        finally
        {
            _amdsBusy = false;
            try { _amdsCts?.Dispose(); } catch (Exception) { }
            _amdsCts = null;
            ApplyAmdsUi();
        }
    }

    // ---------- Adaptive layouts ----------
    private void UpdateAdaptiveLayouts()
    {
        UpdateFiltersLayout();
        UpdatePackageActionsLayout();
        UpdateDownloadFooterLayout();
        UpdateCacheFooterLayout();
        UpdateCacheTableLayout();
        UpdatePackagesContentHeight();
    }

    private void UpdateCacheTableLayout()
    {
        double width = CacheHeader.Bounds.Width;
        if (width <= 0) return;
        bool compact = width < 470;
        foreach (var control in new Control[] { CacheHeader, CacheList })
        {
            bool has = control.Classes.Contains("compact");
            if (compact && !has) control.Classes.Add("compact");
            else if (!compact && has) control.Classes.Remove("compact");
        }
    }

    private bool _packagesHeightDirty = true;

    private void UpdatePackagesContentHeight()
    {
        double viewport = _packagesScroll.Bounds.Height;
        if (viewport <= 0) return;
        double titleHeight = _packagesTitle.Bounds.Height;
        double titleExtra = titleHeight > 0 ? Math.Max(0, titleHeight - 29) : 0;
        double minHeight = 428 + (_filtersRow.RowDefinitions.Count > 1 ? 35 : 0) + titleExtra;
        bool scrolls = minHeight > viewport + 0.5;
        var padding = new Thickness(13, 13, scrolls ? 13 : 25, 25);
        if (_catalogPanel.Padding != padding) _catalogPanel.Padding = padding;
        double target = Math.Max(viewport, minHeight);
        if (!double.IsNaN(_packagesContent.Height) && Math.Abs(_packagesContent.Height - target) < 0.5) return;
        _packagesContent.Height = target;
    }

    private void UpdateFiltersLayout()
    {
        double width = _filtersRow.Bounds.Width;
        if (width <= 0) return;
        bool narrow = width < 553;
        bool showRecommended = _modeRecommended.IsVisible;
        if (narrow)
        {
            if (!showRecommended)
            {
                if (_filtersRow.ColumnDefinitions.Count != 3)
                    _filtersRow.ColumnDefinitions = new ColumnDefinitions("*,4,*");
                if (_filtersRow.RowDefinitions.Count != 3)
                    _filtersRow.RowDefinitions = new RowDefinitions("Auto,4,Auto");
                Grid.SetRow(_modeAll, 0); Grid.SetColumn(_modeAll, 0); Grid.SetColumnSpan(_modeAll, 3);
                Grid.SetRow(_slotSim1, 2); Grid.SetColumn(_slotSim1, 0); Grid.SetColumnSpan(_slotSim1, 1);
                Grid.SetRow(_slotSim2, 2); Grid.SetColumn(_slotSim2, 2); Grid.SetColumnSpan(_slotSim2, 1);
            }
            else
            {
                if (_filtersRow.ColumnDefinitions.Count != 3)
                    _filtersRow.ColumnDefinitions = new ColumnDefinitions("*,4,*");
                if (_filtersRow.RowDefinitions.Count != 3)
                    _filtersRow.RowDefinitions = new RowDefinitions("Auto,4,Auto");
                Grid.SetRow(_modeRecommended, 0); Grid.SetColumn(_modeRecommended, 0);
                Grid.SetColumnSpan(_modeRecommended, 1);
                Grid.SetRow(_modeAll, 0); Grid.SetColumn(_modeAll, 2); Grid.SetColumnSpan(_modeAll, 1);
                Grid.SetRow(_slotSim1, 2); Grid.SetColumn(_slotSim1, 0); Grid.SetColumnSpan(_slotSim1, 1);
                Grid.SetRow(_slotSim2, 2); Grid.SetColumn(_slotSim2, 2); Grid.SetColumnSpan(_slotSim2, 1);
            }
        }
        else
        {
            int targetColumns = showRecommended ? 7 : 5;
            if (_filtersRow.ColumnDefinitions.Count != targetColumns)
                _filtersRow.ColumnDefinitions = new ColumnDefinitions(showRecommended ? "*,4,*,12,*,4,*" : "*,4,*,4,*");
            if (_filtersRow.RowDefinitions.Count != 1)
                _filtersRow.RowDefinitions = new RowDefinitions("Auto");
            if (showRecommended)
            {
                Grid.SetRow(_modeRecommended, 0); Grid.SetColumn(_modeRecommended, 0);
                Grid.SetColumnSpan(_modeRecommended, 1);
                Grid.SetRow(_modeAll, 0); Grid.SetColumn(_modeAll, 2);
                Grid.SetRow(_slotSim1, 0); Grid.SetColumn(_slotSim1, 4);
                Grid.SetRow(_slotSim2, 0); Grid.SetColumn(_slotSim2, 6);
            }
            else
            {
                Grid.SetRow(_modeAll, 0); Grid.SetColumn(_modeAll, 0); Grid.SetColumnSpan(_modeAll, 1);
                Grid.SetRow(_slotSim1, 0); Grid.SetColumn(_slotSim1, 2); Grid.SetColumnSpan(_slotSim1, 1);
                Grid.SetRow(_slotSim2, 0); Grid.SetColumn(_slotSim2, 4); Grid.SetColumnSpan(_slotSim2, 1);
            }
        }
        UpdatePackagesContentHeight();
    }

    private void UpdatePackageActionsLayout()
    {
        double width = _packageActionsGrid.Bounds.Width;
        if (width <= 0) return;
        bool narrow = width < 590;
        if (narrow)
        {
            if (_packageActionsGrid.ColumnDefinitions.Count != 3)
                _packageActionsGrid.ColumnDefinitions = new ColumnDefinitions("*,8,*");
            Grid.SetRow(_rollbackBindingsButton, 1);
            Grid.SetColumn(_rollbackBindingsButton, 0);
            Grid.SetColumnSpan(_rollbackBindingsButton, 3);
            _rollbackBindingsButton.Margin = new Thickness(0, 5, 0, 0);
        }
        else
        {
            if (_packageActionsGrid.ColumnDefinitions.Count != 5)
                _packageActionsGrid.ColumnDefinitions = new ColumnDefinitions("*,8,*,8,*");
            Grid.SetRow(_rollbackBindingsButton, 0);
            Grid.SetColumn(_rollbackBindingsButton, 4);
            Grid.SetColumnSpan(_rollbackBindingsButton, 1);
            _rollbackBindingsButton.Margin = new Thickness(0);
        }
    }

    private void UpdateDownloadFooterLayout()
    {
        double width = _downloadFooterGrid.Bounds.Width;
        if (width <= 0) return;
        bool narrow = width < 650;
        if (narrow)
        {
            Grid.SetRow(_downloadCancelButton, 1);
            Grid.SetColumn(_downloadCancelButton, 3);
            _downloadCancelButton.Margin = new Thickness(0, 2, 0, 0);
        }
        else
        {
            Grid.SetRow(_downloadCancelButton, 0);
            Grid.SetColumn(_downloadCancelButton, 2);
            _downloadCancelButton.Margin = new Thickness(6, 0, 0, 0);
        }
    }

    private void UpdateCacheFooterLayout()
    {
        double width = _cacheFooterGrid.Bounds.Width;
        if (width <= 0) return;
        bool narrow = width < 650;
        if (narrow)
        {
            Grid.SetRow(_cacheTip, 1);
            Grid.SetColumn(_cacheTip, 0);
            Grid.SetColumnSpan(_cacheTip, 3);
            _cacheTip.Margin = new Thickness(0, 6, 0, 0);
        }
        else
        {
            Grid.SetRow(_cacheTip, 0);
            Grid.SetColumn(_cacheTip, 1);
            Grid.SetColumnSpan(_cacheTip, 1);
            _cacheTip.Margin = new Thickness(10, 0, 10, 0);
        }
    }

    private void OnClosing(object? sender, WindowClosingEventArgs e)
    {
        if (_pendingConfirm is not null) CompleteConfirm(false);
        if (_amdsBusy)
        {
            try { _amdsCts?.Cancel(); } catch (Exception) { }
            e.Cancel = true;
            SetStatusKey("status.wait_finish", "waiting");
            return;
        }
        if (_busy)
        {
            e.Cancel = true;
            if (_downloadInProgress && !_downloadCancelRequested)
            {
                _downloadCancelRequested = true;
                _downloadProgressLabel.Text = Localizer.T("download.cancel_requested_progress");
                _ = _adapter?.SendStopAsync();
            }
            SetStatusKey("status.wait_finish", "waiting");
            return;
        }
        _disposed = true;
        _logTimer.Stop();
        _usbTimer.Stop();
    }

    protected override void OnClosed(EventArgs e)
    {
        try { _adapter?.DisposeAsync().AsTask().GetAwaiter().GetResult(); } catch (Exception) { }
        if (_benchTempDir && !string.IsNullOrEmpty(_dataDir))
        {
            try { Directory.Delete(_dataDir, true); } catch (Exception) { }
        }
        base.OnClosed(e);
    }
}
