using System.Diagnostics;
using System.Globalization;
using System.Runtime.InteropServices;
using System.Text.Json;
using Avalonia;
using Avalonia.Controls;
using Avalonia.Controls.ApplicationLifetimes;
using Avalonia.Input;
using Avalonia.Media;
using Avalonia.Media.Imaging;
using Avalonia.Platform;
using Avalonia.Threading;
using Avalonia.VisualTree;
using SkiaSharp;

namespace CarrierSelector.Avalonia;

public partial class MainWindow
{
    private void ShutdownWith(int code)
    {
        if (Application.Current?.ApplicationLifetime is IClassicDesktopStyleApplicationLifetime desktop)
            desktop.Shutdown(code);
        else Close();
    }

    private async Task RunSelfTestAsync()
    {
        bool ok = true;
        if (_adapter is not null)
        {
            bool helloOk = _hello is not null && _hello.AppVersion == "7.1.1" &&
                           !string.IsNullOrEmpty(_hello.WindowTitle) && !string.IsNullOrEmpty(_hello.DataDir) &&
                           _hello.WritesEnabled && _hello.Mode == "virtual-bench" &&
                           !string.IsNullOrEmpty(_hello.CacheDir) && !string.IsNullOrEmpty(_hello.LogsDir);
            Console.WriteLine($"SELFTEST hello version={_hello?.AppVersion} writes={_hello?.WritesEnabled} mode={_hello?.Mode} data={(string.IsNullOrEmpty(_hello?.DataDir) ? "EMPTY" : "ok")} ok={helloOk}");
            ok &= helloOk;
            string dataRoot = AppPaths.DataRoot;
            bool rootOk = Path.IsPathRooted(dataRoot) &&
                          Path.GetFileName(dataRoot) == "CarrierSelector";
            bool pythonOk = File.Exists(AppPaths.PythonExecutable(_engineRoot));
            Console.WriteLine($"SELFTEST platform os={RuntimeInformation.OSDescription} root={rootOk} python={pythonOk}");
            ok &= rootOk && pythonOk;
            bool defaultsOk = RunReleaseDefaultsSelfTest();
            Console.WriteLine("SELFTEST release=" + (defaultsOk ? "ok" : "FAIL"));
            ok &= defaultsOk;
            if (_args.TestScenario == "update")
            {
                var update = await RunUpdateFeatureTestAsync();
                Console.WriteLine("SELFTEST update=" + (update ? "ok" : "FAIL"));
                ok &= update;
                ShutdownWith(ok ? 0 : 1);
                return;
            }
            if (_args.TestScenario == "ota22h352")
            {
                var expert = await RunExpertModeSelfTestAsync();
                Console.WriteLine("SELFTEST expert=" + (expert ? "ok" : "FAIL"));
                ok &= expert;
                ShutdownWith(ok ? 0 : 1);
                return;
            }
            var view = await _adapter.CallAsync<ViewData>("refresh", new { });
            Console.WriteLine($"SELFTEST refresh lines={view.Lines.Count} rows={view.Rows.Count} device={view.Device.Product}");
            ok &= view.Lines.Count == 2 && view.Rows.Count > 0;
            var flow = await RunUiFlowTestAsync();
            Console.WriteLine("SELFTEST flow=" + (flow ? "ok" : "FAIL"));
            ok &= flow;
            var features = await RunFeatureTestAsync();
            Console.WriteLine("SELFTEST features=" + (features ? "ok" : "FAIL"));
            ok &= features;
            var clientResilience = await RunClientResilienceTestAsync();
            Console.WriteLine("SELFTEST client=" + (clientResilience ? "ok" : "FAIL"));
            ok &= clientResilience;
            var tabs = await RunUiTabsSmokeAsync();
            Console.WriteLine("SELFTEST tabs=" + (tabs ? "ok" : "FAIL"));
            ok &= tabs;
            var layout = await RunFilterLayoutSelfTestAsync();
            Console.WriteLine("SELFTEST layout=" + (layout ? "ok" : "FAIL"));
            ok &= layout;
            var sourceMeta = await RunSourceMetadataSelfTestAsync();
            Console.WriteLine("SELFTEST source=" + (sourceMeta ? "ok" : "FAIL"));
            ok &= sourceMeta;
            var journalFollow = await RunJournalFollowSelfTestAsync();
            Console.WriteLine("SELFTEST journal follow=" + (journalFollow ? "ok" : "FAIL"));
            ok &= journalFollow;
            var i18n = await RunI18nSelfTestAsync();
            Console.WriteLine("SELFTEST i18n=" + (i18n ? "ok" : "FAIL"));
            ok &= i18n;
            var amds = await RunAmdsSelfTestAsync();
            Console.WriteLine("SELFTEST amds=" + (amds ? "ok" : "FAIL"));
            ok &= amds;
        }
        ShutdownWith(ok ? 0 : 1);
    }

    private bool RunReleaseDefaultsSelfTest()
    {
        bool ok = true;
        string dataRoot = AppPaths.DataRoot;
        ok &= Path.IsPathRooted(dataRoot) && Path.GetFileName(dataRoot) == "CarrierSelector";
        ok &= _hello is not null && _hello.AppVersion == "7.1.1" &&
              _hello.WindowTitle == "CarrierSelector 7.1.1" &&
              _hello.Engine == "CarrierSelector 7.1.1" && !_hello.ExpertMode;
        ok &= (Title ?? "").StartsWith("CarrierSelector 7.1.1", StringComparison.Ordinal);
        ok &= _aboutTitle.Text == "CarrierSelector 7.1.1";
        ok &= !_expertMode && !_settings.ExpertMode;
        ok &= _language == "ru"
            ? _filterMode == "Рекомендации" && _modeRecommended.Classes.Contains("primary")
            : _filterMode == "Все пакеты" && !_modeRecommended.IsVisible &&
              _modeAll.Classes.Contains("primary");
        ok &= _expertOff.Classes.Contains("primary");
        string temp = Path.Combine(Path.GetTempPath(),
            $"cs-release-settings-{Environment.ProcessId}-{DateTime.UtcNow.Ticks}");
        try
        {
            string newDir = Path.Combine(temp, "CarrierSelector");
            string oldDir = Path.Combine(temp, "CarrierSelector Avalonia Prototype");
            Directory.CreateDirectory(newDir);
            Directory.CreateDirectory(oldDir);
            File.WriteAllText(Path.Combine(oldDir, "gui-settings.json"),
                "{\"settings_schema\":2,\"theme\":\"dark\",\"expert_mode\":true}");
            bool oldNotUsed = !string.Equals(Path.GetFileName(dataRoot),
                "CarrierSelector Avalonia Prototype", StringComparison.Ordinal) &&
                !AppSettings.Load(newDir).ExpertMode && AppSettings.Load(newDir).Theme == "system";
            string newSettings = Path.Combine(newDir, "gui-settings.json");
            File.WriteAllText(newSettings, "{\"settings_schema\":2,\"theme\":\"dark\",\"expert_mode\":false}");
            oldNotUsed &= !AppSettings.Load(newDir).ExpertMode && AppSettings.Load(newDir).Theme == "dark";
            File.WriteAllText(newSettings, "{\"settings_schema\":2,\"expert_mode\":false}");
            oldNotUsed &= !AppSettings.Load(newDir).ExpertMode && AppSettings.Load(newDir).Theme == "system";
            File.WriteAllText(newSettings, "{\"settings_schema\":2,\"theme\":\"dark\"}");
            oldNotUsed &= !AppSettings.Load(newDir).ExpertMode && AppSettings.Load(newDir).Theme == "system";
            File.WriteAllText(newSettings, "{broken");
            oldNotUsed &= !AppSettings.Load(newDir).ExpertMode;
            File.WriteAllText(newSettings, "{\"expert_mode\":true}");
            oldNotUsed &= !AppSettings.Load(newDir).ExpertMode && AppSettings.Load(newDir).Theme == "system";
            File.WriteAllText(newSettings, "{\"settings_schema\":1,\"theme\":\"dark\",\"expert_mode\":true}");
            oldNotUsed &= !AppSettings.Load(newDir).ExpertMode;
            File.WriteAllText(newSettings, "{\"settings_schema\":2,\"theme\":5,\"expert_mode\":true}");
            oldNotUsed &= !AppSettings.Load(newDir).ExpertMode;
            File.WriteAllText(newSettings, "{\"settings_schema\":2,\"theme\":\"neon\",\"expert_mode\":true}");
            oldNotUsed &= !AppSettings.Load(newDir).ExpertMode;
            File.WriteAllText(newSettings, "{\"settings_schema\":2,\"theme\":\"dark\",\"expert_mode\":true}");
            bool savedHonoured = AppSettings.Load(newDir).ExpertMode && AppSettings.Load(newDir).Theme == "dark";
            File.WriteAllText(newSettings, "{\"settings_schema\":3,\"theme\":\"light\",\"expert_mode\":true,\"language\":\"ru-RU\"}");
            var v3 = AppSettings.Load(newDir);
            bool schema3Ok = v3.Theme == "light" && v3.ExpertMode && v3.Language == "ru";
            File.WriteAllText(newSettings, "{\"settings_schema\":3,\"theme\":\"dark\",\"expert_mode\":true,\"language\":\"de-DE\"}");
            var mappedLang = AppSettings.Load(newDir);
            bool invalidLangOk = mappedLang.Theme == "dark" && mappedLang.ExpertMode && mappedLang.Language == "en";
            File.WriteAllText(newSettings, "{\"settings_schema\":3,\"theme\":\"dark\",\"expert_mode\":true,\"language\":null,\"preset_mode\":\"mars\"}");
            var legacyPreset = AppSettings.Load(newDir);
            bool legacyPresetIgnoredOk = legacyPreset.Theme == "dark" && legacyPreset.ExpertMode && legacyPreset.Language is null;
            File.WriteAllText(newSettings, "{\"settings_schema\":3,\"theme\":\"dark\",\"expert_mode\":false,\"language\":\"ru\"}");
            var v3Defaults = AppSettings.Load(newDir);
            bool schema3DefaultsOk = v3Defaults.Theme == "dark" && !v3Defaults.ExpertMode && v3Defaults.Language == "ru";
            Console.WriteLine($"SELFTEST settings old_ignored={oldNotUsed} saved_honoured={savedHonoured} schema3={schema3Ok}/{invalidLangOk}/{legacyPresetIgnoredOk}/{schema3DefaultsOk}");
            ok &= oldNotUsed && savedHonoured && schema3Ok && invalidLangOk && legacyPresetIgnoredOk && schema3DefaultsOk;
        }
        catch (Exception ex)
        {
            Console.WriteLine("SELFTEST settings exception: " + ex.Message);
            ok = false;
        }
        finally
        {
            try { Directory.Delete(temp, true); } catch (Exception) { }
        }
        return ok;
    }

    private static bool ContainsOnce(string text, string value)
    {
        int first = text.IndexOf(value, StringComparison.Ordinal);
        return first >= 0 && text.IndexOf(value, first + value.Length, StringComparison.Ordinal) < 0;
    }

    private async Task<bool> WaitForJournalDrainAsync(int timeoutMs)
    {
        int waited = 0;
        while (PendingLogCount > 0 && waited < timeoutMs)
        {
            await Task.Delay(10);
            waited += 10;
        }
        return PendingLogCount == 0;
    }

    private bool JournalLastVisible(ScrollViewer scroller, string marker)
    {
        var textBlock = _journalList.GetVisualDescendants().OfType<TextBlock>()
            .FirstOrDefault(t => t.Text is not null && t.Text.Contains(marker, StringComparison.Ordinal));
        if (textBlock is null || textBlock.Bounds.Height <= 0) return false;
        var origin = textBlock.TranslatePoint(new Point(0, 0), scroller);
        return origin is not null &&
               origin.Value.Y >= -1 &&
               origin.Value.Y + textBlock.Bounds.Height <= scroller.Viewport.Height + 4;
    }

    private async Task<bool> RunSourceMetadataSelfTestAsync()
    {
        try
        {
            await RefreshInternalAsync(preserveStatus: false);
            ShowPage("Пакеты");
            _filterMode = _language == "ru" ? "Рекомендации" : "Все пакеты";
            _filterSlot = SlotOne;
            RenderRows();
            UpdateChoiceButtons();
            await WaitUi(60);
            var stockRows = _view?.Rows ?? new List<RowDto>();
            bool stockMeta = stockRows.Count > 0 && stockRows.All(r =>
                !string.IsNullOrEmpty(r.SourceIos) &&
                r.Source.Contains("iOS " + r.SourceIos, StringComparison.Ordinal) &&
                r.SourceShort.Contains("iOS " + r.SourceIos, StringComparison.Ordinal) &&
                r.Notes.TryGetValue(SlotOne, out var n) &&
                n.StartsWith(Localizer.T("backend.source_colon_prefix"), StringComparison.Ordinal) &&
                n.Contains("iOS " + r.SourceIos, StringComparison.Ordinal) &&
                ContainsOnce(n, "iOS " + r.SourceIos));
            var telia62 = stockRows.FirstOrDefault(r => r.Identifier == "Telia_dk" && r.Version == "62.0");
            bool stockRowSelected = false;
            if (telia62 is not null)
            {
                var item = (_rowsList.ItemsSource as IEnumerable<RowItem>)?.FirstOrDefault(i =>
                    i.Row.Choice.Path == telia62.Choice.Path);
                if (item is not null)
                {
                    _rowsList.SelectedItem = item;
                    OnRowSelectionChanged(_rowsList, null!);
                    await WaitUi(30);
                    stockRowSelected = item.DisplayIdentifier.Contains("iOS 18.3", StringComparison.Ordinal) &&
                        _rowNote.Text!.Contains(Localizer.T("backend.source_prefix"), StringComparison.Ordinal) &&
                        _rowNote.Text!.Contains("iOS 18.3", StringComparison.Ordinal);
                }
            }
            Console.WriteLine($"SELFTEST source stock_meta={stockMeta} stock_selected={stockRowSelected}");

            await SetExpertModeAsync(true, persist: false);
            await WaitUi(80);
            _filterMode = "Все пакеты";
            RenderRows();
            UpdateChoiceButtons();
            await WaitUi(50);
            var expertRows = _view?.Rows ?? new List<RowDto>();
            var telia68 = expertRows.Where(r => r.Identifier == "Telia_dk" && r.Version == "68.0").ToList();
            bool variantLabels = telia68.Count >= 5 &&
                telia68.All(r => r.SourceIos == "26.3" &&
                                 r.Source.Contains("iOS 26.3", StringComparison.Ordinal) &&
                                 r.SourceShort.Contains("iOS 26.3", StringComparison.Ordinal)) &&
                telia68.Select(r => r.Source).Distinct(StringComparer.Ordinal).Count() == telia68.Count &&
                telia68.Select(r => r.SourceShort).Distinct(StringComparer.Ordinal).Count() == telia68.Count;
            bool choicesDistinct = false;
            if (_view is not null)
            {
                var (items, map) = PrepareChoices(_view);
                int matched = 0;
                foreach (var row in telia68)
                {
                    var labels = items.Where(l => l != Unchanged && map.TryGetValue(l, out var mapped) &&
                        mapped.Choice.Path == row.Choice.Path).ToList();
                    if (labels.Count == 1 &&
                        labels[0].Contains("iOS 26.3", StringComparison.Ordinal) &&
                        labels[0].Contains(row.Source, StringComparison.Ordinal))
                        matched++;
                }
                choicesDistinct = telia68.Count > 0 && matched == telia68.Count &&
                    _planItemsOne.Any(l => l.Contains("iOS 26.3", StringComparison.Ordinal));
            }
            var oldRow = expertRows.FirstOrDefault(r => r.Choice.Path == "telia62-d83/Telia_dk.bundle");
            bool noteVisible = false;
            bool warningOk = false;
            if (oldRow is not null)
            {
                var item = (_rowsList.ItemsSource as IEnumerable<RowItem>)?.FirstOrDefault(i =>
                    i.Row.Choice.Path == oldRow.Choice.Path);
                if (item is not null)
                {
                    _rowsList.SelectedItem = item;
                    OnRowSelectionChanged(_rowsList, null!);
                    await WaitUi(30);
                    noteVisible = item.DisplayIdentifier.Contains("iOS 18.3", StringComparison.Ordinal) &&
                        _rowNote.Text!.Contains(Localizer.T("backend.source_prefix"), StringComparison.Ordinal) &&
                        _rowNote.Text!.Contains("iOS 18.3", StringComparison.Ordinal);
                }
                warningOk = oldRow.Notes.TryGetValue(SlotOne, out var oldNote) &&
                    oldNote.Contains("iOS 18.3", StringComparison.Ordinal) &&
                    ContainsOnce(oldNote, "iOS 18.3") &&
                    oldNote.Contains("⚠", StringComparison.Ordinal) &&
                    oldNote.Contains("⚠", StringComparison.Ordinal);
                noteVisible &= warningOk;
            }
            Console.WriteLine($"SELFTEST source variants={variantLabels} choices={choicesDistinct} note={noteVisible} warning={warningOk}");
            bool ok = stockMeta && stockRowSelected && variantLabels && choicesDistinct && noteVisible && warningOk;
            await SetExpertModeAsync(false, persist: false);
            await WaitUi(80);
            _filterMode = _language == "ru" ? "Рекомендации" : "Все пакеты";
            _filterSlot = SlotOne;
            RenderRows();
            UpdateChoiceButtons();
            await WaitUi(30);
            return ok;
        }
        catch (Exception ex)
        {
            Console.WriteLine("SELFTEST source exception: " + ex.Message);
            return false;
        }
    }

    private async Task<bool> RunJournalFollowSelfTestAsync()
    {
        try
        {
            ShowPage("Пакеты");
            await WaitUi(80);
            var scroller = _journalScroller ?? _journalList.GetVisualDescendants().OfType<ScrollViewer>().FirstOrDefault();
            if (scroller is null)
            {
                Console.WriteLine("SELFTEST journal follow scroller missing");
                return false;
            }
            _journalScroller = scroller;
            _journalFollow = true;
            string tail = string.Concat(Enumerable.Repeat("переносимый длинный текст события журнала ", 4));
            for (int i = 0; i < 240; i++)
            {
                string marker = i == 239 ? "ТЕСТ-ЖУРНАЛ-КОНЕЦ-1 " : $"ТЕСТ-ЖУРНАЛ-ДЛИННЫЙ-{i:000} ";
                QueueLog(marker + tail + "\n");
            }
            var drainSw = Stopwatch.StartNew();
            bool drained = await WaitForJournalDrainAsync(5000);
            double drainMs = drainSw.Elapsed.TotalMilliseconds;
            await WaitUi(400);
            bool overflow = scroller.Extent.Height > scroller.Viewport.Height + 50;
            bool follow1 = _journalFollow;
            bool bottom1 = scroller.Offset.Y + scroller.Viewport.Height >= scroller.Extent.Height - 3;
            bool last1 = JournalLastVisible(scroller, "ТЕСТ-ЖУРНАЛ-КОНЕЦ-1");

            for (int i = 0; i < 40; i++) QueueLog($"ТЕСТ-ЖУРНАЛ-ВТОРОЙ-{i:000} " + tail + "\n");
            QueueLog("ТЕСТ-ЖУРНАЛ-КОНЕЦ-2 " + tail + "\n");
            bool drained2 = await WaitForJournalDrainAsync(4000);
            await WaitUi(350);
            bool follow2 = _journalFollow;
            bool bottom2 = scroller.Offset.Y + scroller.Viewport.Height >= scroller.Extent.Height - 3;
            bool last2 = JournalLastVisible(scroller, "ТЕСТ-ЖУРНАЛ-КОНЕЦ-2");

            await WaitUi(200);
            double maxBefore = Math.Max(0, scroller.Extent.Height - scroller.Viewport.Height);
            double upTarget = Math.Max(0, scroller.Offset.Y - 180);
            if (upTarget >= scroller.Offset.Y - 20)
                upTarget = Math.Max(0, scroller.Offset.Y - Math.Max(40, maxBefore / 3));
            scroller.Offset = new Vector(0, upTarget);
            await WaitUi(180);
            bool manualDetached = !_journalFollow;
            double detachedOffset = scroller.Offset.Y;
            QueueLog("ТЕСТ-ЖУРНАЛ-ОТРЫВ " + tail + "\n");
            bool drained3 = await WaitForJournalDrainAsync(3000);
            await WaitUi(250);
            bool stayedDetached = !_journalFollow && Math.Abs(scroller.Offset.Y - detachedOffset) < 8;

            double bottomTarget = Math.Max(0, scroller.Extent.Height - scroller.Viewport.Height);
            scroller.Offset = new Vector(0, bottomTarget);
            await WaitUi(200);
            bool manualReattached = _journalFollow;
            QueueLog("ТЕСТ-ЖУРНАЛ-КОНЕЦ-3 " + tail + "\n");
            bool drained4 = await WaitForJournalDrainAsync(3000);
            await WaitUi(350);
            bool followed3 = _journalFollow &&
                scroller.Offset.Y + scroller.Viewport.Height >= scroller.Extent.Height - 3 &&
                JournalLastVisible(scroller, "ТЕСТ-ЖУРНАЛ-КОНЕЦ-3");

            // Resize viewport while follow is active: automatic offset reduction
            // must not be mistaken for a manual scroll-up.
            double oldHeight = Height;
            Height = 900;
            await WaitUi(350);
            bool resizeKept = _journalFollow &&
                scroller.Offset.Y + scroller.Viewport.Height >= scroller.Extent.Height - 3;
            QueueLog("ТЕСТ-ЖУРНАЛ-РАЗМЕР " + tail + "\n");
            bool drained5 = await WaitForJournalDrainAsync(3000);
            await WaitUi(350);
            bool resizeFollowed = _journalFollow &&
                scroller.Offset.Y + scroller.Viewport.Height >= scroller.Extent.Height - 3 &&
                JournalLastVisible(scroller, "ТЕСТ-ЖУРНАЛ-РАЗМЕР");
            Height = oldHeight;
            await WaitUi(350);
            bool resizeRestored = _journalFollow;

            // Manual scroll-up during an active automatic pin/drain window must
            // cancel pending follow callbacks and stay detached.
            for (int i = 0; i < 120; i++) QueueLog($"ТЕСТ-ЖУРНАЛ-ГОНКА-{i:000} " + tail + "\n");
            await Task.Delay(20);
            _journalFollow = true;
            KeepJournalAtEnd();
            bool raceAutoWindow = _autoScrolling && _journalFollow;
            double raceUp = Math.Max(0, scroller.Offset.Y - 160);
            if (raceUp >= scroller.Offset.Y - 20)
                raceUp = Math.Max(0, scroller.Offset.Y - 60);
            scroller.Offset = new Vector(0, raceUp);
            await WaitUi(140);
            bool raceDetached = !_journalFollow && !_autoScrolling;
            double raceOffset = scroller.Offset.Y;
            bool raceDrained = await WaitForJournalDrainAsync(4000);
            await WaitUi(350);
            double raceMax = Math.Max(0, scroller.Extent.Height - scroller.Viewport.Height);
            bool raceStayed = !_journalFollow && Math.Abs(scroller.Offset.Y - raceOffset) < 12 &&
                              scroller.Offset.Y < raceMax - 20;
            scroller.Offset = new Vector(0, raceMax);
            await WaitUi(200);
            bool raceReattached = _journalFollow;
            QueueLog("ТЕСТ-ЖУРНАЛ-ГОНКА-КОНЕЦ " + tail + "\n");
            bool drained6 = await WaitForJournalDrainAsync(3000);
            await WaitUi(350);
            bool raceFollowed = _journalFollow &&
                scroller.Offset.Y + scroller.Viewport.Height >= scroller.Extent.Height - 3 &&
                JournalLastVisible(scroller, "ТЕСТ-ЖУРНАЛ-ГОНКА-КОНЕЦ");

            bool batchOk = drainMs < 2500;
            bool ok = drained && drained2 && drained3 && drained4 && drained5 && drained6 &&
                      batchOk && overflow &&
                      follow1 && bottom1 && last1 && follow2 && bottom2 && last2 &&
                      manualDetached && stayedDetached && manualReattached && followed3 &&
                      resizeKept && resizeFollowed && resizeRestored &&
                      raceAutoWindow && raceDetached && raceDrained && raceStayed &&
                      raceReattached && raceFollowed;
            Console.WriteLine($"SELFTEST journal follow={follow1}/{follow2} bottom={bottom1}/{bottom2}/{followed3} last={last1}/{last2} drain_ms={drainMs:0.0} manual_detach={manualDetached} stayed={stayedDetached} reattach={manualReattached} resize={resizeKept}/{resizeFollowed}/{resizeRestored} race={raceAutoWindow}/{raceDetached}/{raceStayed}/{raceReattached}/{raceFollowed} ok={ok}");
            return ok;
        }
        catch (Exception ex)
        {
            Console.WriteLine("SELFTEST journal follow exception: " + ex.Message);
            return false;
        }
    }

    private async Task<bool> RunI18nSelfTestAsync()
    {
        try
        {
            bool ok = true;
            ok &= LanguageResolver.Resolve("ru", "en", "en", new[] { "en-US" }) == "ru";
            ok &= LanguageResolver.Resolve(null, "ru", "en", new[] { "en-US" }) == "ru";
            ok &= LanguageResolver.Resolve(null, "auto", "en-US", new[] { "ru-RU" }) == "en";
            ok &= LanguageResolver.Resolve(null, null, null, new[] { "fr-FR" }) == "en";
            ok &= LanguageResolver.Resolve(null, null, null, new[] { "de-DE" }) == "en";
            ok &= LanguageResolver.MapTag("fr-FR") == "en";
            ok &= LanguageResolver.MapTag("ru_BY") == "ru";
            ok &= LanguageResolver.MapTag("RU") == "ru";
            ok &= LanguageResolver.MapTag("zh-CN") == "zh";
            ok &= LanguageResolver.MapTag("zh_Hans_CN") == "zh";
            bool linuxEnvOk = LanguageResolver.Resolve(null, null, null,
                LanguageResolver.LinuxEnvironmentLanguages(name => name switch
                {
                    "LANGUAGE" => "ru_RU.UTF-8@modifier",
                    "LANG" => "en_US.UTF-8",
                    _ => null
                })) == "ru";
            ok &= linuxEnvOk;
            Console.WriteLine($"SELFTEST i18n linux_env={linuxEnvOk}");

            if (_view is null) await RefreshInternalAsync(preserveStatus: false);
            if (_view is null) return false;
            ShowPage("Пакеты");
            _filterSlot = SlotOne;
            _filterMode = "Все пакеты";
            RenderRows();
            await WaitUi(50);
            var firstItem = (_rowsList.ItemsSource as IEnumerable<RowItem>)?.FirstOrDefault();
            if (firstItem is not null)
            {
                _rowsList.SelectedItem = firstItem;
                OnRowSelectionChanged(_rowsList, null!);
                await WaitUi(20);
                OnAssignClick(null!, null!);
                await WaitUi(20);
            }
            string selectedChoice = SelectedChoices().TryGetValue(SlotOne, out var chosen)
                ? chosen.Identifier + "|" + chosen.Version + "|" + chosen.Path : "";
            string pageBefore = _currentPage;
            string slotBefore = _filterSlot;
            bool followBefore = _journalFollow;
            var journalScroller = _journalList.GetVisualDescendants().OfType<ScrollViewer>().FirstOrDefault();
            double offsetBefore = journalScroller?.Offset.Y ?? -1;

            _apnCountry = "ru";
            _apnOperator = "mts";
            UpdateApnPage();
            string original = _language;
            foreach (var lang in new[] { "en", "ru" })
            {
                await ChangeLanguageAsync(lang, persist: true);
                await WaitUi(60);
                bool languageOk = _language == lang && Localizer.Language == lang;
                string effectiveFont = FontFamily?.Name ?? "";
                string expectedFont = OperatingSystem.IsMacOS() ? "Helvetica Neue"
                    : OperatingSystem.IsWindows() ? "Segoe UI" : "DejaVu Sans";
                bool windowFaceOk = FontManager.Current.TryGetGlyphTypeface(
                    new Typeface(FontFamily, FontStyle.Normal, FontWeight.Normal), out var windowFace);
                string resolvedFace = windowFaceOk ? windowFace.FamilyName : "";
                bool fontOk = windowFaceOk && effectiveFont == expectedFont && resolvedFace == expectedFont;
                bool comboFontOk = _languageCombo.FontFamily?.Name == expectedFont;
                _languageCombo.IsDropDownOpen = true;
                await WaitUi(60);
                bool popupFontOk = true;
                var expectedLabels = new[]
                {
                    Localizer.T("language.english"), Localizer.T("language.russian"), Localizer.T("language.chinese")
                };
                for (int i = 0; i < expectedLabels.Length; i++)
                {
                    var container = _languageCombo.ContainerFromIndex(i);
                    if (container is null) { popupFontOk = false; continue; }
                    var itemFont = container.GetType().GetProperty("FontFamily")?.GetValue(container) as FontFamily;
                    if (itemFont?.Name != expectedFont) popupFontOk = false;
                    bool labelFound = false;
                    foreach (var tb in container.GetVisualDescendants().OfType<TextBlock>())
                    {
                        if (tb.FontFamily?.Name != expectedFont) popupFontOk = false;
                        if (tb.Text == expectedLabels[i]) labelFound = true;
                    }
                    popupFontOk &= labelFound;
                }
                _languageCombo.IsDropDownOpen = false;
                await WaitUi(30);
                fontOk &= comboFontOk && popupFontOk;
                bool navOk = (_navPackages.Content as string) == Localizer.T("nav.packages") &&
                             (_refreshButton.Content as string) == Localizer.T("refresh.button");
                bool comboOk = _languageCombo.SelectedItem is LanguageOption option &&
                               option.Code == lang && option.Short == Localizer.T("language.short." + lang);
                bool viewOk = _view is not null && _view.Device.Product == "iPhone16,1" &&
                              _currentPage == pageBefore && _filterSlot == slotBefore;
                bool choiceOk = SelectedChoices().TryGetValue(SlotOne, out var after) &&
                                after.Identifier + "|" + after.Version + "|" + after.Path == selectedChoice;
                bool journalOk = _journalFollow == followBefore &&
                                 (journalScroller is null || (followBefore
                                     ? JournalAtBottom(journalScroller)
                                     : Math.Abs(journalScroller.Offset.Y - offsetBefore) < 2.5));
                string devicePrefix = Localizer.T("common.device_details").Split('{')[0].Trim();
                string readPrefix = Localizer.T("log.read_device");
                bool journalLocalized = _journal.Any(e =>
                    e.Text.StartsWith(devicePrefix, StringComparison.Ordinal) ||
                    e.Text.StartsWith(readPrefix, StringComparison.Ordinal));
                journalOk &= journalLocalized;
                bool apnOk = lang == "ru"
                    ? _apnData is not null && _apnData.Available &&
                      _apnTitle.Text == Localizer.T("apn.title_region") &&
                      (_apnText.Text ?? "").Contains("internet.mts.ru", StringComparison.Ordinal)
                    : _apnData is not null && !_apnData.Available &&
                      _apnTitle.Text == Localizer.T("apn.title_generic") &&
                      !(_apnText.Text ?? "").Contains("internet.mts.ru", StringComparison.Ordinal) &&
                      !(_apnText.Text ?? "").Any(ch => ch >= 'Ѐ' && ch <= 'ӿ') &&
                      string.IsNullOrEmpty(_hello?.ApnHelp);
                bool stateOk = languageOk && fontOk && navOk && comboOk && viewOk && choiceOk && journalOk && apnOk;
                Console.WriteLine($"SELFTEST i18n lang={lang} language={languageOk} font={fontOk} nav={navOk} combo={comboOk} view={viewOk} choice={choiceOk} journal={journalOk} apn={apnOk}");
                var journalTextBlock = _journalList.GetVisualDescendants().OfType<TextBlock>().FirstOrDefault(t => !string.IsNullOrEmpty(t.Text));
                string RunFonts(TextBlock block)
                {
                    try
                    {
                        var ln = block.TextLayout?.TextLines.FirstOrDefault();
                        if (ln is null) return "";
                        var names = new List<string>();
                        foreach (var tr in ln.TextRuns)
                        {
                            var gp = tr.GetType().GetProperty("GlyphRun",
                                System.Reflection.BindingFlags.Public | System.Reflection.BindingFlags.NonPublic |
                                System.Reflection.BindingFlags.Instance);
                            if (gp?.GetValue(tr) is GlyphRun gr) names.Add(gr.GlyphTypeface.FamilyName);
                        }
                        return string.Join(" ", names);
                    }
                    catch (Exception) { return ""; }
                }
                string journalRuns = journalTextBlock is null ? "" : RunFonts(journalTextBlock);
                ShowPage("Журнал операций");
                await WaitUi(30);
                UpdateJournalPageText();
                await WaitUi(20);
                var presenter = _journalPageText.GetVisualDescendants().OfType<global::Avalonia.Controls.Presenters.TextPresenter>().FirstOrDefault();
                string pageRuns = "";
                if (presenter?.TextLayout is { } ptl && ptl.TextLines.FirstOrDefault() is { } pln)
                {
                    foreach (var tr in pln.TextRuns)
                    {
                        var gp = tr.GetType().GetProperty("GlyphRun",
                            System.Reflection.BindingFlags.Public | System.Reflection.BindingFlags.NonPublic |
                            System.Reflection.BindingFlags.Instance);
                        if (gp?.GetValue(tr) is GlyphRun gr && !pageRuns.Contains(gr.GlyphTypeface.FamilyName, StringComparison.Ordinal))
                            pageRuns = (pageRuns.Length == 0 ? "" : pageRuns + " ") + gr.GlyphTypeface.FamilyName;
                    }
                }
                bool runsOk = journalRuns.Length > 0 && pageRuns.Length > 0 &&
                    journalRuns == expectedFont && pageRuns == expectedFont;
                Console.WriteLine($"SELFTEST i18n fontruns lang={lang} journal={journalRuns} page={pageRuns} ok={runsOk}");
                bool IsTestMarker(string text) =>
                    text.Contains("ТЕСТ-", StringComparison.Ordinal) ||
                    text.Contains("Тестовая строка журнала", StringComparison.Ordinal);
                bool HasCyrillicText(string text) => text.Any(ch => ch >= 'Ѐ' && ch <= 'ӿ');
                var cyrEntries = lang == "ru" ? new List<JournalEntry>() :
                    _journal.Where(e => !IsTestMarker(e.Text) && HasCyrillicText(e.Text)).ToList();
                bool pageNoCyr = lang == "ru" ||
                    (_journalPageText.Text ?? "").Split('\n').All(line => IsTestMarker(line) || !HasCyrillicText(line));
                ShowPage("Пакеты");
                await WaitUi(20);
                bool journalNoCyr = cyrEntries.Count == 0 && pageNoCyr;
                bool historyFactsOk = _journal.Any(e => e.Text.Contains("SIM 1", StringComparison.Ordinal) &&
                    e.Text.Contains("MTS_ru 73.0", StringComparison.Ordinal));
                if (!journalNoCyr)
                {
                    foreach (var bad in cyrEntries.Take(8))
                        Console.WriteLine($"SELFTEST i18n cyr_entry lang={lang} text={bad.Text.Replace("\n", " ").Substring(0, Math.Min(160, bad.Text.Length))}");
                }
                Console.WriteLine($"SELFTEST i18n journal_script lang={lang} no_cyrillic={journalNoCyr} history_facts={historyFactsOk} cyr_entries={cyrEntries.Count}");
                fontOk &= runsOk;
                stateOk = languageOk && fontOk && navOk && comboOk && viewOk && choiceOk && journalOk && apnOk;
                ok &= journalNoCyr && historyFactsOk;
                ok &= stateOk;
                ok &= Localizer.MissingKeys.Count == 0;
            }

            var savedDeviceView = _view;
            string layoutLang = _language;
            try
            {
                _view = null;
                foreach (var lang in new[] { "en", "ru" })
                {
                    await ChangeLanguageAsync(lang, persist: false);
                    await WaitUi(30);
                    string expectedAssign = Localizer.F("packages.assign_sim", ("number", 1));
                    bool noDeviceOk = (_assignButton.Content as string) == expectedAssign &&
                        _tableSummary.Text == Localizer.T("packages.no_fresh_catalog") &&
                        _deviceLabel.Text == Localizer.T("device.no_fresh") &&
                        _simLabel1.Text == Localizer.T("device.no_fresh_short") &&
                        _simTitle1.Text == "SIM 1" && _simTitle2.Text == "SIM 2";
                    SetStatusKey("adapter.error.usb_not_found", "");
                    string usbStatus = Localizer.T("adapter.error.usb_not_found");
                    LogAdapterError(new AdapterException("usb_error", usbStatus, "usb_not_found", "raw"));
                    await WaitForJournalDrainAsync(1000);
                    bool usbOk = _statusText.Text == usbStatus &&
                        _journal.Any(e => e.Text.Contains(usbStatus, StringComparison.Ordinal));
                    Console.WriteLine($"SELFTEST i18n no_device={lang} ui={noDeviceOk} usb={usbOk}");
                    ok &= noDeviceOk && usbOk;
                }
                SetStatus("● preserved-status", "success");
                string statusLangBefore = _language;
                string statusLangOther = statusLangBefore == "en" ? "ru" : "en";
                await ChangeLanguageAsync(statusLangOther, persist: false);
                await WaitUi(30);
                bool statusPreserved = _statusText.Text == "● preserved-status";
                await ChangeLanguageAsync(statusLangBefore, persist: false);
                await WaitUi(30);
                Console.WriteLine($"SELFTEST i18n status_preserved={statusPreserved}");
                _lastOutcome = new OperationOutcomeDto
                {
                    Status = "verified", Message = "previous success", MessageKey = "outcome.install_verified"
                };
                SetStatus("● current unkeyed error", "error");
                await ChangeLanguageAsync(statusLangOther, persist: false);
                await WaitUi(20);
                bool statusOwned = _statusText.Text == "● current unkeyed error";
                await ChangeLanguageAsync("en", persist: false);
                await WaitUi(20);
                var keyedOutcome = new OperationOutcomeDto
                {
                    Status = "failed",
                    Message = "Operation not completed: SIM 1: iPhone rejected the package",
                    MessageKey = "outcome.not_complete_details",
                    MessageI18n = new Dictionary<string, string>
                    {
                        ["en"] = "Operation not completed: SIM 1: iPhone rejected the package",
                        ["ru"] = "Операция не завершена: SIM 1: iPhone отклонил пакет"
                    },
                    MessageArgs = new Dictionary<string, string> { ["reason"] = "r" },
                    MessageArgsI18n = new Dictionary<string, Dictionary<string, string>>
                    {
                        ["en"] = new() { ["reason"] = "r_en" },
                        ["ru"] = new() { ["reason"] = "r_ru" }
                    }
                };
                _lastOutcome = keyedOutcome;
                SetStatusFromOutcome("● " + LocalizedOutcomeMessage(keyedOutcome), "error");
                await ChangeLanguageAsync("ru", persist: false);
                await WaitUi(20);
                QueueKeyedOutcomeLog(keyedOutcome);
                await WaitForJournalDrainAsync(1000);
                bool outcomeRu = _statusText.Text == "● " + keyedOutcome.MessageI18n["ru"] &&
                    _journal.Any(e => e.Text == keyedOutcome.MessageI18n["ru"]);
                await ChangeLanguageAsync("en", persist: false);
                await WaitUi(20);
                bool outcomeEn = _statusText.Text == "● " + keyedOutcome.MessageI18n["en"] &&
                    !ExtractBindHasCyr(_statusText.Text ?? "");
                var missingLine = new SimLineDto
                {
                    StatusKey = "backend.line_missing",
                    StatusFields = new Dictionary<string, string> { ["fields"] = "IMSI и ICCID" },
                    StatusFieldsI18n = new Dictionary<string, Dictionary<string, string>>
                    {
                        ["en"] = new() { ["fields"] = "IMSI and ICCID" },
                        ["ru"] = new() { ["fields"] = "IMSI и ICCID" }
                    }
                };
                string missingEn = LocalizedLineStatus(missingLine);
                await ChangeLanguageAsync("ru", persist: false);
                await WaitUi(20);
                string missingRu = LocalizedLineStatus(missingLine);
                bool missingFieldsOk = !ExtractBindHasCyr(missingEn) &&
                    missingRu.Contains("IMSI и ICCID", StringComparison.Ordinal);
                Console.WriteLine($"SELFTEST i18n status_owned={statusOwned} outcome_ru={outcomeRu} outcome_en={outcomeEn} missing_fields={missingFieldsOk}");
                ok &= statusPreserved && statusOwned && outcomeRu && outcomeEn && missingFieldsOk;
            }
            finally
            {
                _view = savedDeviceView;
                await ChangeLanguageAsync(layoutLang, persist: false);
                await WaitUi(30);
                SetStatusKey("status.virtual_bench", "running");
            }

            bool HasCyrillic(string value) => value.Any(ch => ch >= 'Ѐ' && ch <= 'ӿ');
            await ChangeLanguageAsync("en", persist: false);
            await WaitUi(80);
            bool recommendationsEnOk = _view is not null && !_modeRecommended.IsVisible &&
                _view.Rows.All(r => r.Recommended.Count == 0) &&
                _view.Rows.All(r => !r.Notes.TryGetValue(SlotOne, out var n) || !n.Contains("★", StringComparison.Ordinal)) &&
                _view.Rows.All(r => !r.Notes.TryGetValue(SlotOne, out var n) || !HasCyrillic(n));
            bool viewHasPresetFields = _view is not null &&
                typeof(ViewData).GetProperty("PresetMode") is not null;
            Console.WriteLine($"SELFTEST i18n recommendations_en={recommendationsEnOk} preset_fields={viewHasPresetFields}");
            await ChangeLanguageAsync("ru", persist: false);
            await WaitUi(80);
            bool recommendationsRuOk = _view is not null && _modeRecommended.IsVisible &&
                _view.Rows.Any(r => r.Recommended.Contains(SlotOne)) &&
                _view.Rows.Any(r => r.Notes.TryGetValue(SlotOne, out var n) &&
                    n.Contains("★", StringComparison.Ordinal) && HasCyrillic(n));
            Console.WriteLine($"SELFTEST i18n recommendations_ru={recommendationsRuOk}");
            ok &= recommendationsEnOk && recommendationsRuOk && !viewHasPresetFields;

            // Busy local language switch: rows/APN must switch immediately without resetting state.
            await ChangeLanguageAsync("ru", persist: false);
            await WaitUi(60);
            string busyChoice = SelectedChoices().TryGetValue(SlotOne, out var busyChosen)
                ? busyChosen.Identifier + "|" + busyChosen.Version + "|" + busyChosen.Path : "";
            string busyPage = _currentPage;
            string busySlot = _filterSlot;
            string busyFilter = _filterMode;
            bool busyExpert = _expertMode;
            SetBusy(true);
            bool busyEn = false;
            try
            {
                await ChangeLanguageAsync("en", persist: false);
                await WaitUi(60);
                busyEn = _language == "en" && _view is not null &&
                    _view.Rows.All(r => r.Recommended.Count == 0) &&
                    _view.Rows.All(r => !r.Notes.TryGetValue(SlotOne, out var n) ||
                        (!HasCyrillic(n) && !n.Contains("★", StringComparison.Ordinal))) &&
                    _apnData is { Available: false } &&
                    _apnTitle.Text == Localizer.T("apn.title_generic") &&
                    _currentPage == busyPage && _filterSlot == busySlot && _expertMode == busyExpert &&
                    (string.IsNullOrEmpty(busyChoice) ||
                     (SelectedChoices().TryGetValue(SlotOne, out var afterBusy) &&
                      afterBusy.Identifier + "|" + afterBusy.Version + "|" + afterBusy.Path == busyChoice));
            }
            finally { SetBusy(false); }
            await ChangeLanguageAsync("ru", persist: false);
            await WaitUi(60);
            _filterMode = busyFilter;
            RenderRows();
            UpdateChoiceButtons();
            Console.WriteLine($"SELFTEST i18n busy_local={busyEn}");

            // A stale set_language response from an older generation must be ignored.
            int savedGeneration = _languageGeneration;
            string currentLang = _language;
            _languageGeneration = savedGeneration + 5;
            ApplyLanguageState(new LanguageStateDto { Language = currentLang == "en" ? "ru" : "en" }, savedGeneration + 4);
            bool staleIgnored = _language == currentLang && Localizer.Language == currentLang;
            _languageGeneration = savedGeneration;
            Console.WriteLine($"SELFTEST i18n stale_language_ignored={staleIgnored}");
            ok &= busyEn && staleIgnored;
            bool batchOk = false;
            try
            {
                var batchItems = Enumerable.Range(0, 2000).Select(_ =>
                {
                    string text = new string('a', 600);
                    return (Entry: new JournalEntry { Text = text, SourceText = text }, Text: text);
                }).ToList();
                var batches = BuildTranslateBatches(batchItems);
                batchOk = batches.Count > 1 && batches.Sum(batch => batch.Count) == 2000 &&
                          batches.All(batch =>
                              JsonSerializer.SerializeToUtf8Bytes(batch.Select(item => item.Text).ToList()).Length + 256 < 1024 * 1024);
            }
            catch (Exception) { }
            bool expertHistoryOk = _journal.Any(e => e.Text == Localizer.T("expert.log_on").Trim()) &&
                                   _journal.Any(e => e.Text == Localizer.T("expert.log_off").Trim());
            Console.WriteLine($"SELFTEST i18n batch={batchOk} expert_history={expertHistoryOk}");
            ok &= batchOk && expertHistoryOk;
            string enDetail = "no package for the exact model/board/build is available for MTS_ru";
            string ruDetail = "для MTS_ru нет пакета точной модели/платы/сборки";
            await ChangeLanguageAsync("en", persist: false);
            await WaitUi(80);
            OnUpdateBindingsClick(null!, null!);
            await WaitNotBusyAsync(8000);
            await WaitForJournalDrainAsync(3000);
            await WaitUi(80);
            bool planOutcomeEn = _lastOutcome is { Status: "failed" } &&
                _lastOutcome.Message.Contains("Binding update blocked", StringComparison.Ordinal) &&
                !HasCyrillic(_lastOutcome.Message) &&
                _journal.Any(e => e.Text.Contains(enDetail, StringComparison.Ordinal));
            bool statusHistoryEn = _journal.All(e => !e.Text.Contains("готова", StringComparison.Ordinal));
            await ChangeLanguageAsync("ru", persist: false);
            await WaitUi(120);
            await WaitForJournalDrainAsync(3000);
            bool planOutcomeRu = _journal.Any(e => e.Text.Contains(ruDetail, StringComparison.Ordinal)) &&
                !_journal.Any(e => e.Text.Contains(enDetail, StringComparison.Ordinal));
            bool statusHistoryRu = _journal.Any(e => e.Text.Contains("готова", StringComparison.Ordinal));
            Console.WriteLine($"SELFTEST i18n plan_outcome en={planOutcomeEn} ru={planOutcomeRu} status_history={statusHistoryEn}/{statusHistoryRu}");
            ok &= planOutcomeEn && planOutcomeRu && statusHistoryEn && statusHistoryRu;
            bool apnAndLogOk = await RunApnHideAndLogMatrixSelfTestAsync();
            ok &= apnAndLogOk;
            await ChangeLanguageAsync(original, persist: false);
            await WaitUi(50);
            return ok;
        }
        catch (Exception ex)
        {
            Console.WriteLine("SELFTEST i18n exception: " + ex);
            return false;
        }
    }

    private async Task<bool> RunApnHideAndLogMatrixSelfTestAsync()
    {
        bool prevExpert = _expertMode;
        bool prevBusy = _busy;
        string prevOp = _operationLabel;
        string prevSaved = _savedLogText;
        string prevRawSaved = _rawSavedLogText;
        string prevPage = _currentPage;
        string prevLang = _language;
        int prevGen = _languageGeneration;
        try
        {
            static bool HasCyr(string? s) => !string.IsNullOrEmpty(s) && s.Any(ch => ch >= 'Ѐ' && ch <= 'ӿ');
            static bool HasBadTokens(string? s)
            {
                if (string.IsNullOrEmpty(s)) return false;
                string[] forbidden =
                {
                    "Traceback", "KeyError", "FormatError",
                    "Message details are unavailable in English",
                    "Пункт 4", "пункт 3", "профили главный экран",
                    "сброс раздел", "уже разрешена", "(("
                };
                if (forbidden.Any(tok => s.Contains(tok, StringComparison.Ordinal))) return true;
                // Allow nested UTC offset inside timestamp parens: (YYYY-MM-DD HH:MM (UTC±HH:MM))
                string normalized = System.Text.RegularExpressions.Regex.Replace(
                    s, @"\(\d{4}-\d{2}-\d{2} \d{2}:\d{2} \(UTC[+-]\d{2}:\d{2}\)\)", "<local-ts>");
                return normalized.Contains("))", StringComparison.Ordinal);
            }
            static bool HasRawPlaceholder(string? s)
            {
                if (string.IsNullOrEmpty(s)) return false;
                return System.Text.RegularExpressions.Regex.IsMatch(s, @"\{[a-z_][a-z0-9_]*\}");
            }

            // 1. APN hidden in EN (including expert_mode=true) and direct ShowPage blocked
            _expertMode = true;
            await ChangeLanguageAsync("en", persist: false);
            await WaitUi(30);
            ShowPage("APN и MMS");
            await WaitUi(20);
            bool apnEnHidden = !_navApn.IsVisible && !_pageApn.IsVisible &&
                _currentPage == "Пакеты" && _pagePackages.IsVisible &&
                _navPackages.Classes.Contains("active") && !_navApn.Classes.Contains("active");
            _expertMode = prevExpert;

            // 2. RU (open APN) -> EN idle redirects to Packages
            await ChangeLanguageAsync("ru", persist: false);
            await WaitUi(30);
            ShowPage("APN и MMS");
            await WaitUi(20);
            bool ruOpenOk = _navApn.IsVisible && _currentPage == "APN и MMS" && _pageApn.IsVisible &&
                (_apnText.Text ?? "").Contains("internet.mts.ru", StringComparison.Ordinal);
            await ChangeLanguageAsync("en", persist: false);
            await WaitUi(30);
            bool apnRuToEnIdle = !_navApn.IsVisible && !_pageApn.IsVisible &&
                _currentPage == "Пакеты" && _pagePackages.IsVisible &&
                _navPackages.Classes.Contains("active") && !_navApn.Classes.Contains("active");

            // 3. RU (open APN) -> EN while _busy redirects to Packages
            await ChangeLanguageAsync("ru", persist: false);
            await WaitUi(30);
            ShowPage("APN и MMS");
            await WaitUi(20);
            _busy = true;
            _operationLabel = "Привязка пакетов";
            await ChangeLanguageAsync("en", persist: false);
            await WaitUi(30);
            bool apnRuToEnBusy = !_navApn.IsVisible && !_pageApn.IsVisible &&
                _currentPage == "Пакеты" && _pagePackages.IsVisible &&
                _navPackages.Classes.Contains("active") && !_navApn.Classes.Contains("active");
            _busy = prevBusy;
            _operationLabel = prevOp;

            // 4. EN -> RU restores APN button and opens full Russian help
            await ChangeLanguageAsync("ru", persist: false);
            await WaitUi(30);
            ShowPage("APN и MMS");
            await WaitUi(20);
            bool apnEnToRu = ruOpenOk && _navApn.IsVisible && _currentPage == "APN и MMS" &&
                _pageApn.IsVisible && (_apnText.Text ?? "").Contains("internet.mts.ru", StringComparison.Ordinal);

            // 5. Rapid RU -> EN -> RU -> EN toggle
            bool apnRapidToggle = true;
            foreach (var l in new[] { "ru", "en", "ru", "en" })
            {
                await ChangeLanguageAsync(l, persist: false);
                await WaitUi(20);
                if (l == "en")
                {
                    ShowPage("APN и MMS");
                    apnRapidToggle &= !_navApn.IsVisible && !_pageApn.IsVisible && _currentPage == "Пакеты";
                }
                else
                {
                    apnRapidToggle &= _navApn.IsVisible;
                }
            }

            // 6. Live journal clean check across language toggles
            bool logLangLiveClean = true;
            foreach (var l in new[] { "ru", "en", "ru", "en" })
            {
                await ChangeLanguageAsync(l, persist: false);
                await WaitUi(30);
                foreach (var entry in _journal)
                {
                    string t = entry.Text ?? "";
                    bool isTestMarker = t.Contains("ТЕСТ-", StringComparison.Ordinal) ||
                        t.Contains("Тестовая строка журнала", StringComparison.Ordinal);
                    if (!isTestMarker && HasBadTokens(t)) logLangLiveClean = false;
                    if (!isTestMarker && HasRawPlaceholder(t)) logLangLiveClean = false;
                    if (l == "en" && !isTestMarker && HasCyr(t)) logLangLiveClean = false;
                }
            }

            // 7. Anonymized saved JSONL reversibility (RU -> EN -> RU idle, busy, and EN -> RU -> EN)
            string sampleJsonl = string.Join("\n", new[]
            {
                "{\"ts\":\"2026-12-19T08:39:32Z\",\"event\":\"plan\",\"mcc\":\"250\",\"expert_mode\":true,\"message\":\"ВНИМАНИЕ: Кеш: пакет из iOS 27.2.1 (24B156), текущая iOS 27.3 (24C69) — возможна несовместимость.\"}",
                "{\"ts\":\"2026-12-19T08:39:33Z\",\"event\":\"downgrade\",\"message\":\"ВНИМАНИЕ: на SIM 1 сейчас активен ранее установленный пакет MTN_cy 74.0, а MTN_cy 73.0 — более старая версия. Поверх нашего пакета iOS может такую версию не принять: удалить её и включить встроенный профиль (так было на iPhone 15 Pro с Telia_dk 68.0 поверх Vodafone_ro 73.0). Надёжный порядок: сначала верните исходный профиль (пункт 3), затем установите MTN_cy 73.0. Телефон не изменён. Продолжено в экспертном режиме.\"}",
                "{\"ts\":\"2026-12-19T08:39:34Z\",\"event\":\"downgrade\",\"message\":\"ВНИМАНИЕ: на SIM 2 сейчас активен ранее установленный пакет VimpelCom_ru 74.0, а Vodafone_tr 73.0 — более старая версия. Поверх нашего пакета iOS может такую версию не принять: удалить её и включить встроенный профиль (так было на iPhone 15 Pro с Telia_dk 68.0 поверх Vodafone_ro 73.0). Надёжный порядок: сначала верните исходный профиль (пункт 3), затем установите Vodafone_tr 73.0. Телефон не изменён. Продолжено в экспертном режиме.\"}",
                "{\"ts\":\"2026-12-19T10:38:12Z\",\"event\":\"retry\",\"message\":\"ВНИМАНИЕ: такой же план уже запускался (2026-12-19 08:39 UTC) и не был подтверждён.\"}",
                "{\"ts\":\"2026-12-19T10:38:12Z\",\"event\":\"unresolved\",\"message\":\"на SIM 1 прошлая установка MTS_ru 74.0 не доведена до подтверждённого состояния: локальная запись осталась «отправлено, результат неизвестен» (сейчас на SIM: MTS_ru 74.0). Пока нет сохранённого подтверждения — квитанции проверки или записи о привязке, — пакет MTN_cy 73.0 не отправляется: ни тот же самый (повтор RETRY), ни другой — без явного подтверждения. Отправка поверх неизвестного результата может удалить привязку. Пункт 4 только читает телефон и показывает профили: он ничего не записывает и запрет не снимает. Совпадение текущего профиля с отправленным подтверждением не считается. Чтобы продолжить, выполните сброс (пункт 3): подтверждённый сброс снимает запрет и записывает SIM как свободную, либо подтвердите повторную отправку в окне подтверждения. Телефон не изменён\"}"
            });

            bool CheckSavedEn(string txt) =>
                !HasCyr(txt) && !HasBadTokens(txt) &&
                !txt.Contains("★", StringComparison.Ordinal) &&
                !txt.Contains("internet.mts.ru", StringComparison.Ordinal) &&
                !txt.Contains("APN", StringComparison.Ordinal) &&
                txt.Contains("MTS_ru 74.0", StringComparison.Ordinal) &&
                txt.Contains("VimpelCom_ru 74.0", StringComparison.Ordinal) &&
                txt.Contains("MTN_cy 74.0", StringComparison.Ordinal) &&
                txt.Contains("Vodafone_tr 73.0", StringComparison.Ordinal) &&
                txt.Contains("RESET", StringComparison.Ordinal);

            async Task SyncTestLangAsync(string lang)
            {
                _language = lang;
                Localizer.SetLanguage(lang);
                if (_adapter is null) return;
                if (_adapter.HasActiveReader)
                    await _adapter.CallBackgroundAsync<LanguageStateDto>("set_language", new { language = lang });
                else
                    await _adapter.CallAsync<LanguageStateDto>("set_language", new { language = lang });
            }

            // Idle RU -> EN -> RU
            _rawSavedLogText = sampleJsonl;
            _savedLogText = sampleJsonl;
            await SyncTestLangAsync("ru");
            await RetranslateSavedLogWhileBusyAsync(_languageGeneration);
            await SyncTestLangAsync("en");
            await RetranslateSavedLogWhileBusyAsync(_languageGeneration);
            bool savedRuEnOk = CheckSavedEn(_savedLogText) && _rawSavedLogText == sampleJsonl;
            string enSnap = _savedLogText;
            await SyncTestLangAsync("ru");
            await RetranslateSavedLogWhileBusyAsync(_languageGeneration);
            bool savedRuEnRu = savedRuEnOk && _savedLogText == sampleJsonl && _rawSavedLogText == sampleJsonl;
            if (!savedRuEnRu) Console.WriteLine($"SELFTEST log_lang debug savedRuEnOk={savedRuEnOk} en_cyr={HasCyr(enSnap)} restored={_savedLogText == sampleJsonl}");

            // Busy RU -> EN -> RU
            _busy = true;
            await SyncTestLangAsync("en");
            await RetranslateSavedLogWhileBusyAsync(_languageGeneration);
            bool savedBusyEn = CheckSavedEn(_savedLogText);
            await SyncTestLangAsync("ru");
            await RetranslateSavedLogWhileBusyAsync(_languageGeneration);
            bool savedBusy = savedBusyEn && _savedLogText == sampleJsonl && _rawSavedLogText == sampleJsonl;
            _busy = prevBusy;

            // EN -> RU -> EN
            _rawSavedLogText = sampleJsonl;
            _savedLogText = sampleJsonl;
            await SyncTestLangAsync("en");
            await RetranslateSavedLogWhileBusyAsync(_languageGeneration);
            bool enStart = CheckSavedEn(_savedLogText);
            await SyncTestLangAsync("ru");
            await RetranslateSavedLogWhileBusyAsync(_languageGeneration);
            bool enMidRu = _savedLogText == sampleJsonl;
            await SyncTestLangAsync("en");
            await RetranslateSavedLogWhileBusyAsync(_languageGeneration);
            bool savedEnRuEn = enStart && enMidRu && CheckSavedEn(_savedLogText);

            // 8. Combined stress: APN open + live journal + saved_log + _busy=true + 10 rapid switches
            await ChangeLanguageAsync("ru", persist: false);
            await WaitUi(20);
            ShowPage("APN и MMS");
            _rawSavedLogText = sampleJsonl;
            _savedLogText = sampleJsonl;
            _busy = true;
            _operationLabel = "Привязка пакетов";
            string finalLang = "en";
            var toggleTasks = new List<Task>();
            for (int i = 0; i < 10; i++)
            {
                finalLang = (i % 2 == 0) ? "ru" : "en";
                toggleTasks.Add(ChangeLanguageAsync(finalLang, persist: false));
            }
            await Task.WhenAll(toggleTasks);
            await WaitUi(50);
            // Note: in idle bench (HasActiveReader=false), SyncLanguageWithAdapterAsync reloads
            // saved_log from disk and overwrites synthetic sampleJsonl; re-apply synthetic JSONL
            // to verify 10-generation retranslation races do not leave stale RU text or clobber EN.
            _rawSavedLogText = sampleJsonl;
            _savedLogText = sampleJsonl;
            var retranslateTasks = new List<Task>();
            for (int i = 0; i < 10; i++)
            {
                int g = ++_languageGeneration;
                finalLang = (i % 2 == 0) ? "ru" : "en";
                _language = finalLang;
                Localizer.SetLanguage(finalLang);
                retranslateTasks.Add(RetranslateSavedLogWhileBusyAsync(g));
            }
            await Task.WhenAll(retranslateTasks);
            bool savedFinalOk = CheckSavedEn(_savedLogText) && _rawSavedLogText == sampleJsonl;
            bool stressOk = _language == finalLang &&
                !_navApn.IsVisible && !_pageApn.IsVisible &&
                _currentPage == "Пакеты" && savedFinalOk;
            if (!stressOk)
                Console.WriteLine($"SELFTEST log_lang stress_debug lang={_language}/{finalLang} navVis={_navApn.IsVisible} pageVis={_pageApn.IsVisible} cur={_currentPage} savedOk={savedFinalOk}");
            _busy = prevBusy;
            _operationLabel = prevOp;

            // 9. Edge cases: empty saved_log, corrupt JSONL, invalid UTF-8 replacement
            _rawSavedLogText = "";
            _savedLogText = "";
            _language = "en";
            Localizer.SetLanguage("en");
            await RetranslateSavedLogWhileBusyAsync(_languageGeneration);
            bool emptyOk = _savedLogText == "";
            _rawSavedLogText = "{broken json\nВНИМАНИЕ: \uFFFD\uFFFD\n[\"arr\"]\n";
            _savedLogText = _rawSavedLogText;
            await RetranslateSavedLogWhileBusyAsync(_languageGeneration);
            bool corruptOk = !HasCyr(_savedLogText);
            bool logLangEdge = emptyOk && corruptOk;

            Console.WriteLine($"SELFTEST apn apn_en_hidden={apnEnHidden} apn_ru_to_en_idle={apnRuToEnIdle} apn_ru_to_en_busy={apnRuToEnBusy} apn_en_to_ru={apnEnToRu} apn_rapid_toggle={apnRapidToggle}");
            Console.WriteLine($"SELFTEST log_lang log_lang_live_clean={logLangLiveClean} log_lang_saved_ru_en_ru={savedRuEnRu} log_lang_saved_busy={savedBusy} log_lang_saved_en_ru_en={savedEnRuEn} log_lang_stress_10={stressOk} log_lang_edge_empty_corrupt={logLangEdge}");
            return apnEnHidden && apnRuToEnIdle && apnRuToEnBusy && apnEnToRu && apnRapidToggle &&
                   logLangLiveClean && savedRuEnRu && savedBusy && savedEnRuEn && stressOk && logLangEdge;
        }
        finally
        {
            _expertMode = prevExpert;
            _busy = prevBusy;
            _operationLabel = prevOp;
            _savedLogText = prevSaved;
            _rawSavedLogText = prevRawSaved;
            _language = prevLang;
            Localizer.SetLanguage(prevLang);
            _languageGeneration = prevGen;
            if (!string.IsNullOrEmpty(prevPage)) ShowPage(prevPage);
        }
    }

    private static string JoinCalls(IEnumerable<string> calls) => string.Join(",", calls);

    private sealed class StallReadStream : Stream
    {
        public override bool CanRead => true;
        public override bool CanSeek => false;
        public override bool CanWrite => false;
        public override long Length => 0;
        public override long Position { get => 0; set => throw new NotSupportedException(); }
        public override void Flush() { }
        public override int Read(byte[] buffer, int offset, int count) => throw new NotSupportedException();
        public override async ValueTask<int> ReadAsync(Memory<byte> buffer, CancellationToken cancellationToken = default)
        {
            await Task.Delay(Timeout.Infinite, cancellationToken).ConfigureAwait(false);
            return 0;
        }
        public override long Seek(long offset, SeekOrigin origin) => throw new NotSupportedException();
        public override void SetLength(long value) => throw new NotSupportedException();
        public override void Write(byte[] buffer, int offset, int count) => throw new NotSupportedException();
    }

    private async Task<bool> RunAmdsSelfTestAsync()
    {
        string unicodeRoot = Path.Combine(Path.GetTempPath(),
            $"cs-amds-Тест café-{Environment.ProcessId}-{DateTime.UtcNow.Ticks}");
        try
        {
            bool ok = true;
            Directory.CreateDirectory(unicodeRoot);
            var logs = new List<string>();
            void AddLog(AmdsLogEntry entry) => logs.Add(entry.Format());
            var env = new MockAmdsEnvironment();
            var workflow = new AmdsWorkflow(env);
            ok &= env.SourceUrl == "https://www.apple.com/itunes/download/win64";
            var probeMissing = await env.ProbeAsync(0);
            ok &= probeMissing.Status == AmdsCodes.Missing;
            env.Calls.Clear();

            // 1. missing -> download -> signature -> /extract -> signature msi -> msiexec -> cleanup.
            env.InstallExitCode = 0;
            var happy = await workflow.InstallFromDownloadAsync(null, AddLog, CancellationToken.None, unicodeRoot);
            string expectedHappy = "download,verify:iTunes64Setup.exe,extract,verify:AppleMobileDeviceSupport64.msi,install";
            bool happyCalls = JoinCalls(env.Calls) == expectedHappy;
            bool happyCleanup = workflow.LastTempRoot is not null && !Directory.Exists(workflow.LastTempRoot) &&
                                workflow.LastTempRoot.StartsWith(unicodeRoot, StringComparison.Ordinal) &&
                                workflow.LastTempRoot.Contains("Тест café", StringComparison.Ordinal);
            bool happyOk = happy.Success && !happy.RebootRequired && happyCalls && happyCleanup &&
                           logs.Any(line => line.Contains("InstallFinalize", StringComparison.Ordinal)) &&
                           (workflow.LastLogTail ?? "").Contains("InstallFinalize", StringComparison.Ordinal);
            bool happyLogs = logs.Any(line => line.Contains("InstallFinalize", StringComparison.Ordinal));
            bool happyTail = (workflow.LastLogTail ?? "").Contains("InstallFinalize", StringComparison.Ordinal);
            Console.WriteLine($"SELFTEST amds happy={happyOk} success={happy.Success} reboot={happy.RebootRequired} calls={happyCalls} cleanup={happyCleanup} logs={happyLogs} tail={happyTail} log_text={string.Join("|", logs).Replace("\n", " ")}");

            // 2. Broken exe signature blocks extraction.
            env = new MockAmdsEnvironment { SignatureValidExe = false };
            workflow = new AmdsWorkflow(env);
            var badExe = await workflow.InstallFromDownloadAsync(null, AddLog, CancellationToken.None, unicodeRoot);
            bool badExeOk = !badExe.Success && badExe.ErrorCode == AmdsCodes.SignatureInvalid &&
                            JoinCalls(env.Calls) == "download,verify:iTunes64Setup.exe" &&
                            workflow.LastTempRoot is not null && !Directory.Exists(workflow.LastTempRoot);

            // 3. Broken MSI signature blocks msiexec.
            env = new MockAmdsEnvironment { SignatureValidMsi = false };
            workflow = new AmdsWorkflow(env);
            var badMsi = await workflow.InstallFromDownloadAsync(null, AddLog, CancellationToken.None, unicodeRoot);
            bool badMsiOk = !badMsi.Success && badMsi.ErrorCode == AmdsCodes.SignatureInvalid &&
                            JoinCalls(env.Calls) == "download,verify:iTunes64Setup.exe,extract,verify:AppleMobileDeviceSupport64.msi" &&
                            workflow.LastTempRoot is not null && !Directory.Exists(workflow.LastTempRoot);

            // 4. Cancelled download and UAC refusal.
            env = new MockAmdsEnvironment { DownloadCanceled = true };
            workflow = new AmdsWorkflow(env);
            var cancelled = await workflow.InstallFromDownloadAsync(null, AddLog, CancellationToken.None, unicodeRoot);
            bool cancelledOk = !cancelled.Success && cancelled.ErrorCode == AmdsCodes.DownloadCancelled &&
                               cancelled.Detail == "" &&
                               JoinCalls(env.Calls) == "download" && workflow.LastTempRoot is not null &&
                               !Directory.Exists(workflow.LastTempRoot);
            env = new MockAmdsEnvironment { DownloadTimesOut = true };
            var downloadWorkflow = new AmdsWorkflow(env);
            var timedOut = await downloadWorkflow.InstallFromDownloadAsync(null, AddLog, CancellationToken.None, unicodeRoot);
            bool downloadTimeoutOk = !timedOut.Success && timedOut.ErrorCode == AmdsCodes.DownloadTimeout &&
                                     timedOut.Detail == "" &&
                                     JoinCalls(env.Calls) == "download" && downloadWorkflow.LastTempRoot is not null &&
                                     !Directory.Exists(downloadWorkflow.LastTempRoot);
            bool headerTimeoutOk = false;
            try
            {
                await WindowsAmdsEnvironment.WithDownloadTimeoutAsync(
                    async token => { await Task.Delay(Timeout.Infinite, token); return 1; },
                    TimeSpan.FromMilliseconds(40), "header timeout", CancellationToken.None);
            }
            catch (TimeoutException) { headerTimeoutOk = true; }
            bool readTimeoutOk = false;
            try
            {
                using var stall = new StallReadStream();
                using var sink = new MemoryStream();
                await WindowsAmdsEnvironment.CopyResponseWithTimeoutAsync(
                    stall, sink, null, 0, TimeSpan.FromMilliseconds(40), CancellationToken.None);
            }
            catch (TimeoutException) { readTimeoutOk = true; }
            bool timeoutCancelOk = false;
            using (var cancelledCts = new CancellationTokenSource())
            {
                cancelledCts.Cancel();
                try
                {
                    await WindowsAmdsEnvironment.WithDownloadTimeoutAsync(
                        async token => { await Task.Delay(Timeout.Infinite, token); return 1; },
                        TimeSpan.FromSeconds(5), "header timeout", cancelledCts.Token);
                }
                catch (OperationCanceledException) { timeoutCancelOk = true; }
                catch (TimeoutException) { timeoutCancelOk = false; }
            }
            env = new MockAmdsEnvironment { InstallCanceled = true };
            workflow = new AmdsWorkflow(env);
            var uac = await workflow.InstallFromDownloadAsync(null, AddLog, CancellationToken.None, unicodeRoot);
            bool uacOk = !uac.Success && uac.ErrorCode == AmdsCodes.UacCancelled &&
                         JoinCalls(env.Calls) == expectedHappy &&
                         workflow.LastTempRoot is not null && !Directory.Exists(workflow.LastTempRoot);

            // 5. Reboot-required exit code 3010 and other failure.
            env = new MockAmdsEnvironment { InstallExitCode = 3010 };
            workflow = new AmdsWorkflow(env);
            var reboot = await workflow.InstallFromDownloadAsync(null, AddLog, CancellationToken.None, unicodeRoot);
            bool rebootOk = reboot.Success && reboot.RebootRequired &&
                            reboot.ErrorCode == AmdsCodes.InstallRebootRequired && reboot.ExitCode == 3010;
            env = new MockAmdsEnvironment { InstallExitCode = 1603 };
            workflow = new AmdsWorkflow(env);
            var failed = await workflow.InstallFromDownloadAsync(null, AddLog, CancellationToken.None, unicodeRoot);
            bool failedOk = !failed.Success && failed.ErrorCode == AmdsCodes.InstallFailed && failed.ExitCode == 1603;

            // 6. Missing MSI; the Windows 11 ARM64 path is only a mock scenario here
            // (no native ARM64 Windows host is available to verify msiexec/AMDS).
            env = new MockAmdsEnvironment { CreateMsiOnExtract = false };
            workflow = new AmdsWorkflow(env);
            var missingMsi = await workflow.InstallFromDownloadAsync(null, AddLog, CancellationToken.None, unicodeRoot);
            bool missingMsiOk = !missingMsi.Success && missingMsi.ErrorCode == AmdsCodes.MsiMissing;
            env = new MockAmdsEnvironment { CreateMsiOnExtract = false };
            workflow = new AmdsWorkflow(env);
            var arm64 = await workflow.InstallFromDownloadAsync(null, AddLog, CancellationToken.None, unicodeRoot);
            bool arm64Ok = !arm64.Success && arm64.ErrorCode == AmdsCodes.MsiMissing;
            env = new MockAmdsEnvironment { InstallTimedOut = true };
            workflow = new AmdsWorkflow(env);
            var installTimeout = await workflow.InstallFromDownloadAsync(null, AddLog, CancellationToken.None, unicodeRoot);
            bool installTimeoutOk = !installTimeout.Success && installTimeout.ErrorCode == AmdsCodes.InstallTimeout &&
                                    workflow.LastTempRoot is not null && Directory.Exists(workflow.LastTempRoot) &&
                                    File.Exists(AmdsWorkflow.DeferredMarkerPath(workflow.LastTempRoot!));
            env = new MockAmdsEnvironment { InstallRunningCancel = true };
            workflow = new AmdsWorkflow(env);
            var installCancel = await workflow.InstallFromDownloadAsync(null, AddLog, CancellationToken.None, unicodeRoot);
            bool installCancelOk = !installCancel.Success && installCancel.ErrorCode == AmdsCodes.InstallCancelled &&
                                   workflow.LastTempRoot is not null && Directory.Exists(workflow.LastTempRoot) &&
                                   File.Exists(AmdsWorkflow.DeferredMarkerPath(workflow.LastTempRoot!));

            // 7. Local .msi and .exe with spaces and non-ASCII path; selected file is preserved.
            string localMsi = Path.Combine(unicodeRoot, "Локальный Тест café.msi");
            await File.WriteAllBytesAsync(localMsi, new byte[] { 1, 2, 3 });
            env = new MockAmdsEnvironment { PickPath = localMsi };
            workflow = new AmdsWorkflow(env);
            string? picked = await env.PickInstallerAsync(this);
            var localResult = await workflow.InstallLocalFileAsync(picked!, null, AddLog, CancellationToken.None, unicodeRoot);
            bool localOk = localResult.Success && File.Exists(localMsi) &&
                           JoinCalls(env.Calls) == "pick,verify:Локальный Тест café.msi,install" &&
                           workflow.LastTempRoot is not null && !Directory.Exists(workflow.LastTempRoot);
            string localExe = Path.Combine(unicodeRoot, "iTunes Тест café.exe");
            await File.WriteAllBytesAsync(localExe, new byte[] { 4, 5, 6 });
            env = new MockAmdsEnvironment();
            workflow = new AmdsWorkflow(env);
            var localExeResult = await workflow.InstallLocalFileAsync(localExe, null, AddLog, CancellationToken.None, unicodeRoot);
            bool localExeOk = localExeResult.Success && File.Exists(localExe) &&
                              JoinCalls(env.Calls) == "verify:iTunes Тест café.exe,extract,verify:AppleMobileDeviceSupport64.msi,install";

            // 8. Windows argument quoting with spaces and non-ASCII.
            string msiPath = "C:\\Users\\Тест café\\Temp Path\\AppleMobileDeviceSupport64.msi";
            string logPath = "C:\\Users\\Тест café\\Temp Path\\msiexec.log";
            string args = WindowsAmdsEnvironment.BuildMsiArguments(msiPath, logPath);
            string expectedArgs = "/i \"" + msiPath + "\" /qn /norestart /l*v \"" + logPath + "\"";
            bool quotingOk = args == expectedArgs &&
                             WindowsAmdsEnvironment.QuoteArgument("a b\\").EndsWith("a b\\\\\"", StringComparison.Ordinal);
            bool publisherOk =
                WindowsAmdsEnvironment.IsApplePublisherSubject("CN=Apple Inc., OU=Apple PKI, O=Apple Inc., C=US") &&
                WindowsAmdsEnvironment.IsApplePublisherSubject("CN=\"Apple Inc.\", O=Apple Inc.") &&
                !WindowsAmdsEnvironment.IsApplePublisherSubject("CN=Apple Inc. Other, O=Apple Inc.") &&
                !WindowsAmdsEnvironment.IsApplePublisherSubject("CN=Apple Inc., O=Apple Inc. Other") &&
                !WindowsAmdsEnvironment.IsApplePublisherSubject("O=Apple Inc.");
            env = new MockAmdsEnvironment { ExtractCanceled = true };
            workflow = new AmdsWorkflow(env);
            var extractCancelled = await workflow.InstallFromDownloadAsync(null, AddLog, CancellationToken.None, unicodeRoot);
            bool extractCancelOk = !extractCancelled.Success &&
                                   extractCancelled.ErrorCode == AmdsCodes.OperationCancelled &&
                                   workflow.LastTempRoot is not null && !Directory.Exists(workflow.LastTempRoot);

            Console.WriteLine($"SELFTEST amds cases bad_exe={badExeOk} bad_msi={badMsiOk} cancel={cancelledOk} download_timeout={downloadTimeoutOk} header_timeout={headerTimeoutOk} read_timeout={readTimeoutOk} timeout_cancel={timeoutCancelOk} extract_cancel={extractCancelOk} uac={uacOk} reboot={rebootOk} failed={failedOk} install_timeout={installTimeoutOk} install_cancel={installCancelOk} missing_msi={missingMsiOk} arm64_mock={arm64Ok} local={localOk}/{localExeOk} quoting={quotingOk} publisher={publisherOk}");
            ok &= happyOk && badExeOk && badMsiOk && cancelledOk && downloadTimeoutOk && headerTimeoutOk &&
                  readTimeoutOk && timeoutCancelOk && extractCancelOk && uacOk && rebootOk && failedOk &&
                  installTimeoutOk && installCancelOk && missingMsiOk && arm64Ok && localOk && localExeOk &&
                  quotingOk && publisherOk;

            // 9. UI: mock probe, no automatic UAC/network/modal on startup, localized dialog, language switch while busy.
            var uiMock = new MockAmdsEnvironment
            {
                ProbeResult = new AmdsProbeResult { Status = AmdsCodes.Missing, ServiceInstalled = false, ServiceRunning = false },
                DownloadDelayMs = 700,
                InstallExitCode = 0
            };
            _amdsEnv = uiMock;
            _amdsWorkflow = new AmdsWorkflow(uiMock);
            _amdsProbe = null;
            _amdsResultCode = "";
            _amdsOverlay.IsVisible = false;
            await ProbeAmdsAsync(0);
            bool quietStart = !_amdsBusy && _amdsCts is null && !_amdsOverlay.IsVisible &&
                              JoinCalls(uiMock.Calls) == "probe" && _amdsHelpButton.IsVisible;
            OnAmdsHelpClick(null!, null!);
            await WaitUi(30);
            bool dialogShown = _amdsOverlay.IsVisible &&
                               _amdsStatusText.Text == Localizer.T("amds.status.missing") &&
                               _amdsSourceUrl.Text == "https://www.apple.com/itunes/download/win64" &&
                               AmdsButtonLabel(_amdsAutoButton) == Localizer.T("amds.option.auto");
            string originalLanguage = _language;
            uiMock.ProbeResult = new AmdsProbeResult { Status = AmdsCodes.Ready, ServiceInstalled = true, ServiceRunning = true };
            var operation = RunAmdsOperationAsync(download: true, path: null);
            await Task.Delay(80);
            bool busyBefore = _amdsBusy;
            string busyLang = originalLanguage == "en" ? "ru" : "en";
            await ChangeLanguageAsync(busyLang, persist: true);
            await Task.Delay(80);
            bool languageSwitchedWhileBusy = _amdsBusy && busyBefore && Localizer.Language == busyLang &&
                _amdsStatusText.Text == Localizer.T("amds.phase.downloading") &&
                AmdsButtonLabel(_amdsAutoButton) == Localizer.T("amds.option.auto") &&
                AmdsButtonLabel(_amdsCancelButton) == Localizer.T("amds.cancel");
            await operation;
            bool operationDone = !_amdsBusy && _amdsLastSuccess &&
                                 _amdsResultText.Text == Localizer.T("amds.result.ok") &&
                                 JoinCalls(uiMock.Calls) == "probe,download,verify:iTunes64Setup.exe,extract,verify:AppleMobileDeviceSupport64.msi,install,probe";
            // Ready-no-device hint and ready state hide the non-blocking help button.
            uiMock.ProbeResult = new AmdsProbeResult { Status = AmdsCodes.ReadyNoDevice, ServiceInstalled = true, ServiceRunning = true };
            await ProbeAmdsAsync(0);
            bool hintOk = _amdsHelpButton.IsVisible && _amdsHintText.Text == Localizer.T("amds.hint.ready_no_device") &&
                          _amdsStatusText.Text == Localizer.T("amds.status.ready_no_device");
            uiMock.ProbeResult = new AmdsProbeResult { Status = AmdsCodes.Ready, ServiceInstalled = true, ServiceRunning = true };
            await ProbeAmdsAsync(1);
            bool readyOk = !_amdsHelpButton.IsVisible && _amdsStatusText.Text == Localizer.T("amds.status.ready") &&
                           _amdsResultText.Text == Localizer.T("amds.result.ok");
            OnAmdsCloseClick(null!, null!);
            await ChangeLanguageAsync(originalLanguage, persist: false);
            await WaitForJournalDrainAsync(3000);
            await WaitUi(40);
            string amdsPrefix = Localizer.T("amds.log.prefix").Split('{')[0];
            string msiexecPrefix = Localizer.T("amds.log.msiexec_exit").Split('{')[0];
            bool amdsLogRetranslated = _journal.Any(e =>
                e.Text.StartsWith(amdsPrefix, StringComparison.Ordinal) &&
                e.Text.Contains(msiexecPrefix, StringComparison.Ordinal));

            // 10. Round-2 regressions: strict marker regex, live PID protection, corrupted marker, bounded log tail.
            string markerBase = Path.Combine(unicodeRoot, "amds-marker-test");
            Directory.CreateDirectory(markerBase);
            string badNameDir = Path.Combine(markerBase, "CarrierSelector-AMDS-not-a-guid");
            Directory.CreateDirectory(badNameDir);
            string badNameMarker = badNameDir + ".cleanup.pending";
            await File.WriteAllTextAsync(badNameMarker, "{\"Pid\":999999,\"TargetName\":\"CarrierSelector-AMDS-not-a-guid\"}");
            bool badNameRejected = !AmdsWorkflow.TryRecoverDeferredMarker(badNameMarker, markerBase) &&
                                   Directory.Exists(badNameDir) && File.Exists(badNameMarker);

            string liveGuid = Guid.NewGuid().ToString("N");
            string liveDir = Path.Combine(markerBase, "CarrierSelector-AMDS-" + liveGuid);
            Directory.CreateDirectory(liveDir);
            string liveMarker = liveDir + ".cleanup.pending";
            using (var selfProc = System.Diagnostics.Process.GetCurrentProcess())
            {
                long startTicks = selfProc.StartTime.ToUniversalTime().Ticks;
                await File.WriteAllTextAsync(liveMarker,
                    $"{{\"Pid\":{selfProc.Id},\"StartTicksUtc\":{startTicks},\"TargetName\":\"CarrierSelector-AMDS-{liveGuid}\"}}");
            }
            bool livePidProtected = !AmdsWorkflow.TryRecoverDeferredMarker(liveMarker, markerBase) &&
                                    Directory.Exists(liveDir) && File.Exists(liveMarker);

            string corruptGuid = Guid.NewGuid().ToString("N");
            string corruptDir = Path.Combine(markerBase, "CarrierSelector-AMDS-" + corruptGuid);
            Directory.CreateDirectory(corruptDir);
            string corruptMarker = corruptDir + ".cleanup.pending";
            await File.WriteAllTextAsync(corruptMarker, "{corrupt json");
            bool corruptRejected = !AmdsWorkflow.TryRecoverDeferredMarker(corruptMarker, markerBase) &&
                                   Directory.Exists(corruptDir) && File.Exists(corruptMarker);

            string bigLogPath = Path.Combine(markerBase, "big-msiexec.log");
            string headMarker = "HEAD_MARKER_SHOULD_NOT_APPEAR\n";
            string tailMarker = "TAIL_MARKER_PRESENT_999\n";
            await using (var fs = new FileStream(bigLogPath, FileMode.Create, FileAccess.Write, FileShare.None))
            {
                byte[] headBytes = System.Text.Encoding.UTF8.GetBytes(headMarker);
                await fs.WriteAsync(headBytes);
                byte[] filler = System.Text.Encoding.UTF8.GetBytes(new string('A', 4096));
                for (int i = 0; i < 270; i++) await fs.WriteAsync(filler);
                byte[] tailBytes = System.Text.Encoding.UTF8.GetBytes(tailMarker);
                await fs.WriteAsync(tailBytes);
            }
            string tail = AmdsWorkflow.ReadLogTail(bigLogPath);
            bool boundedTailOk = tail.Length > 0 && tail.Length <= 4000 &&
                                 tail.Contains("TAIL_MARKER_PRESENT_999", StringComparison.Ordinal) &&
                                 !tail.Contains("HEAD_MARKER_SHOULD_NOT_APPEAR", StringComparison.Ordinal);

            // 11. Busy RU -> EN -> RU saved log retranslation is reversible and leaves no Cyrillic in EN.
            string prevSaved = _savedLogText;
            string prevRawSaved = _rawSavedLogText;
            string prevLangSaved = _language;
            int prevGenSaved = _languageGeneration;
            bool savedLogBusyOk = true;
            try
            {
                async Task SyncAmdsLangAsync(string lang)
                {
                    _language = lang;
                    Localizer.SetLanguage(lang);
                    if (_adapter is null) return;
                    if (_adapter.HasActiveReader)
                        await _adapter.CallBackgroundAsync<LanguageStateDto>("set_language", new { language = lang });
                    else
                        await _adapter.CallAsync<LanguageStateDto>("set_language", new { language = lang });
                }
                const string originalRuSaved = "12:00:00 Каталог получен: 100 пакетов";
                _savedLogText = originalRuSaved;
                _rawSavedLogText = originalRuSaved;
                await SyncAmdsLangAsync("en");
                await RetranslateSavedLogWhileBusyAsync(_languageGeneration);
                bool enClean = !ContainsCyrillic(_savedLogText) &&
                    !_savedLogText.Contains("Message details are unavailable in English", StringComparison.Ordinal) &&
                    _savedLogText.Contains("Catalog loaded: 100 bundles", StringComparison.Ordinal) &&
                    _rawSavedLogText == originalRuSaved;
                await SyncAmdsLangAsync("ru");
                await RetranslateSavedLogWhileBusyAsync(_languageGeneration);
                bool ruRestored = _savedLogText == originalRuSaved && _rawSavedLogText == originalRuSaved;
                savedLogBusyOk = enClean && ruRestored;
            }
            finally
            {
                _savedLogText = prevSaved;
                _rawSavedLogText = prevRawSaved;
                _language = prevLangSaved;
                Localizer.SetLanguage(prevLangSaved);
                _languageGeneration = prevGenSaved;
                if (_adapter is not null)
                {
                    if (_adapter.HasActiveReader)
                        await _adapter.CallBackgroundAsync<LanguageStateDto>("set_language", new { language = prevLangSaved });
                    else
                        await _adapter.CallAsync<LanguageStateDto>("set_language", new { language = prevLangSaved });
                }
            }

            Console.WriteLine($"SELFTEST amds ui quiet={quietStart} dialog={dialogShown} lang_busy={languageSwitchedWhileBusy} done={operationDone} hint={hintOk} ready={readyOk} log_retranslated={amdsLogRetranslated} marker_bad={badNameRejected} marker_live={livePidProtected} marker_corrupt={corruptRejected} tail_bounded={boundedTailOk} saved_busy_en={savedLogBusyOk}");
            ok &= quietStart && dialogShown && languageSwitchedWhileBusy && operationDone && hintOk && readyOk && amdsLogRetranslated &&
                  badNameRejected && livePidProtected && corruptRejected && boundedTailOk && savedLogBusyOk;
            return ok;
        }
        catch (Exception ex)
        {
            Console.WriteLine("SELFTEST amds exception: " + ex);
            return false;
        }
        finally
        {
            try { Directory.Delete(unicodeRoot, true); } catch (Exception) { }
        }
    }

    private async Task<bool> RunFilterLayoutSelfTestAsync()
    {
        try
        {
            bool ok = true;
            MinWidth = 1024;
            Width = 1380; Height = 840;
            await WaitUi(350);
            ok &= FilterLayoutGeometryMatches(narrow: false, "1380x840");
            Width = 1024; Height = 640;
            await WaitUi(350);
            ok &= FilterLayoutGeometryMatches(narrow: true, "1024x640");
            Width = 1600; Height = 1000;
            await WaitUi(350);
            ok &= FilterLayoutGeometryMatches(narrow: false, "1600x1000");
            var oldMin = MinWidth;
            MinWidth = 0;
            Width = 850; Height = 640;
            await WaitUi(350);
            ok &= FilterLayoutGeometryMatches(narrow: true, "narrow-850x640");
            MinWidth = oldMin;
            Width = 1380; Height = 840;
            await WaitUi(300);
            return ok;
        }
        catch (Exception ex)
        {
            Console.WriteLine("SELFTEST layout exception: " + ex.Message);
            return false;
        }
    }

    private bool FilterLayoutGeometryMatches(bool narrow, string label)
    {
        Point Pos(Control c) => c.TranslatePoint(new Point(0, 0), this) ?? new Point(0, 0);
        Point row = Pos(_filtersRow);
        Point titlePos = Pos(_packagesTitle);
        Point scrollPos = Pos(_packagesScroll);
        bool belowTitle = row.Y >= titlePos.Y + _packagesTitle.Bounds.Height - 1;
        bool filtersInViewport = row.Y + _filtersRow.Bounds.Height <=
                                 scrollPos.Y + _packagesScroll.Bounds.Height + 1;
        bool supportedWidth = Bounds.Width >= 1024 - 1;
        double rowWidth = _filtersRow.Bounds.Width;
        var b = Pos(_modeAll); double bw = _modeAll.Bounds.Width;
        var c = Pos(_slotSim1); double cw = _slotSim1.Bounds.Width;
        var d = Pos(_slotSim2); double dw = _slotSim2.Bounds.Width;
        if (!_modeRecommended.IsVisible)
        {
            bool equal = narrow
                ? Math.Abs(cw - dw) <= 1 && cw > 20 && Math.Abs(bw - (2 * cw + 4)) <= 2
                : Math.Abs(bw - cw) <= 1 && Math.Abs(bw - dw) <= 1 && bw > 20;
            bool edges = Math.Abs(b.X - row.X) <= 1 && Math.Abs((d.X + dw) - (row.X + rowWidth)) <= 1;
            bool normal = !narrow && _filtersRow.ColumnDefinitions.Count == 5 &&
                          _filtersRow.RowDefinitions.Count == 1 &&
                          Grid.GetRow(_modeAll) == 0 && Grid.GetColumn(_modeAll) == 0 &&
                          Grid.GetColumn(_slotSim1) == 2 && Grid.GetColumn(_slotSim2) == 4 &&
                          Math.Abs((c.X - (b.X + bw)) - 4) <= 1 &&
                          Math.Abs((d.X - (c.X + cw)) - 4) <= 1;
            bool compact = narrow && _filtersRow.ColumnDefinitions.Count == 3 &&
                           _filtersRow.RowDefinitions.Count == 3 &&
                           Grid.GetRow(_modeAll) == 0 && Grid.GetColumnSpan(_modeAll) == 3 &&
                           Grid.GetRow(_slotSim1) == 2 && Grid.GetRow(_slotSim2) == 2 &&
                           Grid.GetColumn(_slotSim1) == 0 && Grid.GetColumn(_slotSim2) == 2 &&
                           Math.Abs((d.X - (c.X + cw)) - 4) <= 1 &&
                           c.Y >= b.Y + _modeAll.Bounds.Height;
            bool result3 = equal && edges && (narrow ? compact : normal) &&
                           belowTitle && (!supportedWidth || filtersInViewport);
            Console.WriteLine($"SELFTEST layout {label} narrow={narrow} recommended=false ok={result3} " +
                              $"below_title={belowTitle} in_viewport={filtersInViewport} " +
                              $"row={row.X:0.0}..{row.X + rowWidth:0.0} b={bw:0.0} c={cw:0.0} d={dw:0.0}");
            return result3;
        }
        var a = Pos(_modeRecommended); double aw = _modeRecommended.Bounds.Width;
        bool equal4 = Math.Abs(aw - bw) <= 1 && Math.Abs(aw - cw) <= 1 && Math.Abs(aw - dw) <= 1 &&
                     aw > 20;
        bool edges4 = Math.Abs(a.X - row.X) <= 1 && Math.Abs((d.X + dw) - (row.X + rowWidth)) <= 1;
        bool normal4 = !narrow && _filtersRow.ColumnDefinitions.Count == 7 &&
                      _filtersRow.RowDefinitions.Count == 1 &&
                      Grid.GetRow(_slotSim1) == 0 &&
                      Math.Abs((b.X - (a.X + aw)) - 4) <= 1 &&
                      Math.Abs((c.X - (b.X + bw)) - 12) <= 1 &&
                      Math.Abs((d.X - (c.X + cw)) - 4) <= 1;
        bool compact4 = narrow && _filtersRow.ColumnDefinitions.Count == 3 &&
                       _filtersRow.RowDefinitions.Count == 3 &&
                       Grid.GetRow(_modeRecommended) == 0 && Grid.GetRow(_modeAll) == 0 &&
                       Grid.GetRow(_slotSim1) == 2 && Grid.GetRow(_slotSim2) == 2 &&
                       Math.Abs((b.X - (a.X + aw)) - 4) <= 1 &&
                       Math.Abs((d.X - (c.X + cw)) - 4) <= 1 &&
                       Math.Abs(c.Y - (a.Y + _modeRecommended.Bounds.Height + 4)) <= 1;
        bool result = equal4 && edges4 && (narrow ? compact4 : normal4) &&
                      belowTitle && (!supportedWidth || filtersInViewport);
        Console.WriteLine($"SELFTEST layout {label} narrow={narrow} ok={result} " +
                          $"below_title={belowTitle} in_viewport={filtersInViewport} row={row.X:0.0}..{row.X + rowWidth:0.0} " +
                          $"a={aw:0.0} b={bw:0.0} c={cw:0.0} d={dw:0.0} " +
                          $"gaps={b.X - (a.X + aw):0.0}/{(c.Y > a.Y ? c.X - (b.X + bw) : c.X - (b.X + bw)):0.0}/{(narrow ? d.X - (c.X + cw) : d.X - (c.X + cw)):0.0}");
        return result;
    }

    private async Task<bool> WaitForConfirmAsync(int timeoutMs = 4000)
    {
        for (int i = 0; i < timeoutMs / 10 && _pendingConfirm is null; i++) await Task.Delay(10);
        return _pendingConfirm is not null && _confirmOverlay.IsVisible;
    }

    private async Task<bool> WaitNotBusyAsync(int timeoutMs = 8000)
    {
        // A local confirmation continuation may not have set _busy yet.
        for (int i = 0; i < 30 && !_busy && _pendingConfirm is null && _confirmTcs is null; i++) await Task.Delay(10);
        for (int i = 0; i < timeoutMs / 10 && _busy; i++) await Task.Delay(10);
        await WaitUi(30);
        return !_busy;
    }

    private async Task<bool> RunFeatureTestAsync()
    {
        try
        {
            bool ok = true;
            // ---- Reset flow: reject, then confirm ----
            ShowPage("Сброс привязок");
            await WaitUi(40);
            if (_view is null || !_view.Lines.TryGetValue(SlotOne, out var line) || line is null ||
                line.Profile != "Vodafone_ro")
            {
                Console.WriteLine("SELFTEST reset precondition failed");
                return false;
            }
            if (!_resetSelected["kOne"]) ToggleResetSlot("kOne");
            UpdateControls();
            OnResetSubmitClick(null!, null!);
            bool resetConfirm = await WaitForConfirmAsync();
            bool resetTitle = resetConfirm && _confirmTitle.Text == Localizer.T("confirm.action.RESET.title");
            if (resetConfirm) CompleteConfirm(false);
            bool resetRejectDone = await WaitNotBusyAsync();
            bool resetRejected = resetRejectDone && _lastOutcome?.Status == "cancelled" &&
                                 _view?.Lines[SlotOne].Profile == "Vodafone_ro";
            if (!_resetSelected["kOne"]) ToggleResetSlot("kOne");
            UpdateControls();
            OnResetSubmitClick(null!, null!);
            bool resetConfirm2 = await WaitForConfirmAsync();
            if (resetConfirm2) CompleteConfirm(true);
            bool resetDone = await WaitNotBusyAsync();
            bool resetVerified = resetDone && _lastOutcome?.Status == "verified" &&
                                 _view is not null && _view.Lines[SlotOne].Profile == "MTS_ru" &&
                                 !_resetSelected["kOne"];
            Console.WriteLine($"SELFTEST reset confirm={resetConfirm} title={resetTitle} rejected={resetRejected} verified={resetVerified} outcome={_lastOutcome?.Status} profile={_view?.Lines.GetValueOrDefault(SlotOne)?.Profile}");
            ok &= resetConfirm && resetTitle && resetRejected && resetVerified;

            // Russian operator warnings belong to the Russian localization and must be visible there.
            string warnLang = _language;
            if (_language != "ru")
            {
                await ChangeLanguageAsync("ru", persist: false);
                await WaitUi(50);
            }
            ShowPage("Пакеты");
            await WaitUi(30);
            _filterMode = "Все пакеты";
            _filterSlot = SlotOne;
            RenderRows();
            await WaitUi(40);
            var warnItems = (_rowsList.ItemsSource as IEnumerable<RowItem>)?.ToList() ?? new();
            var warnRow = warnItems.FirstOrDefault(r => r.Row.Identifier == "MTN_cy" && r.Row.Version == "72.0");
            bool warningShown = false;
            if (warnRow is not null)
            {
                _rowsList.SelectedItem = warnRow;
                OnRowSelectionChanged(_rowsList, null!);
                await WaitUi(20);
                OnAssignClick(null!, null!);
                await WaitUi(20);
                OnBindClick(null!, null!);
                bool warnConfirm = await WaitForConfirmAsync();
                warningShown = warnConfirm && _confirmCardsHost.Children.OfType<TextBlock>()
                    .Any(t => t.Text is not null && t.Text.Contains("Wi-Fi", StringComparison.Ordinal) &&
                              t.Text.Contains("⚠", StringComparison.Ordinal));
                if (warnConfirm) CompleteConfirm(false);
                await WaitNotBusyAsync();
            }
            if (warnLang != _language)
            {
                await ChangeLanguageAsync(warnLang, persist: false);
                await WaitUi(40);
            }
            var sampleSummary = new ConfirmInfo
            {
                Summary = "SIM 1: обратный пакет MTS_ru 73.0 подготовлен.\n" +
                          "SIM 1: точного исходного пакета MTS_ru 73.1 нет; для безопасного отката подготовлен MTS_ru 73.0.\n\n" +
                          "План:\nSIM 1 → Vodafone_ro 73.0"
            };
            var extracted = ExtractBindSummaryLines(sampleSummary);
            bool fallbackWarningShown = extracted.Any(l => l.Contains("точного исходного пакета", StringComparison.Ordinal)) &&
                                        extracted.All(l => l != "План:" && !l.StartsWith("SIM 1 →", StringComparison.Ordinal));
            Console.WriteLine($"SELFTEST warning shown={warningShown} fallback={fallbackWarningShown}");
            ok &= warningShown && fallbackWarningShown;

            // ---- Download flow: list, cache check, confirm, download, cancel ----
            ShowPage("Загрузка пакетов");
            await WaitUi(40);
            OnDownloadCurrentClick(null!, null!);
            await WaitUi(40);
            OnDownloadListClick(null!, null!);
            bool listDone = await WaitNotBusyAsync();
            bool listOk = listDone && _firmwareMap.Count >= 2 &&
                          _downloadFirmware.ItemsSource is IEnumerable<string> fwItems &&
                          fwItems.Contains("27.2.1 (24B156)") && fwItems.Contains("27.2 (24B100)");
            _updatingDownload = true;
            try { _downloadFirmware.SelectedItem = "27.2.1 (24B156)"; }
            finally { _updatingDownload = false; }
            ResetDownloadTarget();
            UpdateControls();
            OnDownloadCheckCacheClick(null!, null!);
            bool checkDone = await WaitNotBusyAsync();
            bool checkOk = checkDone && _downloadCountTotal.Text == "1" &&
                           _downloadCountCached.Text == "0" && _downloadCountMissing.Text == "1" &&
                           _downloadCountErrors.Text == "0";
            var viewBeforeDownload = _view;
            OnDownloadClick(null!, null!);
            bool dlConfirm = await WaitForConfirmAsync();
            bool dlTitle = dlConfirm && _confirmTitle.Text == Localizer.T("download.confirm_title");
            bool dlSwitch = false;
            if (dlConfirm)
            {
                string dlLangBefore = _language;
                string dlLangOther = dlLangBefore == "en" ? "ru" : "en";
                await ChangeLanguageAsync(dlLangOther, persist: false);
                await WaitUi(30);
                string dlExpected = _downloadConfirmTarget is null ? "" :
                    Localizer.F("download.confirm_summary", ("target", TargetLabel(_downloadConfirmTarget)));
                string dlCardText = string.Join("\n", _confirmCardsHost.Children.OfType<TextBlock>().Select(t => t.Text ?? ""));
                dlSwitch = _confirmTitle.Text == Localizer.T("download.confirm_title") &&
                    _confirmCardsHost.Children.OfType<TextBlock>().Any(t => t.Text == dlExpected) &&
                    (_language != "en" || !ExtractBindHasCyr(dlCardText));
                await ChangeLanguageAsync(dlLangBefore, persist: false);
                await WaitUi(30);
                dlSwitch &= _confirmTitle.Text == Localizer.T("download.confirm_title");
            }
            if (dlConfirm) CompleteConfirm(true);
            bool dlDone = await WaitNotBusyAsync(12000);
            bool dlViewUpdated = _view is not null && !ReferenceEquals(_view, viewBeforeDownload) &&
                                 _view.Rows.Count > 0 && _view.Lines.Count > 0;
            bool dlOk = dlDone && _lastOutcome?.Status == "verified" && dlViewUpdated &&
                        _downloadCountCached.Text == "1" && _downloadCountMissing.Text == "0" &&
                        _downloadProgressLabel.Text != Localizer.T("download.not_started") &&
                        _downloadProgressLabel.Text!.Length > 0;
            Console.WriteLine($"SELFTEST download list={listOk} check={checkOk} confirm={dlConfirm} title={dlTitle} lang_switch={dlSwitch} done={dlOk} view={dlViewUpdated} outcome={_lastOutcome?.Status} progress={_downloadProgressLabel.Text}");

            bool cachedSourceOk = false;
            int cachedSourceCount = 0;
            await SetExpertModeAsync(true, persist: false);
            await WaitUi(80);
            _filterMode = "Все пакеты";
            RenderRows();
            UpdateChoiceButtons();
            await WaitUi(40);
            var cachedSourceRows = _view?.Rows.Where(r => r.Cached).ToList() ?? new List<RowDto>();
            cachedSourceCount = cachedSourceRows.Count;
            if (cachedSourceCount > 0)
            {
                cachedSourceOk = cachedSourceRows.All(r =>
                    !string.IsNullOrEmpty(r.SourceIos) &&
                    r.Source.Contains("iOS " + r.SourceIos, StringComparison.Ordinal) &&
                    r.SourceShort.Contains("iOS " + r.SourceIos, StringComparison.Ordinal) &&
                    r.Notes.TryGetValue(SlotOne, out var cachedNote) &&
                    cachedNote.StartsWith(Localizer.T("backend.source_colon_prefix"), StringComparison.Ordinal) &&
                    cachedNote.Contains("iOS " + r.SourceIos, StringComparison.Ordinal) &&
                    ContainsOnce(cachedNote, "iOS " + r.SourceIos));
                var firstCached = cachedSourceRows.FirstOrDefault(r => !string.IsNullOrEmpty(r.SourceIos));
                if (cachedSourceOk && firstCached is not null)
                {
                    var cachedItem = (_rowsList.ItemsSource as IEnumerable<RowItem>)?.FirstOrDefault(i =>
                        i.Row.Choice.Path == firstCached.Choice.Path);
                    if (cachedItem is not null)
                    {
                        _rowsList.SelectedItem = cachedItem;
                        OnRowSelectionChanged(_rowsList, null!);
                        await WaitUi(20);
                        cachedSourceOk = cachedItem.DisplayIdentifier.Contains("iOS " + firstCached.SourceIos, StringComparison.Ordinal) &&
                            _rowNote.Text!.Contains(Localizer.T("backend.source_prefix"), StringComparison.Ordinal) &&
                            _rowNote.Text!.Contains("iOS " + firstCached.SourceIos, StringComparison.Ordinal);
                    }
                    else cachedSourceOk = false;
                }
            }
            await SetExpertModeAsync(false, persist: false);
            await WaitUi(80);
            Console.WriteLine($"SELFTEST cached source={cachedSourceOk} count={cachedSourceCount}");
            ok &= cachedSourceOk;

            // Cancel after the current package using the cooperative stop path.
            OnDownloadClick(null!, null!);
            bool cancelConfirm = await WaitForConfirmAsync();
            if (cancelConfirm) CompleteConfirm(true);
            for (int i = 0; i < 200 && !_downloadInProgress; i++) await Task.Delay(10);
            OnDownloadCancelClick(null!, null!);
            bool cancelDone = await WaitNotBusyAsync(8000);
            bool cancelOk = cancelDone && _lastOutcome?.Status == "cancelled" &&
                            _downloadProgressLabel.Text != Localizer.T("download.not_started") &&
                            _lastOutcome.Message.Length > 0;
            Console.WriteLine($"SELFTEST download cancel confirm={cancelConfirm} ok={cancelOk} outcome={_lastOutcome?.Status} progress={_downloadProgressLabel.Text}");
            ok &= listOk && checkOk && dlConfirm && dlTitle && dlSwitch && dlOk && cancelConfirm && cancelOk;

            // ---- Cache flow: inventory, delete reject/confirm, clear reject/confirm ----
            ShowPage("Управление кешем");
            for (int i = 0; i < 200 && (_cacheRows.Count == 0 || _busy); i++) await Task.Delay(10);
            await WaitUi(40);
            bool cacheInventory = _cacheRows.Count == 1 && _cacheRows[0].Product == "iPhone16,1" &&
                                  _cacheRows[0].Hardware == "D83AP" && _cacheRows[0].Build == "24B156" &&
                                  _cacheRows[0].Row.Ios == "27.2.1" && _cacheRows[0].Row.Count == 1 &&
                                  _cacheRows[0].Row.Total == 1 && _cacheRows[0].Row.Matched == 1;
            _cacheList.SelectedIndex = 0;
            _selectedCacheRow = _cacheList.SelectedItem as CacheRowItem;
            UpdateCacheTip();
            UpdateControls();
            bool deleteEnabled = _cacheDeleteButton.IsEnabled;
            OnCacheDeleteClick(null!, null!);
            bool delConfirm = await WaitForConfirmAsync();
            bool delTitle = delConfirm && _confirmTitle.Text == Localizer.T("confirm.action.DELETE_CACHE.title");
            if (delConfirm) CompleteConfirm(false);
            bool delRejectDone = await WaitNotBusyAsync();
            bool delRejected = delRejectDone && _lastOutcome?.Status == "cancelled" && _cacheRows.Count == 1;
            OnCacheDeleteClick(null!, null!);
            bool delConfirm2 = await WaitForConfirmAsync();
            if (delConfirm2) CompleteConfirm(true);
            bool delDone = await WaitNotBusyAsync();
            bool deleted = delDone && _lastOutcome?.Status == "verified" && _cacheRows.Count == 0 &&
                           _cacheInventorySummary.Text == Localizer.T("cache.empty_summary");
            OnCacheClearClick(null!, null!);
            bool clearConfirm = await WaitForConfirmAsync();
            bool clearTitle = clearConfirm && _confirmTitle.Text == Localizer.T("confirm.action.CLEAR.title");
            if (clearConfirm) CompleteConfirm(false);
            bool clearRejectDone = await WaitNotBusyAsync();
            bool clearRejected = clearRejectDone && _lastOutcome?.Status == "cancelled";
            OnCacheClearClick(null!, null!);
            bool clearConfirm2 = await WaitForConfirmAsync();
            if (clearConfirm2) CompleteConfirm(true);
            bool clearDone = await WaitNotBusyAsync();
            bool cleared = clearDone && _lastOutcome?.Status == "verified";
            Console.WriteLine($"SELFTEST cache inventory={cacheInventory} deleteEnabled={deleteEnabled} delTitle={delTitle} delRejected={delRejected} deleted={deleted} clearTitle={clearTitle} clearRejected={clearRejected} cleared={cleared}");
            ok &= cacheInventory && deleteEnabled && delConfirm && delTitle && delRejected &&
                  delConfirm2 && deleted && clearConfirm && clearTitle && clearRejected && clearConfirm2 && cleared;
            bool cacheVirtualized = false;
            try
            {
                for (int i = 0; i < 100; i++)
                    _cacheRows.Add(new CacheRowItem
                    {
                        Row = new CacheInventoryRowDto
                        {
                            Product = "iPhone16,1", Hardware = "D83AP", Build = "24B156",
                            Ios = "27.2.1", Count = 1, Total = 1, Matched = 1,
                            Note = "Тестовая строка " + i.ToString(CultureInfo.InvariantCulture)
                        }
                    });
                await WaitUi(150);
                int realized = _cacheList.GetVisualDescendants().OfType<ListBoxItem>().Count();
                cacheVirtualized = _cacheList.Bounds.Height > 0 && _cacheList.Bounds.Height < 560 &&
                                   realized > 0 && realized < 80;
                Console.WriteLine($"SELFTEST cache viewport height={_cacheList.Bounds.Height:0.0} realized={realized}");
                _cacheList.SelectedItem = null;
                _selectedCacheRow = null;
                _cacheRows.Clear();
                UpdateCacheTip();
                UpdateControls();
            }
            catch (Exception ex) { Console.WriteLine("SELFTEST cache viewport exception: " + ex.Message); }
            ok &= cacheVirtualized;

            // ---- Saved journal ----
            ShowPage("Журнал операций");
            await WaitUi(50);
            OnJournalSavedClick(null!, null!);
            bool logDone = await WaitNotBusyAsync();
            bool savedLogOk = logDone && !string.IsNullOrEmpty(_savedLogText) &&
                              _journalPageText.Text!.Contains(Localizer.T("journal.current_session_header"), StringComparison.Ordinal) &&
                              _journalPageText.Text!.Contains(Localizer.T("common.device_details").Split('{')[0].Trim(), StringComparison.Ordinal);
            Console.WriteLine($"SELFTEST journal saved={savedLogOk} prefix={(string.IsNullOrEmpty(_savedLogText) ? "EMPTY" : "ok")}");
            ok &= savedLogOk;
            ShowPage("Пакеты");
            _filterMode = _language == "ru" ? "Рекомендации" : "Все пакеты";
            _filterSlot = SlotOne;
            RenderRows();
            UpdateChoiceButtons();
            await WaitUi(30);
            return ok;
        }
        catch (Exception ex)
        {
            Console.WriteLine("SELFTEST features exception: " + ex);
            return false;
        }
    }

    private async Task<bool> RunClientResilienceTestAsync()
    {
        string hangDir = Path.Combine(Path.GetTempPath(), $"cs-av-client-hang-{Environment.ProcessId}-{DateTime.UtcNow.Ticks}");
        string cancelDir = Path.Combine(Path.GetTempPath(), $"cs-av-client-cancel-{Environment.ProcessId}-{DateTime.UtcNow.Ticks}");
        try
        {
            Directory.CreateDirectory(hangDir);
            Directory.CreateDirectory(cancelDir);
            bool timeoutOk = false;
            var hangClient = new AdapterClient(_engineRoot, hangDir, true, new[] { "--test-hang-once" },
                _ => { }, TimeSpan.FromSeconds(4));
            try
            {
                bool timeoutKeyOk = false;
                try { await hangClient.CallAsync<HelloDto>("hello", new { }); }
                catch (AdapterException ex)
                {
                    timeoutOk = ex.Code == "timeout";
                    timeoutKeyOk = ex.ErrorCode == "core_timeout" && Localizer.HasKey("adapter.error." + ex.ErrorCode);
                }
                bool markerWritten = File.Exists(Path.Combine(hangDir, "test-hang-once.done"));
                var recoveredHello = await hangClient.CallAsync<HelloDto>("hello", new { });
                bool recovered = recoveredHello is not null && recoveredHello.AppVersion == "7.1.1";
                bool writeKeysOk = new[]
                {
                    "adapter.error.write_interrupted_unknown", "adapter.error.write_timeout_unknown",
                    "adapter.error.write_connection_unknown", "adapter.error.core_timeout",
                    "adapter.error.core_runtime"
                }.All(key => Localizer.HasKey(key));
                Console.WriteLine($"SELFTEST client hang timeout={timeoutOk} timeout_key={timeoutKeyOk} marker={markerWritten} recovered={recovered} write_keys={writeKeysOk}");
                await hangClient.DisposeAsync();
                bool cancelOk = false;
                bool syncOk = false;
                var cancelClient = new AdapterClient(_engineRoot, cancelDir, true,
                    new[] { "--test-delay-ms", "500" }, _ => { }, TimeSpan.FromSeconds(10));
                try
                {
                    await cancelClient.CallAsync<HelloDto>("hello", new { });
                    using var cts = new CancellationTokenSource(120);
                    try { await cancelClient.CallAsync<ViewData>("refresh", new { }, ct: cts.Token); }
                    catch (OperationCanceledException) { cancelOk = true; }
                    catch (AdapterException ex) when (ex.Code == "unknown") { cancelOk = true; }
                    var view = await cancelClient.CallAsync<ViewData>("refresh", new { });
                    syncOk = view is not null && view.Device.Product == "iPhone16,1";
                }
                finally { await cancelClient.DisposeAsync(); }
                Console.WriteLine($"SELFTEST client cancel={cancelOk} resync={syncOk}");
                _hello = null;
                bool helloRecovered = await EnsureHelloAsync();
                bool reinitOk = helloRecovered && _hello is not null && _hello.AppVersion == "7.1.1";
                var usbQuiet = new UsbStatusDto { Count = 1 };
                DateTime now = DateTime.UtcNow;
                DateTime past = now.AddSeconds(-1);
                DateTime future = now.AddMinutes(5);
                bool retryNotReady = MainWindow.ShouldRefreshForUsbStatus(
                    usbQuiet, new ViewData { CatalogReady = false }, now, past);
                bool noRetryReady = !MainWindow.ShouldRefreshForUsbStatus(
                    usbQuiet, new ViewData { CatalogReady = true }, now, past);
                bool noRetryTooEarly = !MainWindow.ShouldRefreshForUsbStatus(
                    usbQuiet, new ViewData { CatalogReady = false }, now, future);
                bool catalogRetryOk = retryNotReady && noRetryReady && noRetryTooEarly;
                Console.WriteLine($"SELFTEST client hello-reinit={reinitOk} catalog-retry={catalogRetryOk}");
                bool langRestartOk = false;
                string langDir = Path.Combine(Path.GetTempPath(),
                    $"cs-av-client-lang-{Environment.ProcessId}-{DateTime.UtcNow.Ticks}");
                try
                {
                    Directory.CreateDirectory(langDir);
                    string marker = Path.Combine(langDir, "test-hang-once.done");
                    File.WriteAllText(marker, "1");
                    var langClient = new AdapterClient(_engineRoot, langDir, true,
                        new[] { "--lang", "ru", "--test-hang-once" }, _ => { }, TimeSpan.FromSeconds(4));
                    try
                    {
                        var ruHello = await langClient.CallAsync<HelloDto>("hello", new { });
                        bool startedRu = ruHello?.Language == "ru";
                        var switched = await langClient.CallAsync<LanguageStateDto>("set_language", new { language = "en" });
                        bool switchedEn = switched?.Language == "en";
                        langClient.SetLanguageArgument("en");
                        File.Delete(marker);
                        bool timedOut = false;
                        try { await langClient.CallAsync<HelloDto>("hello", new { }); }
                        catch (AdapterException ex) when (ex.Code == "timeout") { timedOut = true; }
                        var restarted = await langClient.CallAsync<HelloDto>("hello", new { });
                        langRestartOk = startedRu && switchedEn && timedOut && restarted?.Language == "en";
                    }
                    finally { await langClient.DisposeAsync(); }
                }
                catch (Exception ex)
                {
                    Console.WriteLine("SELFTEST client language restart exception: " + ex.Message);
                }
                finally
                {
                    try { Directory.Delete(langDir, true); } catch (Exception) { }
                }
                Console.WriteLine($"SELFTEST client language-restart={langRestartOk}");
                return timeoutOk && timeoutKeyOk && markerWritten && recovered && writeKeysOk && cancelOk && syncOk && reinitOk && catalogRetryOk && langRestartOk;
            }
            finally { await hangClient.DisposeAsync(); }
        }
        catch (Exception ex)
        {
            Console.WriteLine("SELFTEST client exception: " + ex);
            return false;
        }
        finally
        {
            try { Directory.Delete(hangDir, true); } catch (Exception) { }
            try { Directory.Delete(cancelDir, true); } catch (Exception) { }
        }
    }

    private async Task<bool> RunExpertModeSelfTestAsync()
    {
        try
        {
            bool ok = true;
            await RefreshInternalAsync(preserveStatus: false);
            bool stockDefault = !_expertMode && !_settings.ExpertMode &&
                                _hello?.ExpertMode == false &&
                                (_language == "ru"
                                    ? _filterMode == "Рекомендации" && _modeRecommended.Classes.Contains("primary")
                                    : _filterMode == "Все пакеты" && !_modeRecommended.IsVisible &&
                                      _modeAll.Classes.Contains("primary")) &&
                                _view is not null && _view.Device.Product == "iPhone14,3";
            bool stockNoCached = _view is not null && _view.Rows.All(r => !r.Cached) &&
                                 _view.Rows.All(r => !r.Label.Contains(Localizer.T("backend.label_cache") + ":"));
            _filterMode = "Все пакеты";
            RenderRows();
            UpdateChoiceButtons();
            await WaitUi(30);
            bool stockUiNoCached = _rowsList.ItemsSource?.Cast<RowItem>().All(i => !i.Row.Cached) == true;
            Console.WriteLine($"SELFTEST expert stock default_off={stockDefault} no_cache={stockNoCached && stockUiNoCached}");

            await SetExpertModeAsync(true, persist: true);
            await WaitUi(60);
            bool expertOn = _expertMode && _settings.ExpertMode &&
                            _expertOn.Classes.Contains("primary") &&
                            _expertStatus.Text == Localizer.T("expert.status_on");
            _filterMode = "Все пакеты";
            RenderRows();
            UpdateChoiceButtons();
            await WaitUi(40);
            var cached = _view?.Rows.Where(r => r.Cached).ToList() ?? new List<RowDto>();
            var vodafone = cached.Where(r => r.Identifier == "Vodafone_ro" &&
                                             r.Version == "73.0").ToList();
            bool variants = vodafone.Count == 2 &&
                            vodafone.Select(r => r.Choice.Path).Distinct().Count() == 2;
            bool sources = cached.Count >= 3 &&
                           cached.All(r => r.Label.Contains(Localizer.T("backend.label_cache") + ":") &&
                                           r.Source.Contains(Localizer.T("backend.label_cache") + ":") &&
                                           r.DisplayIdentifier.Contains(Localizer.T("backend.label_cache") + " "));
            bool cachedSourceMeta = cached.Count >= 3 &&
                cached.All(r => !string.IsNullOrEmpty(r.SourceIos) &&
                    r.Source.Contains("iOS " + r.SourceIos, StringComparison.Ordinal) &&
                    r.SourceShort.Contains("iOS " + r.SourceIos, StringComparison.Ordinal) &&
                    r.Notes.TryGetValue(SlotOne, out var cachedNote) &&
                    cachedNote.StartsWith(Localizer.T("backend.source_colon_prefix"), StringComparison.Ordinal) &&
                    cachedNote.Contains("iOS " + r.SourceIos, StringComparison.Ordinal) &&
                    ContainsOnce(cachedNote, "iOS " + r.SourceIos));
            var oldRow = vodafone.FirstOrDefault(r =>
                r.Choice.Path.StartsWith("cache/iPhone16,1/22H351/d83/", StringComparison.Ordinal));
            bool note = false;
            var oldItem = _rowsList.ItemsSource?.Cast<RowItem>().FirstOrDefault(i =>
                oldRow is not null && i.Row.Choice.Path == oldRow.Choice.Path);
            if (oldItem is not null)
            {
                _rowsList.SelectedItem = oldItem;
                OnRowSelectionChanged(_rowsList, null!);
                await WaitUi(20);
                note = _rowNote.Text!.Contains(Localizer.T("backend.source_prefix"), StringComparison.Ordinal) &&
                       _rowNote.Text!.Contains("⚠", StringComparison.Ordinal);
            }
            Console.WriteLine($"SELFTEST expert on={expertOn} cached={cached.Count} variants={variants} sources={sources} source_meta={cachedSourceMeta} note={note}");
            ok &= expertOn && variants && sources && cachedSourceMeta && note;

            await SetExpertModeAsync(false, persist: true);
            await WaitUi(60);
            bool expertOff = !_expertMode && !_settings.ExpertMode &&
                             _expertOff.Classes.Contains("primary") &&
                             _view is not null && _view.Rows.All(r => !r.Cached);
            Console.WriteLine($"SELFTEST expert off={expertOff}");
            ok &= stockDefault && stockNoCached && stockUiNoCached && expertOff;
            return ok;
        }
        catch (Exception ex)
        {
            Console.WriteLine("SELFTEST expert exception: " + ex);
            return false;
        }
    }

    private async Task<bool> RunUpdateFeatureTestAsync()
    {
        try
        {
            bool ok = true;
            await RefreshInternalAsync(preserveStatus: false);
            ShowPage("Пакеты");
            await WaitUi(50);
            SimLineDto? line = null;
            if (_view is not null) _view.Lines.TryGetValue(SlotOne, out line);
            if (_view is null || _view.Device.Product != "iPhone19,2" ||
                line is null || line.Profile != "1and1_de" || line.Version != "72.0")
            {
                Console.WriteLine($"SELFTEST update precondition failed device={_view?.Device.Product} line={line?.Profile} {line?.Version}");
                return false;
            }
            UpdateControls();
            bool updateEnabled = _updateBindingsButton.IsEnabled;
            OnUpdateBindingsClick(null!, null!);
            bool planConfirm = await WaitForConfirmAsync();
            bool planTitle = planConfirm && _confirmTitle.Text == Localizer.T("confirm.update_title");
            bool planKind = _confirmKind == "update_plan" && _activeUpdatePlan is not null &&
                            _activeUpdatePlan.Updates.Count == 1 && _planSelection.Contains(SlotOne);
            bool planLangSwitch = false;
            if (planConfirm)
            {
                var planPending = _pendingConfirm;
                var planTcs = _confirmTcs;
                string planLangBefore = _language;
                string planLangOther = planLangBefore == "en" ? "ru" : "en";
                await ChangeLanguageAsync(planLangOther, persist: false);
                await WaitUi(40);
                planLangSwitch = ReferenceEquals(_pendingConfirm, planPending) &&
                    ReferenceEquals(_confirmTcs, planTcs) &&
                    _planSelection.Contains(SlotOne) &&
                    _confirmTitle.Text == Localizer.T("confirm.update_title") &&
                    _confirmInstruction.Text == Localizer.T("confirm.update_instruction") &&
                    _activeUpdatePlan.WarningsI18n is not null &&
                    _confirmCardsHost.Children.Count > 0 &&
                    (_language != "en" || !ExtractBindHasCyr(string.Join("\n",
                        _confirmCardsHost.Children.OfType<TextBlock>().Select(t => t.Text ?? "")
                        .Concat(_confirmCardsHost.GetVisualDescendants().OfType<Button>()
                            .Select(b => b.Content as string ?? "")))));
                await ChangeLanguageAsync(planLangBefore, persist: false);
                await WaitUi(40);
                planLangSwitch &= ReferenceEquals(_pendingConfirm, planPending) &&
                    _confirmTitle.Text == Localizer.T("confirm.update_title") &&
                    _confirmInstruction.Text == Localizer.T("confirm.update_instruction") &&
                    _planSelection.Contains(SlotOne);
            }
            Console.WriteLine($"SELFTEST update confirm_lang={planLangSwitch}");
            if (planConfirm)
            {
                _planSelection.Clear();
                OnConfirmAcceptClick(null!, null!);
                await WaitUi(20);
            }
            bool emptyGuard = _pendingConfirm is not null;
            if (planConfirm)
            {
                _planSelection.Add(SlotOne);
                PopulateConfirmCards(_pendingConfirm!);
                CompleteConfirm(true);
            }
            bool updateDone = await WaitNotBusyAsync(15000);
            bool updated = updateDone && _lastOutcome?.Status == "verified" &&
                           _view?.Lines.GetValueOrDefault(SlotOne)?.Version == "73.0";
            Console.WriteLine($"SELFTEST update enabled={updateEnabled} confirm={planConfirm} title={planTitle} kind={planKind} guard={emptyGuard} done={updated} outcome={_lastOutcome?.Status} version={_view?.Lines.GetValueOrDefault(SlotOne)?.Version}");

            UpdateControls();
            OnRollbackBindingsClick(null!, null!);
            bool rbConfirm = await WaitForConfirmAsync();
            bool rbTitle = rbConfirm && _confirmTitle.Text == Localizer.T("confirm.rollback_title");
            bool rbKind = _confirmKind == "rollback_plan" && _activeRollbackPlan is not null &&
                          _activeRollbackPlan.Updates.Count == 1 && _planSelection.Contains(SlotOne);
            bool rbLangSwitch = false;
            if (rbConfirm)
            {
                var rbPending = _pendingConfirm;
                var rbTcs = _confirmTcs;
                string rbLangBefore = _language;
                string rbLangOther = rbLangBefore == "en" ? "ru" : "en";
                await ChangeLanguageAsync(rbLangOther, persist: false);
                await WaitUi(40);
                rbLangSwitch = ReferenceEquals(_pendingConfirm, rbPending) &&
                    ReferenceEquals(_confirmTcs, rbTcs) &&
                    _planSelection.Contains(SlotOne) &&
                    _confirmTitle.Text == Localizer.T("confirm.rollback_title") &&
                    _confirmInstruction.Text == Localizer.T("confirm.rollback_default") &&
                    _activeRollbackPlan.BlockersI18n is not null &&
                    _confirmCardsHost.Children.Count > 0 &&
                    (_language != "en" || !ExtractBindHasCyr(string.Join("\n",
                        _confirmCardsHost.Children.OfType<TextBlock>().Select(t => t.Text ?? "")
                        .Concat(_confirmCardsHost.GetVisualDescendants().OfType<Button>()
                            .Select(b => b.Content as string ?? "")))));
                await ChangeLanguageAsync(rbLangBefore, persist: false);
                await WaitUi(40);
                rbLangSwitch &= ReferenceEquals(_pendingConfirm, rbPending) &&
                    _confirmTitle.Text == Localizer.T("confirm.rollback_title") &&
                    _planSelection.Contains(SlotOne);
            }
            Console.WriteLine($"SELFTEST rollback confirm_lang={rbLangSwitch}");
            if (rbConfirm) CompleteConfirm(true);
            bool rbDone = await WaitNotBusyAsync(15000);
            var rbLine = _view?.Lines.GetValueOrDefault(SlotOne);
            bool rolledBack = rbDone && rbLine is not null && rbLine.Version == "72.0";
            Console.WriteLine($"SELFTEST rollback confirm={rbConfirm} title={rbTitle} kind={rbKind} done={rolledBack} outcome={_lastOutcome?.Status} version={rbLine?.Version} message={_lastOutcome?.Message}");
            ok &= updateEnabled && planConfirm && planTitle && planKind && planLangSwitch && emptyGuard && updated &&
                  rbConfirm && rbTitle && rbKind && rbLangSwitch && rolledBack;
            return ok;
        }
        catch (Exception ex)
        {
            Console.WriteLine("SELFTEST update exception: " + ex);
            return false;
        }
    }

    private async Task<bool> RunUiTabsSmokeAsync()
    {
        try
        {
            bool ok = true;
            string[] pages = { "Пакеты", "Сброс привязок", "Загрузка пакетов", "Управление кешем", "APN и MMS", "Журнал операций", "Настройки", "Экспертный режим", "О программе" };
            foreach (var page in pages)
            {
                ShowPage(page);
                await WaitUi(30);
                if (page == "APN и MMS" && _language != "ru")
                    ok &= !_navApn.IsVisible && !_pages["APN и MMS"].IsVisible && _pages["Пакеты"].IsVisible && _currentPage == "Пакеты";
                else
                    ok &= _pages[page].IsVisible;
            }
            ShowPage("Сброс привязок");
            await WaitUi(20);
            if (_view is not null && _view.Lines.ContainsKey("kOne"))
            {
                bool before = _resetSelected["kOne"];
                ToggleResetSlot("kOne");
                await WaitUi(10);
                ok &= _resetSelected["kOne"] != before;
                ok &= _resetSubmitButton.IsEnabled == _resetSelected["kOne"];
                ToggleResetSlot("kOne");
            }
            ShowPage("Загрузка пакетов");
            await WaitUi(20);
            OnDownloadCurrentClick(null!, null!);
            await WaitUi(20);
            ok &= _downloadBoard.Text == "D83AP" &&
                  (_downloadFirmware.SelectedItem as string) == "27.2.1 (24B156)" &&
                  _downloadButton.IsEnabled;
            ShowPage("APN и MMS");
            await WaitUi(20);
            if (_language == "ru")
            {
                ok &= _navApn.IsVisible && _pages["APN и MMS"].IsVisible &&
                      _apnOperatorButtons.Count == 10 && _apnText.Text!.Contains("internet.mts.ru");
                OnApnCountryClick(_apnCountryBelarus, null!);
                await WaitUi(20);
                ok &= _apnOperatorButtons.Count == 3 && _apnText.Text!.Contains("BY", StringComparison.Ordinal) &&
                      _apnText.Text!.Contains("mmsc", StringComparison.OrdinalIgnoreCase);
            }
            else
            {
                ok &= !_navApn.IsVisible && !_pages["APN и MMS"].IsVisible &&
                      _currentPage == "Пакеты" && _pages["Пакеты"].IsVisible;
            }
            ShowPage("Журнал операций");
            await WaitUi(20);
            ok &= !string.IsNullOrEmpty(_journalPageText.Text) &&
                  _journalPageText.Text!.Contains(Localizer.T("common.device_details").Split('{')[0].Trim(), StringComparison.Ordinal);
            QueueLog("ТЕСТ-ПОРЯДОК-1\n");
            LogNow("ТЕСТ-ПОРЯДОК-2\n");
            QueueLog("ТЕСТ-ПОРЯДОК-3\n");
            await WaitUi(250);
            int order1 = _journal.ToList().FindIndex(e => e.Text == "ТЕСТ-ПОРЯДОК-1");
            int order2 = _journal.ToList().FindIndex(e => e.Text == "ТЕСТ-ПОРЯДОК-2");
            int order3 = _journal.ToList().FindIndex(e => e.Text == "ТЕСТ-ПОРЯДОК-3");
            ok &= order1 >= 0 && order1 < order2 && order2 < order3;
            for (int i = 0; i < 80; i++) AppendJournal("ТЕСТ-ЖУРНАЛ-" + i.ToString(CultureInfo.InvariantCulture));
            UpdateJournalPageText();
            await WaitUi(150);
            var journalPageScroller = _journalPageText.GetVisualDescendants().OfType<ScrollViewer>().FirstOrDefault();
            bool journalOverflows = journalPageScroller is not null &&
                                    journalPageScroller.Extent.Height > journalPageScroller.Viewport.Height + 5;
            if (journalPageScroller is not null)
            {
                journalPageScroller.Offset = new Vector(0, 120);
                await WaitUi(80);
                double beforeOffset = journalPageScroller.Offset.Y;
                bool followCleared = !_journalPageFollow;
                AppendJournal("ТЕСТ-ЖУРНАЛ-НОВЫЙ");
                UpdateJournalPageText();
                await WaitUi(150);
                double afterOffset = journalPageScroller.Offset.Y;
                ok &= journalOverflows && followCleared && beforeOffset > 50 &&
                      Math.Abs(afterOffset - beforeOffset) < 2.5;
                Console.WriteLine($"SELFTEST journal page overflow={journalOverflows} follow={!_journalPageFollow} before={beforeOffset:0.0} after={afterOffset:0.0}");
            }
            else
            {
                ok = false;
                Console.WriteLine("SELFTEST journal page scroller missing");
            }
            ShowPage("Настройки");
            await WaitUi(20);
            SelectThemeChoice("light");
            await WaitUi(10);
            ok &= _themeLight.Classes.Contains("primary");
            ApplyThemeMode("light", persist: true);
            ok &= _settings.Theme == "light";
            ApplyThemeMode("dark", persist: false);
            await WaitUi(10);
            ok &= _themeDark.Classes.Contains("primary");
            ShowPage("Экспертный режим");
            await WaitUi(20);
            bool expertDefaultOff = !_expertMode && !_settings.ExpertMode &&
                                    (_language == "ru"
                                        ? _modeRecommended.Classes.Contains("primary") && _filterMode == "Рекомендации"
                                        : _modeAll.Classes.Contains("primary") && _filterMode == "Все пакеты" &&
                                          !_modeRecommended.IsVisible) &&
                                    _expertOff.Classes.Contains("primary");
            await SetExpertModeAsync(true, persist: true);
            await WaitUi(30);
            bool expertOn = _expertMode && _settings.ExpertMode && _expertOn.Classes.Contains("primary");
            await SetExpertModeAsync(false, persist: true);
            await WaitUi(30);
            bool expertOff = !_expertMode && !_settings.ExpertMode && _expertOff.Classes.Contains("primary");
            Console.WriteLine($"SELFTEST expert default_off={expertDefaultOff} on={expertOn} off={expertOff}");
            ok &= expertDefaultOff && expertOn && expertOff;
            ShowPage("О программе");
            await WaitUi(20);
            ok &= _aboutTitle.Text == "CarrierSelector 7.1.1";
            ShowPage("Пакеты");
            await WaitUi(20);
            return ok;
        }
        catch (Exception ex)
        {
            Console.WriteLine("SELFTEST tabs exception: " + ex);
            return false;
        }
    }

    private static bool ExtractBindHasCyr(string value) =>
        value.Any(ch => ch >= 'Ѐ' && ch <= 'ӿ');

    private async Task<bool> RunUiFlowTestAsync()
    {
        try
        {
            if (_view is null) await RefreshInternalAsync(preserveStatus: false);
            if (_view is null) return false;
            _filterMode = "Все пакеты";
            _filterSlot = SlotOne;
            RenderRows();
            await WaitUi(40);
            var items = (_rowsList.ItemsSource as IEnumerable<RowItem>)?.ToList() ?? new();
            var rowItem = items.FirstOrDefault(r => r.Row.Identifier == "Vodafone_ro" && r.Row.Version == "73.0");
            if (rowItem is null) return false;
            _rowsList.SelectedItem = rowItem;
            OnRowSelectionChanged(_rowsList, null!);
            await WaitUi(20);
            OnAssignClick(null!, null!);
            await WaitUi(20);
            if ((_planSim1.SelectedItem as string) != "Vodafone_ro 73.0") return false;

            OnBindClick(null!, null!);
            for (int i = 0; i < 400 && _pendingConfirm is null; i++) await Task.Delay(10);
            if (_pendingConfirm is null) return false;
            bool overlay = _confirmOverlay.IsVisible;
            bool titleOk = _confirmTitle.Text == Localizer.T("confirm.action.INSTALL.title");
            bool HasCyr(string value) => value.Any(ch => ch >= 'Ѐ' && ch <= 'ӿ');
            bool confirmLocalized = _pendingConfirm.RawSummary.Contains("План:", StringComparison.Ordinal) &&
                (_language == "ru" ||
                 (!ExtractBindSummaryLines(_pendingConfirm).Any(HasCyr) &&
                  !HasCyr(_pendingConfirm.Summary) && !HasCyr(_pendingConfirm.Transcript)));
            Console.WriteLine($"SELFTEST confirm localized={confirmLocalized} summary_lines={ExtractBindSummaryLines(_pendingConfirm).Count}");
            var pendingBeforeSwitch = _pendingConfirm;
            var tcsBeforeSwitch = _confirmTcs;
            string confirmLangBefore = _language;
            string confirmLangOther = confirmLangBefore == "en" ? "ru" : "en";
            await ChangeLanguageAsync(confirmLangOther, persist: false);
            await WaitUi(40);
            bool switchedToEn = _language == "en";
            bool confirmSwitch = ReferenceEquals(_pendingConfirm, pendingBeforeSwitch) &&
                ReferenceEquals(_confirmTcs, tcsBeforeSwitch) &&
                _confirmOverlay.IsVisible &&
                _confirmTitle.Text == Localizer.T("confirm.action.INSTALL.title") &&
                _confirmInstruction.Text == Localizer.T("confirm.action.INSTALL.instruction") &&
                _pendingConfirm.SummaryI18n is not null &&
                _pendingConfirm.SummaryI18n.TryGetValue(confirmLangOther, out var switchedSummary) &&
                _pendingConfirm.Summary == switchedSummary &&
                _confirmSummary.Text == switchedSummary &&
                _confirmTranscript.Text == _pendingConfirm.Transcript &&
                (!switchedToEn || (!HasCyr(_pendingConfirm.Summary) && !HasCyr(_pendingConfirm.Transcript))) &&
                _confirmCardsHost.Children.OfType<TextBlock>().Any(t => t.Text == Localizer.T("confirm.will_install")) &&
                (!switchedToEn || !HasCyr(string.Join("\n", _confirmCardsHost.Children.OfType<TextBlock>().Select(t => t.Text ?? ""))));
            await WaitForJournalDrainAsync(1500);
            bool pendingJournalOk = _journal.Where(e => !e.Text.Contains("ТЕСТ-", StringComparison.Ordinal))
                .All(e => e.Text != "Отмена запрошена; завершается текущий пакет…" &&
                          (!switchedToEn || !HasCyr(e.Text)));
            bool pendingLabelsOk = !switchedToEn ||
                (!HasCyr(_simTitle1.Text ?? "") && !HasCyr(_simLabel1.Text ?? "") &&
                 !HasCyr(_simTitle2.Text ?? "") && !HasCyr(_simLabel2.Text ?? ""));
            confirmSwitch &= pendingJournalOk && pendingLabelsOk;
            if (!pendingJournalOk)
            {
                foreach (var entry in _journal.Where(e => !e.Text.Contains("ТЕСТ-", StringComparison.Ordinal) && HasCyr(e.Text)).Take(4))
                    Console.WriteLine($"SELFTEST confirm pending_cyr text={entry.Text.Replace("\n", " ").Substring(0, Math.Min(120, entry.Text.Length))}");
            }
            Console.WriteLine($"SELFTEST confirm pending_journal={pendingJournalOk} pending_labels={pendingLabelsOk}");
            await ChangeLanguageAsync(confirmLangBefore, persist: false);
            await WaitUi(40);
            confirmSwitch &= ReferenceEquals(_pendingConfirm, pendingBeforeSwitch) &&
                _confirmTitle.Text == Localizer.T("confirm.action.INSTALL.title") &&
                _confirmSummary.Text == _pendingConfirm.Summary &&
                _confirmTranscript.Text == _pendingConfirm.Transcript;
            Console.WriteLine($"SELFTEST confirm switch={confirmSwitch} title={titleOk} lang={confirmLangBefore}->{confirmLangOther}->{confirmLangBefore}");
            await WaitUi(20);
            CompleteConfirm(true);
            for (int i = 0; i < 2000 && _busy; i++) await Task.Delay(10);
            if (_busy) return false;
            bool verified = _lastOutcome?.Status == "verified";
            bool profileChanged = false;
            string profileAfter = "";
            if (_view?.Lines.TryGetValue("kOne", out var line) == true && line is not null)
            {
                profileAfter = line.Profile;
                profileChanged = profileAfter == "Vodafone_ro";
            }
            Console.WriteLine($"SELFTEST bind overlay={overlay} title={titleOk} confirm={confirmLocalized} outcome={_lastOutcome?.Status} profile={profileAfter}");
            if (!confirmLocalized) return false;

            // Second bind must be rejected at confirmation without changing the phone.
            _filterMode = "Все пакеты";
            _filterSlot = SlotOne;
            RenderRows();
            await WaitUi(40);
            items = (_rowsList.ItemsSource as IEnumerable<RowItem>)?.ToList() ?? new();
            var rejectRow = items.FirstOrDefault(r => r.Row.Identifier == "MTS_ru" && r.Row.Version == "73.0") ??
                            items.FirstOrDefault(r => r.Row.Identifier != "Vodafone_ro");
            if (rejectRow is null) { Console.WriteLine("SELFTEST reject row not found"); return false; }
            _rowsList.SelectedItem = rejectRow;
            OnRowSelectionChanged(_rowsList, null!);
            await WaitUi(20);
            OnAssignClick(null!, null!);
            await WaitUi(20);
            Console.WriteLine($"SELFTEST reject combo={_planSim1.SelectedItem as string} items={items.Count}");
            OnBindClick(null!, null!);
            for (int i = 0; i < 800 && _pendingConfirm is null && _busy; i++) await Task.Delay(10);
            if (_pendingConfirm is null) { Console.WriteLine($"SELFTEST reject no confirm busy={_busy} status={_statusText.Text} outcome={_lastOutcome?.Status}"); return false; }
            CompleteConfirm(false);
            for (int i = 0; i < 500 && _busy; i++) await Task.Delay(10);
            bool cancelled = _lastOutcome?.Status == "cancelled";
            bool unchanged = false;
            string profileAfterReject = "";
            if (_view?.Lines.TryGetValue("kOne", out var line2) == true && line2 is not null)
            {
                profileAfterReject = line2.Profile;
                unchanged = profileAfterReject == "Vodafone_ro";
            }
            Console.WriteLine($"SELFTEST reject outcome={_lastOutcome?.Status} profile={profileAfterReject} message={_lastOutcome?.Message}");

            // Third bind: user does not answer; adapter cancels confirmation by
            // its test timeout. The UI must close the stale dialog automatically.
            _filterMode = "Все пакеты";
            _filterSlot = SlotOne;
            RenderRows();
            await WaitUi(40);
            items = (_rowsList.ItemsSource as IEnumerable<RowItem>)?.ToList() ?? new();
            var staleRow = items.FirstOrDefault(r => r.Row.Identifier == "MTS_ru" && r.Row.Version == "73.0") ?? rejectRow;
            _rowsList.SelectedItem = staleRow;
            OnRowSelectionChanged(_rowsList, null!);
            await WaitUi(20);
            OnAssignClick(null!, null!);
            await WaitUi(20);
            OnBindClick(null!, null!);
            bool staleDialogShown = false;
            for (int i = 0; i < 200 && _pendingConfirm is null; i++) await Task.Delay(10);
            staleDialogShown = _pendingConfirm is not null && _confirmOverlay.IsVisible;
            for (int i = 0; i < 800 && _busy; i++) await Task.Delay(10);
            await WaitUi(40);
            bool staleClosed = !_confirmOverlay.IsVisible && _pendingConfirm is null && _confirmTcs is null;
            bool staleCancelled = _lastOutcome?.Status == "cancelled";
            bool staleProfile = false;
            string staleProfileText = "";
            if (_view?.Lines.TryGetValue("kOne", out var line3) == true && line3 is not null)
            {
                staleProfileText = line3.Profile;
                staleProfile = staleProfileText == "Vodafone_ro";
            }
            Console.WriteLine($"SELFTEST stale shown={staleDialogShown} closed={staleClosed} outcome={_lastOutcome?.Status} profile={staleProfileText} debug overlay={_confirmOverlay.IsVisible} pending={_pendingConfirm is not null} tcs={_confirmTcs is not null}");

            // Returning to default filters for the screenshots / normal session.
            _filterMode = _language == "ru" ? "Рекомендации" : "Все пакеты";
            _filterSlot = SlotOne;
            RenderRows();
            UpdateChoiceButtons();
            return overlay && titleOk && verified && profileChanged && cancelled && unchanged &&
                   confirmSwitch && staleDialogShown && staleClosed && staleCancelled && staleProfile;
        }
        catch (Exception ex)
        {
            Console.WriteLine("SELFTEST flow exception: " + ex);
            return false;
        }
    }

    private async Task WaitUi(int ms = 200)
    {
        await Task.Delay(ms);
    }

    private void CaptureWindow(string path)
    {
        double scaling = RenderScaling <= 0 ? 1 : RenderScaling;
        int width = Math.Max(1, (int)Math.Ceiling(ClientSize.Width * scaling));
        int height = Math.Max(1, (int)Math.Ceiling(ClientSize.Height * scaling));
        using var bitmap = new RenderTargetBitmap(new PixelSize(width, height), new Vector(96 * scaling, 96 * scaling));
        bitmap.Render(this);
        bitmap.Save(path);
    }

    private async Task RunCaptureUiAsync(string directory)
    {
        Directory.CreateDirectory(directory);
        if (_view is null) await RefreshInternalAsync(preserveStatus: false);
        if (_expertMode)
        {
            _filterMode = "Все пакеты";
            RenderRows();
            UpdateChoiceButtons();
        }
        Width = 1380;
        Height = 840;
        await WaitUi(350);
        if (_view is not null)
        {
            var first = BuildFilteredRows().FirstOrDefault();
            if (first is not null)
                _rowsList.SelectedItem = _rowsList.ItemsSource?.Cast<RowItem>().FirstOrDefault(r => r.Row == first.Row);
        }
        string[] pages = { "Пакеты", "Сброс привязок", "Загрузка пакетов", "Управление кешем", "APN и MMS", "Журнал операций", "Настройки", "Экспертный режим", "О программе" };
        string Slug(string page) => page switch
        {
            "Пакеты" => "packages",
            "Сброс привязок" => "reset",
            "Загрузка пакетов" => "download",
            "Управление кешем" => "cache",
            "APN и MMS" => "apn",
            "Журнал операций" => "journal",
            "Настройки" => "settings",
            "Экспертный режим" => "expert",
            "О программе" => "about",
            _ => "page"
        };
        string[] modes = { "dark", "light", "system" };
        foreach (var theme in modes)
        {
            ApplyThemeMode(theme, persist: false);
            foreach (var page in pages)
            {
                ShowPage(page);
                await WaitUi(220);
                CaptureWindow(Path.Combine(directory, $"{theme}-{Slug(page)}.png"));
            }
        }
        ApplyThemeMode("dark", persist: false);
        ShowPage("Пакеты");
        await WaitUi(250);
        CaptureWindow(Path.Combine(directory, "dark-packages-1380x840.png"));
        ApplyThemeMode("light", persist: false);
        await WaitUi(220);
        CaptureWindow(Path.Combine(directory, "light-packages-1380x840.png"));
        ApplyThemeMode("dark", persist: false);
        ShowPage("Пакеты");
        Width = 1024;
        Height = 640;
        await WaitUi(350);
        foreach (var page in pages)
        {
            ShowPage(page);
            await WaitUi(180);
            CaptureWindow(Path.Combine(directory, $"dark-{Slug(page)}-1024x640.png"));
        }
        ShowPage("Пакеты");
        ApplyThemeMode("light", persist: false);
        await WaitUi(220);
        CaptureWindow(Path.Combine(directory, "light-packages-1024x640.png"));
        ApplyThemeMode("dark", persist: false);
        await WaitUi(150);
        Width = 1600;
        Height = 1000;
        await WaitUi(300);
        CaptureWindow(Path.Combine(directory, "dark-packages-1600x1000.png"));
        ApplyThemeMode("light", persist: false);
        await WaitUi(220);
        CaptureWindow(Path.Combine(directory, "light-packages-1600x1000.png"));
        ApplyThemeMode("dark", persist: false);
        await WaitUi(180);
        Width = 1340;
        Height = 860;
        await WaitUi(100);
        await WaitUi(250);
        // Real core confirmation dialog (cancelled before any write).
        try
        {
            _filterMode = _language == "ru" ? "Рекомендации" : "Все пакеты";
            _filterSlot = SlotOne;
            RenderRows();
            await WaitUi(80);
            var rowItem = (_rowsList.ItemsSource as IEnumerable<RowItem>)?.FirstOrDefault();
            if (rowItem is not null)
            {
                _rowsList.SelectedItem = rowItem;
                OnRowSelectionChanged(_rowsList, null!);
                await WaitUi(30);
                OnAssignClick(null!, null!);
                await WaitUi(30);
                OnBindClick(null!, null!);
                for (int i = 0; i < 500 && _pendingConfirm is null; i++) await Task.Delay(10);
                if (_pendingConfirm is not null)
                {
                    await WaitUi(80);
                    CaptureWindow(Path.Combine(directory, "dark-confirm.png"));
                    CompleteConfirm(false);
                    for (int i = 0; i < 500 && _busy; i++) await Task.Delay(10);
                }
            }
        }
        catch (Exception ex) { Console.Error.WriteLine("confirm capture: " + ex.Message); }
        if (_args.TestScenario == "update")
        {
            try
            {
                ShowPage("Пакеты");
                await WaitUi(80);
                UpdateControls();
                OnUpdateBindingsClick(null!, null!);
                if (await WaitForConfirmAsync())
                {
                    await WaitUi(80);
                    CaptureWindow(Path.Combine(directory, "dark-update-confirm.png"));
                    CompleteConfirm(false);
                    await WaitNotBusyAsync();
                }
            }
            catch (Exception ex) { Console.Error.WriteLine("update capture: " + ex.Message); }
        }
        else
        {
            try
            {
                ShowPage("Загрузка пакетов");
                await WaitUi(60);
                OnDownloadCurrentClick(null!, null!);
                await WaitUi(40);
                OnDownloadListClick(null!, null!);
                await WaitNotBusyAsync();
                _updatingDownload = true;
                try { _downloadFirmware.SelectedItem = "27.2.1 (24B156)"; }
                finally { _updatingDownload = false; }
                ResetDownloadTarget();
                UpdateControls();
                OnDownloadCheckCacheClick(null!, null!);
                await WaitNotBusyAsync();
                await WaitUi(60);
                CaptureWindow(Path.Combine(directory, "dark-download-checked.png"));
                OnDownloadClick(null!, null!);
                if (await WaitForConfirmAsync())
                {
                    await WaitUi(80);
                    CaptureWindow(Path.Combine(directory, "dark-download-confirm.png"));
                    CompleteConfirm(true);
                }
                await WaitNotBusyAsync(12000);
                await WaitUi(80);
                CaptureWindow(Path.Combine(directory, "dark-download-finished.png"));
                ShowPage("Управление кешем");
                for (int i = 0; i < 200 && (_cacheRows.Count == 0 || _busy); i++) await Task.Delay(10);
                await WaitUi(80);
                _cacheList.SelectedIndex = 0;
                _selectedCacheRow = _cacheList.SelectedItem as CacheRowItem;
                UpdateCacheTip();
                UpdateControls();
                await WaitUi(60);
                CaptureWindow(Path.Combine(directory, "dark-cache-populated.png"));
                OnCacheDeleteClick(null!, null!);
                if (await WaitForConfirmAsync())
                {
                    await WaitUi(80);
                    CaptureWindow(Path.Combine(directory, "dark-cache-delete-confirm.png"));
                    CompleteConfirm(false);
                    await WaitNotBusyAsync();
                }
                ShowPage("Журнал операций");
                await WaitUi(60);
                OnJournalSavedClick(null!, null!);
                await WaitNotBusyAsync();
                await WaitUi(80);
                CaptureWindow(Path.Combine(directory, "dark-journal-saved.png"));

                // Explicit source-iOS and journal-follow evidence screenshots.
                Width = 1380;
                Height = 840;
                ApplyThemeMode("dark", persist: false);
                ShowPage("Пакеты");
                _filterMode = _language == "ru" ? "Рекомендации" : "Все пакеты";
                _filterSlot = SlotOne;
                RenderRows();
                UpdateChoiceButtons();
                await WaitUi(120);
                var embeddedItem = (_rowsList.ItemsSource as IEnumerable<RowItem>)?.FirstOrDefault(i =>
                    i.Row.Identifier == "Telia_dk" && i.Row.Version == "62.0");
                if (embeddedItem is not null)
                {
                    _rowsList.SelectedItem = embeddedItem;
                    OnRowSelectionChanged(_rowsList, null!);
                    await WaitUi(60);
                }
                CaptureWindow(Path.Combine(directory, "dark-packages-source-embedded-1380x840.png"));
                string captureTail = string.Concat(Enumerable.Repeat("длинное событие журнала для проверки автопрокрутки ", 3));
                for (int i = 0; i < 20; i++)
                    QueueLog($"ТЕСТ-СНИМОК-ЖУРНАЛА-{i:00} " + captureTail + "\n");
                QueueLog("ТЕСТ-СНИМОК-ПОСЛЕДНЕЕ-СОБЫТИЕ " + captureTail + "\n");
                for (int i = 0; i < 300 && PendingLogCount > 0; i++) await Task.Delay(10);
                await WaitUi(350);
                CaptureWindow(Path.Combine(directory, "dark-packages-journal-follow-1380x840.png"));

                await SetExpertModeAsync(true, persist: false);
                await WaitUi(100);
                _filterMode = "Все пакеты";
                RenderRows();
                UpdateChoiceButtons();
                await WaitUi(60);
                var cachedItem = (_rowsList.ItemsSource as IEnumerable<RowItem>)?.FirstOrDefault(i => i.Row.Cached);
                if (cachedItem is not null)
                {
                    _rowsList.SelectedItem = cachedItem;
                    OnRowSelectionChanged(_rowsList, null!);
                    await WaitUi(60);
                }
                CaptureWindow(Path.Combine(directory, "dark-packages-source-cached-1380x840.png"));
                await SetExpertModeAsync(false, persist: false);
                await WaitUi(80);
            }
            catch (Exception ex) { Console.Error.WriteLine("feature capture: " + ex.Message); }
        }
        await RunLanguageAndAmdsCapturesAsync(directory);
        Console.WriteLine("CAPTURE ok " + directory);
        ShutdownWith(0);
    }

    private void ResetJournalForCapture()
    {
        lock (_logLock)
        {
            _pendingLogs.Clear();
            _droppedLogs = 0;
        }
        _journal.Clear();
        _savedLogText = "";
        _journalFollow = true;
        _journalPageFollow = true;
        _journalPageOffsetY = 0;
        _journalAutoAnchorOffset = 0;
        _journalPageAutoAnchorOffset = 0;
        UpdateJournalPageText();
    }

    private async Task RunLanguageAndAmdsCapturesAsync(string directory)
    {
        if (_view is null) await RefreshInternalAsync(preserveStatus: false);
        string originalLanguage = _language;
        ApplyThemeMode("dark", persist: false);
        Width = 1380;
        Height = 840;
        await WaitUi(200);
        foreach (var lang in new[] { "en", "ru" })
        {
            await ChangeLanguageAsync(lang, persist: false);
            await WaitUi(120);
            ResetJournalForCapture();
            await RefreshInternalAsync(preserveStatus: true);
            await WaitForJournalDrainAsync(3000);
            await WaitUi(160);
            ShowPage("Пакеты");
            _filterMode = _language == "ru" ? "Рекомендации" : "Все пакеты";
            _filterSlot = SlotOne;
            RenderRows();
            UpdateChoiceButtons();
            await WaitUi(180);
            CaptureWindow(Path.Combine(directory, $"{lang}-packages-1380x840.png"));
            Width = 1024;
            Height = 640;
            await WaitUi(260);
            CaptureWindow(Path.Combine(directory, $"{lang}-packages-1024x640.png"));
            Width = 1380;
            Height = 840;
            await WaitUi(220);
            ShowPage("APN и MMS");
            await WaitUi(160);
            CaptureWindow(Path.Combine(directory, $"{lang}-apn-1380x840.png"));

            if (_amdsEnv is MockAmdsEnvironment mock)
                mock.ProbeResult = new AmdsProbeResult
                {
                    Status = AmdsCodes.Missing, ServiceInstalled = false, ServiceRunning = false,
                    Detail = "capture missing"
                };
            _amdsProbe = _amdsEnv is null ? null : await _amdsEnv.ProbeAsync(0);
            _amdsOverlay.IsVisible = true;
            ApplyAmdsUi();
            await WaitUi(180);
            CaptureWindow(Path.Combine(directory, $"{lang}-amds-dialog-1380x840.png"));

            var changed = new List<(TextBlock Block, double Size, double LineHeight)>();
            foreach (var block in _amdsOverlay.GetVisualDescendants().OfType<TextBlock>().ToList())
            {
                changed.Add((block, block.FontSize, block.LineHeight));
                block.FontSize = 24;
                block.LineHeight = 31;
            }
            await WaitUi(220);
            var pickBlock = _amdsPickButton.Content as TextBlock;
            bool pickLayoutOk = pickBlock is not null &&
                                pickBlock.TextWrapping == TextWrapping.Wrap &&
                                pickBlock.Bounds.Width <= _amdsPickButton.Bounds.Width + 0.5 &&
                                _amdsPickButton.Bounds.Height >= 31;
            Console.WriteLine($"CAPTURE amds_layout lang={lang} pick_wrap={pickLayoutOk} pick_block={pickBlock?.Bounds.Width:0.0} pick_button={_amdsPickButton.Bounds.Width:0.0}");
            CaptureWindow(Path.Combine(directory, $"{lang}-amds-dialog-18pt-1380x840.png"));
            foreach (var item in changed)
            {
                item.Block.FontSize = item.Size;
                item.Block.LineHeight = item.LineHeight;
            }
            await WaitUi(60);
            OnAmdsCloseClick(null!, null!);
            await WaitUi(60);
        }
        if (_amdsEnv is MockAmdsEnvironment restoreMock)
            restoreMock.ProbeResult = new AmdsProbeResult { Status = AmdsCodes.Missing };
        _amdsProbe = _amdsEnv is null ? null : await _amdsEnv.ProbeAsync(0);
        ApplyAmdsUi();
        await ChangeLanguageAsync(originalLanguage, persist: false);
        ApplyThemeMode("dark", persist: false);
        Width = 1380;
        Height = 840;
        ShowPage("Пакеты");
        _filterMode = _language == "ru" ? "Рекомендации" : "Все пакеты";
        _filterSlot = SlotOne;
        RenderRows();
        UpdateChoiceButtons();
        await WaitUi(150);
    }

    private Task RunFrameLoopUntilAsync(Func<bool> stop, double maxMs, Action<double, double> onTick)
    {
        var tcs = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var sw = Stopwatch.StartNew();
        double last = sw.Elapsed.TotalMilliseconds;
        void Frame(TimeSpan ts)
        {
            double now = sw.Elapsed.TotalMilliseconds;
            double dt = now - last;
            last = now;
            try
            {
                if (dt > 0) onTick(dt, now);
            }
            catch (Exception ex)
            {
                Console.Error.WriteLine("frame loop error: " + ex);
            }
            if (stop() || now >= maxMs)
            {
                tcs.TrySetResult();
                return;
            }
            RequestAnimationFrame(Frame);
        }
        RequestAnimationFrame(Frame);
        return tcs.Task;
    }

    private Task RunFrameLoopAsync(double maxMs, Action<double, double> onTick) =>
        RunFrameLoopUntilAsync(() => false, maxMs, onTick);

    private static Dictionary<string, object?> Stats(IEnumerable<double> source)
    {
        var values = source.Where(v => double.IsFinite(v) && v >= 0).OrderBy(v => v).ToList();
        if (values.Count == 0)
            return new Dictionary<string, object?> { ["count"] = 0, ["p50_ms"] = 0.0, ["p95_ms"] = 0.0, ["max_ms"] = 0.0, ["mean_ms"] = 0.0, ["min_ms"] = 0.0 };
        double P(double q)
        {
            int idx = (int)Math.Ceiling(q * values.Count) - 1;
            return values[Math.Clamp(idx, 0, values.Count - 1)];
        }
        return new Dictionary<string, object?>
        {
            ["count"] = values.Count,
            ["min_ms"] = Math.Round(values[0], 3),
            ["p50_ms"] = Math.Round(P(0.50), 3),
            ["p95_ms"] = Math.Round(P(0.95), 3),
            ["max_ms"] = Math.Round(values[^1], 3),
            ["mean_ms"] = Math.Round(values.Average(), 3)
        };
    }

    private static double GetP95(Dictionary<string, object?> stats) =>
        stats.TryGetValue("p95_ms", out var v) && v is double d ? d : 0;

    private static double GetMax(Dictionary<string, object?> stats) =>
        stats.TryGetValue("max_ms", out var v) && v is double d ? d : 0;

    private static double GetMedian(Dictionary<string, object?> stats) =>
        stats.TryGetValue("p50_ms", out var v) && v is double d ? d : 0;

    private Process? AdapterProcess()
    {
        int? pid = _adapter?.ProcessId;
        if (pid is null) return null;
        try { return Process.GetProcessById(pid.Value); } catch (Exception) { return null; }
    }

    private static double WorkingSetMb(params Process?[] procs)
    {
        long sum = 0;
        foreach (var p in procs)
        {
            if (p is null) continue;
            try { p.Refresh(); sum += p.WorkingSet64; } catch (Exception) { }
        }
        return Math.Round(sum / (1024.0 * 1024.0), 2);
    }

    private static TimeSpan CpuTime(params Process?[] procs)
    {
        TimeSpan sum = TimeSpan.Zero;
        foreach (var p in procs)
        {
            if (p is null) continue;
            try { p.Refresh(); sum += p.TotalProcessorTime; } catch (Exception) { }
        }
        return sum;
    }

    private async Task<Dictionary<string, object?>> MeasureInputToStateAsync()
    {
        var latencies = new List<double>();
        bool offscreenVerified = false;
        ApplyThemeMode("dark", persist: false);
        ShowPage("Пакеты");
        await WaitUi(150);
        var target = _navAbout;
        var pointer = new Pointer(Pointer.GetNextFreeId(), PointerType.Mouse, true);
        var point = target.TranslatePoint(new Point(target.Bounds.Width / 2, target.Bounds.Height / 2), this) ?? new Point(10, 10);
        long pressedAt = 0;
        void Handler(object? s, AvaloniaPropertyChangedEventArgs e)
        {
            if (e.Property == Button.IsPressedProperty && target.IsPressed)
                pressedAt = Stopwatch.GetTimestamp();
        }
        target.PropertyChanged += Handler;
        for (int sample = 0; sample < 10; sample++)
        {
            ShowPage("Пакеты");
            await WaitUi(25);
            pressedAt = 0;
            var downProps = new PointerPointProperties(RawInputModifiers.LeftMouseButton, PointerUpdateKind.LeftButtonPressed);
            var down = new PointerPressedEventArgs(target, pointer, this, point,
                (ulong)Environment.TickCount64, downProps, KeyModifiers.None, 1);
            long t0 = Stopwatch.GetTimestamp();
            target.RaiseEvent(down);
            for (int i = 0; i < 100 && pressedAt == 0; i++) await Task.Delay(1);
            if (pressedAt != 0)
            {
                double ms = (pressedAt - t0) / (double)Stopwatch.Frequency * 1000.0;
                latencies.Add(ms);
                if (sample == 0)
                {
                    try
                    {
                        string tmp = Path.Combine(Path.GetTempPath(), $"cs-av-pressed-{Environment.ProcessId}.png");
                        CaptureWindow(tmp);
                        using var bmp = SKBitmap.Decode(tmp);
                        var tl = target.TranslatePoint(new Point(0, 0), this) ?? new Point(0, 0);
                        double scale = RenderScaling <= 0 ? 1 : RenderScaling;
                        int px = (int)Math.Round((tl.X + 8) * scale);
                        int py = (int)Math.Round((tl.Y + target.Bounds.Height / 2) * scale);
                        if (bmp is not null && px >= 0 && py >= 0 && px < bmp.Width && py < bmp.Height)
                        {
                            var c = bmp.GetPixel(px, py);
                            offscreenVerified = Math.Abs(c.Red - 19) <= 3 && Math.Abs(c.Green - 78) <= 3 && Math.Abs(c.Blue - 121) <= 3;
                        }
                        try { File.Delete(tmp); } catch (Exception) { }
                    }
                    catch (Exception ex) { Console.Error.WriteLine("pressed capture: " + ex.Message); }
                }
            }
            var upProps = new PointerPointProperties(RawInputModifiers.None, PointerUpdateKind.LeftButtonReleased);
            var up = new PointerReleasedEventArgs(target, pointer, this, point,
                (ulong)Environment.TickCount64, upProps, KeyModifiers.None, MouseButton.Left);
            target.RaiseEvent(up);
            await WaitUi(20);
        }
        target.PropertyChanged -= Handler;
        ShowPage("Пакеты");
        await WaitUi(40);
        var stats = Stats(latencies);
        stats["offscreen_pressed_verified"] = offscreenVerified;
        stats["pressed_samples"] = latencies.Count;
        return stats;
    }

    private async Task<Dictionary<string, object?>> MeasureOffscreenRenderAsync()
    {
        var durations = new List<double>();
        string tmp = Path.Combine(Path.GetTempPath(), $"cs-av-render-{Environment.ProcessId}.png");
        await WaitUi(100);
        for (int i = 0; i < 8; i++)
        {
            var sw = Stopwatch.StartNew();
            CaptureWindow(tmp);
            durations.Add(sw.Elapsed.TotalMilliseconds);
            await WaitUi(16);
        }
        try { File.Delete(tmp); } catch (Exception) { }
        var stats = Stats(durations);
        stats["label"] = "offscreen RenderTargetBitmap full-window render (ImmediateRenderer), not screen presentation";
        return stats;
    }

    private async Task RunPerfBenchmarkAsync(string path)
    {
        var metrics = new Dictionary<string, object?>();
        var uiProcess = Process.GetCurrentProcess();
        var adapterProcess = AdapterProcess();
        var ticker = new DisplayRefreshTicker();
        ticker.TryStart();
        int exitCode = 0;
        try
        {
            ApplyThemeMode("dark", persist: false);
            await WaitUi(300);

            // 1. Background operation: refresh with artificial adapter delay.
            var bgIntervals = new List<double>();
            var bgTimes = new List<double>();
            var swBg = Stopwatch.StartNew();
            var refreshTask = RefreshAsync();
            var bgLoop = RunFrameLoopUntilAsync(() => refreshTask.IsCompleted, 6000, (dt, now) => { bgIntervals.Add(dt); bgTimes.Add(now); });
            await Task.WhenAll(refreshTask, bgLoop);
            double refreshMs = swBg.Elapsed.TotalMilliseconds;
            int bgPendingAtComplete = PendingLogCount;
            await WaitUi(16);
            if (_view is null) throw new InvalidOperationException("Refresh did not produce a view.");
            double bgGapMax = bgIntervals.Count > 0 ? bgIntervals.Max() : 0;
            int bgMaxIndex = bgIntervals.Count > 0 ? bgIntervals.IndexOf(bgGapMax) : -1;
            metrics["background_refresh"] = new Dictionary<string, object?>
            {
                ["duration_ms"] = Math.Round(refreshMs, 2),
                ["app_render_tick_intervals"] = Stats(bgIntervals),
                ["max_ui_gap_ms"] = Math.Round(bgGapMax, 3),
                ["max_gap_at_ms"] = bgMaxIndex >= 0 ? Math.Round(bgTimes[bgMaxIndex], 2) : 0,
                ["pending_logs_at_refresh_complete"] = bgPendingAtComplete,
                ["ticks"] = bgIntervals.Count
            };

            // 2. Log burst drain after refresh.
            var drainIntervals = new List<double>();
            var drainSw = Stopwatch.StartNew();
            await RunFrameLoopUntilAsync(() => PendingLogCount == 0, 4000, (dt, now) => drainIntervals.Add(dt));
            double drainMs = drainSw.Elapsed.TotalMilliseconds;
            bool drainCompleted = PendingLogCount == 0;
            await WaitUi(120);
            var journalStats = Stats(drainIntervals);
            journalStats["drain_ms"] = Math.Round(drainMs, 2);
            journalStats["drained"] = drainCompleted;
            journalStats["entries"] = _journal.Count;
            journalStats["realized_containers"] = _journalList.GetVisualDescendants().OfType<ListBoxItem>().Count();
            metrics["journal_burst"] = journalStats;

            // 3. Input-to-state and offscreen pressed visual verification.
            metrics["input_to_state"] = await MeasureInputToStateAsync();

            // 4. Large catalog table scroll.
            _filterMode = "Все пакеты";
            _filterSlot = SlotOne;
            RenderRows();
            await WaitUi(200);
            var rowsScroller = _rowsList.GetVisualDescendants().OfType<ScrollViewer>().FirstOrDefault()
                               ?? throw new InvalidOperationException("Rows ScrollViewer not found.");
            int rowCount = _view.Rows.Count;
            double maxY = Math.Max(0, rowsScroller.Extent.Height - rowsScroller.Viewport.Height);
            // Warm up scrolling/JIT, then start the measured 2 s scroll from a clean state.
            double warmOffset = 0;
            await RunFrameLoopAsync(300, (dt, now) =>
            {
                warmOffset += Math.Clamp(dt, 1, 33) * 1.2;
                rowsScroller.Offset = new Vector(0, warmOffset);
            });
            rowsScroller.Offset = new Vector(0, 0);
            GC.Collect(); GC.WaitForPendingFinalizers(); GC.Collect();
            await WaitUi(120);
            var scrollIntervals = new List<double>();
            var scrollWork = new List<double>();
            bool blocked = false;
            var scrollSw = Stopwatch.StartNew();
            int blockMs = _args.PerfBlockAppRenderMs;
            double scrollOffset = 0;
            var cpuBeforeScroll = CpuTime(uiProcess, AdapterProcess());
            await RunFrameLoopAsync(2000, (dt, now) =>
            {
                if (blockMs > 0 && !blocked && now > 500)
                {
                    blocked = true;
                    Thread.Sleep(blockMs);
                }
                scrollIntervals.Add(dt);
                var step = Stopwatch.StartNew();
                scrollOffset += Math.Clamp(dt, 1, 33) * 1.2;
                if (maxY > 0 && scrollOffset > maxY * 0.8) scrollOffset = 0;
                rowsScroller.Offset = new Vector(0, scrollOffset);
                scrollWork.Add(step.Elapsed.TotalMilliseconds);
            });
            double scrollElapsed = scrollSw.Elapsed.TotalSeconds;
            var cpuAfterScroll = CpuTime(uiProcess, AdapterProcess());
            await WaitUi(80);
            var visibleRows = Math.Max(1, (int)Math.Ceiling(rowsScroller.Viewport.Height / 28.0) + 1);
            var realizedRows = _rowsList.GetVisualDescendants().OfType<ListBoxItem>().Count();
            var scrollStats = Stats(scrollIntervals);
            scrollStats["step_work"] = Stats(scrollWork);
            scrollStats["total_rows"] = rowCount;
            scrollStats["visible_rows"] = visibleRows;
            scrollStats["realized_rows"] = realizedRows;
            scrollStats["cpu_percent_one_core"] = Math.Round(
                Math.Max(0, (cpuAfterScroll - cpuBeforeScroll).TotalSeconds) / Math.Max(0.001, scrollElapsed) * 100.0, 2);
            metrics["catalog_scroll"] = scrollStats;

            // 5. Journal scroll.
            GC.Collect(); GC.WaitForPendingFinalizers(); GC.Collect();
            await WaitUi(100);
            var journalScroller = _journalList.GetVisualDescendants().OfType<ScrollViewer>().FirstOrDefault();
            var journalScrollIntervals = new List<double>();
            if (journalScroller is not null)
            {
                double jMax = Math.Max(0, journalScroller.Extent.Height - journalScroller.Viewport.Height);
                double jOffset = 0;
                await RunFrameLoopAsync(1500, (dt, now) =>
                {
                    journalScrollIntervals.Add(dt);
                    jOffset += Math.Clamp(dt, 1, 33) * 0.9;
                    if (jMax > 0 && jOffset > jMax * 0.8) jOffset = 0;
                    journalScroller.Offset = new Vector(0, jOffset);
                });
                await WaitUi(60);
            }
            var journalScrollStats = Stats(journalScrollIntervals);
            journalScrollStats["realized_containers"] = _journalList.GetVisualDescendants().OfType<ListBoxItem>().Count();
            metrics["journal_scroll"] = journalScrollStats;

            // 6. Resize test using public LayoutUpdated events and render-tick cadence.
            GC.Collect(); GC.WaitForPendingFinalizers(); GC.Collect();
            await WaitUi(100);
            var rowsSourceBefore = _rowsList.ItemsSource;
            var resizeIntervals = new List<double>();
            var resizeWork = new List<double>();
            var layoutTimes = new List<double>();
            var layoutSw = Stopwatch.StartNew();
            bool trackLayout = false;
            void OnLayoutUpdated(object? s, EventArgs e)
            {
                if (!trackLayout) return;
                lock (layoutTimes) layoutTimes.Add(layoutSw.Elapsed.TotalMilliseconds);
            }
            LayoutUpdated += OnLayoutUpdated;
            int resizeStep = 0;
            layoutTimes.Clear();
            layoutSw.Restart();
            trackLayout = true;
            await RunFrameLoopAsync(1200, (dt, now) =>
            {
                resizeIntervals.Add(dt);
                double phase = (resizeStep % 60) / 59.0;
                double factor = resizeStep < 30 ? phase : 1.0 - phase;
                var step = Stopwatch.StartNew();
                Width = 1024 + (1600 - 1024) * factor;
                Height = 640 + (1000 - 640) * factor;
                resizeWork.Add(step.Elapsed.TotalMilliseconds);
                resizeStep++;
            });
            trackLayout = false;
            await WaitUi(350);
            LayoutUpdated -= OnLayoutUpdated;
            bool rowsSourceSame = ReferenceEquals(rowsSourceBefore, _rowsList.ItemsSource);
            var layoutIntervals = new List<double>();
            for (int i = 1; i < layoutTimes.Count; i++) layoutIntervals.Add(layoutTimes[i] - layoutTimes[i - 1]);
            var resizeStats = new Dictionary<string, object?>
            {
                ["steps"] = resizeStep,
                ["app_render_tick_intervals"] = Stats(resizeIntervals),
                ["request_work"] = Stats(resizeWork),
                ["layout_updated_intervals"] = Stats(layoutIntervals),
                ["layout_updates"] = layoutTimes.Count,
                ["items_source_recreated"] = !rowsSourceSame
            };
            metrics["resize"] = resizeStats;
            metrics["offscreen_render"] = await MeasureOffscreenRenderAsync();
            Width = 1340;
            Height = 860;
            await WaitUi(250);

            // 7. Baseline memory (same settled/GC phase used for the growth comparison) and idle CPU.
            ticker.Stop();
            var osRefreshStats = ticker.Stats();
            ApplyThemeMode("dark", persist: false);
            ShowPage("Пакеты");
            GC.Collect(); GC.WaitForPendingFinalizers(); GC.Collect();
            await WaitUi(900);
            double uiBaseline = WorkingSetMb(uiProcess);
            double adapterBaseline = WorkingSetMb(AdapterProcess());
            double combinedBaseline = WorkingSetMb(uiProcess, AdapterProcess());
            double heapBaseline = GC.GetTotalMemory(true) / (1024.0 * 1024.0);
            var cpu0 = CpuTime(uiProcess, AdapterProcess());
            var idleSw = Stopwatch.StartNew();
            await Task.Delay(5000);
            var cpu1 = CpuTime(uiProcess, AdapterProcess());
            double idleCpu = Math.Max(0, (cpu1 - cpu0).TotalSeconds) / Math.Max(0.001, idleSw.Elapsed.TotalSeconds) * 100.0;

            // 8. Reload cycles for memory growth (same settle/GC phase as baseline).
            int reloadCyclesCompleted = 0;
            bool reloadDrainsCompleted = true;
            double uiAfter = uiBaseline, adapterAfter = adapterBaseline, combinedAfter = combinedBaseline;
            for (int cycle = 0; cycle < 2; cycle++)
            {
                if (_adapter is null) { reloadDrainsCompleted = false; break; }
                var view = await _adapter.CallAsync<ViewData>("refresh", new { });
                SetView(view);
                await RunFrameLoopUntilAsync(() => PendingLogCount == 0, 4000, (dt, now) => { });
                if (PendingLogCount != 0) reloadDrainsCompleted = false;
                await WaitUi(150);
                reloadCyclesCompleted++;
            }
            GC.Collect();
            GC.WaitForPendingFinalizers();
            GC.Collect();
            await WaitUi(900);
            uiAfter = WorkingSetMb(uiProcess);
            adapterAfter = WorkingSetMb(AdapterProcess());
            combinedAfter = WorkingSetMb(uiProcess, AdapterProcess());
            var memory = new Dictionary<string, object?>
            {
                ["ui_rss_mb"] = uiBaseline,
                ["adapter_rss_mb"] = adapterBaseline,
                ["combined_rss_mb"] = combinedBaseline,
                ["ui_rss_after_2_reloads_mb"] = uiAfter,
                ["adapter_rss_after_2_reloads_mb"] = adapterAfter,
                ["combined_rss_after_2_reloads_mb"] = combinedAfter,
                ["growth_mb"] = Math.Round(combinedAfter - combinedBaseline, 2),
                ["reload_cycles_completed"] = reloadCyclesCompleted,
                ["reload_drains_completed"] = reloadDrainsCompleted,
                ["ui_managed_heap_mb"] = Math.Round(GC.GetTotalMemory(true) / (1024.0 * 1024.0), 2),
                ["ui_managed_heap_baseline_mb"] = Math.Round(heapBaseline, 2),
                ["idle_cpu_percent_one_core"] = Math.Round(idleCpu, 3)
            };
            metrics["memory_cpu"] = memory;

            // 9. OS display refresh ticker stats and environment.
            ticker.Stop();
            metrics["os_display_refresh"] = osRefreshStats;
            metrics["presentation_scanout"] = "UNVERIFIED: no public Avalonia Metal present timestamp and screen capture unavailable";
            metrics["environment"] = new Dictionary<string, object?>
            {
                ["mode"] = _mode,
                ["rows_requested"] = _args.TestLargeRows,
                ["log_flood_requested"] = _args.TestLogFlood,
                ["test_delay_ms"] = _args.TestDelayMs,
                ["injected_stall_ms"] = _args.PerfInjectStallMs,
                ["block_app_render_ms"] = _args.PerfBlockAppRenderMs,
                ["render_scaling"] = RenderScaling,
                ["window_size"] = $"{ClientSize.Width:0}x{ClientSize.Height:0}",
                ["native_modules"] = NativeModules(),
                ["backend_service"] = DetectGraphicsBackend()
            };

            var bgMax = bgIntervals.Count > 0 ? bgIntervals.Max() : 0;
            var scrollP95 = GetP95(scrollStats);
            var scrollMax = GetMax(scrollStats);
            var inputP95 = GetP95((Dictionary<string, object?>)metrics["input_to_state"]!);
            var inputMedian = GetMedian((Dictionary<string, object?>)metrics["input_to_state"]!);
            bool offscreenPressed = (bool)((Dictionary<string, object?>)metrics["input_to_state"]!)["offscreen_pressed_verified"]!;
            var journalDrainMax = drainIntervals.Count > 0 ? drainIntervals.Max() : 0;
            var journalScrollP95 = GetP95(journalScrollStats);
            var journalScrollMax = GetMax(journalScrollStats);
            var resizeWorkP95 = GetP95((Dictionary<string, object?>)resizeWorkStats(resizeStats));
            var resizeWorkMax = GetMax((Dictionary<string, object?>)resizeWorkStats(resizeStats));
            var resizeTickP95 = GetP95((Dictionary<string, object?>)resizeStats["app_render_tick_intervals"]!);
            var resizeTickMax = GetMax((Dictionary<string, object?>)resizeStats["app_render_tick_intervals"]!);
            var resizeLayoutStats = (Dictionary<string, object?>)resizeStats["layout_updated_intervals"]!;
            var resizeLayoutP95 = GetP95(resizeLayoutStats);
            var resizeLayoutMax = GetMax(resizeLayoutStats);

            bool sensitivityMode = _args.PerfInjectStallMs > 0 || _args.PerfBlockAppRenderMs > 0;
            var gates = new Dictionary<string, object?>
            {
                ["background_ui_gap_le_50ms"] = bgMax <= 50 && bgIntervals.Count >= 5,
                ["input_to_state_p95_le_50ms"] = inputP95 > 0 && inputP95 <= 50,
                ["offscreen_pressed_verified"] = offscreenPressed,
                ["scroll_tick_p95_le_20ms"] = scrollP95 <= 20,
                ["scroll_tick_max_le_50ms"] = scrollMax <= 50,
                ["scroll_virtualized"] = realizedRows <= visibleRows + 4,
                ["journal_drain_max_gap_le_50ms"] = journalDrainMax <= 50,
                ["journal_entries_le_2000"] = _journal.Count <= 2000,
                ["journal_scroll_p95_le_20ms"] = journalScrollP95 <= 20,
                ["journal_scroll_max_le_50ms"] = journalScrollMax <= 50,
                ["resize_request_work_p95_le_16ms"] = resizeWorkP95 <= 16,
                ["resize_request_work_max_le_50ms"] = resizeWorkMax <= 50,
                ["resize_layout_interval_p95_le_20ms"] = resizeLayoutP95 <= 20,
                ["resize_layout_interval_max_le_50ms"] = resizeLayoutMax <= 50,
                ["resize_items_source_not_recreated"] = rowsSourceSame,
                ["memory_combined_le_500mb"] = combinedBaseline <= 500,
                ["memory_growth_le_50mb"] = combinedAfter - combinedBaseline <= 50,
                ["memory_reloads_completed"] = reloadCyclesCompleted >= 2 && reloadDrainsCompleted,
                ["idle_cpu_le_2pct"] = idleCpu <= 2.0,
                ["scroll_cpu_le_100pct"] = ((double)((Dictionary<string, object?>)metrics["catalog_scroll"]!)["cpu_percent_one_core"]!) <= 100.0,
                ["input_samples_ge_10"] = Convert.ToInt32(((Dictionary<string, object?>)metrics["input_to_state"]!)["count"]) >= 10,
                ["scroll_samples_ge_60"] = Convert.ToInt32(scrollStats["count"]) >= 60,
                ["journal_drain_completed"] = drainCompleted,
                ["journal_burst_samples_ge_10"] = drainIntervals.Count >= 10,
                ["journal_scroll_samples_ge_30"] = journalScroller is not null && journalScrollIntervals.Count >= 30,
                ["resize_samples_ge_60"] = resizeStep >= 60 && layoutTimes.Count >= 1
            };
            metrics["gates"] = gates;
            if (sensitivityMode)
            {
                bool detected;
                if (_args.PerfBlockAppRenderMs > 0)
                {
                    detected = scrollMax >= _args.PerfBlockAppRenderMs - 5;
                    metrics["sensitivity"] = new Dictionary<string, object?>
                    {
                        ["kind"] = "block_app_render",
                        ["block_ms"] = _args.PerfBlockAppRenderMs,
                        ["app_render_tick_max_gap_ms"] = Math.Round(scrollMax, 3),
                        ["os_ticker_continued_max_ms"] = ticker.MaxIntervalMs,
                        ["detected_render_stop"] = detected
                    };
                }
                else
                {
                    bool inputDetected = inputMedian >= _args.PerfInjectStallMs - 5;
                    detected = inputDetected;
                    metrics["sensitivity"] = new Dictionary<string, object?>
                    {
                        ["kind"] = "inject_stall",
                        ["inject_ms"] = _args.PerfInjectStallMs,
                        ["input_to_state_median_ms"] = Math.Round(inputMedian, 3),
                        ["input_to_state_p95_ms"] = Math.Round(inputP95, 3),
                        ["detected_input_delay"] = inputDetected,
                        ["detected"] = detected
                    };
                }
                exitCode = detected ? 0 : 1;
            }
            else
            {
                bool all = gates.Values.All(v => v is true);
                metrics["all_gates_pass"] = all;
                exitCode = all ? 0 : 1;
            }
        }
        catch (Exception ex)
        {
            metrics["error"] = ex.ToString();
            exitCode = 2;
        }
        finally
        {
            ticker.Stop();
        }
        string directory = Path.GetDirectoryName(Path.GetFullPath(path)) ?? ".";
        Directory.CreateDirectory(directory);
        File.WriteAllText(path, JsonSerializer.Serialize(metrics, new JsonSerializerOptions { WriteIndented = true }));
        Console.WriteLine($"PERF written={path} exit={exitCode}");
        ShutdownWith(exitCode);
    }

    private static Dictionary<string, object?> resizeWorkStats(Dictionary<string, object?> resizeStats) =>
        (Dictionary<string, object?>)resizeStats["request_work"]!;

    private static List<string> NativeModules()
    {
        var result = new List<string>();
        try
        {
            foreach (ProcessModule module in Process.GetCurrentProcess().Modules)
            {
                string name = module.ModuleName ?? "";
                if (name.Contains("Avalonia", StringComparison.OrdinalIgnoreCase) ||
                    name.Contains("Skia", StringComparison.OrdinalIgnoreCase) ||
                    name.Contains("coreclr", StringComparison.OrdinalIgnoreCase) ||
                    name.Contains("hostfxr", StringComparison.OrdinalIgnoreCase))
                    result.Add(name);
            }
        }
        catch (Exception) { }
        return result.Distinct().OrderBy(x => x).ToList();
    }

    private static string DetectGraphicsBackend()
    {
        try
        {
            var locatorType = Type.GetType("Avalonia.AvaloniaLocator, Avalonia.Base");
            var current = locatorType?.GetProperty("Current")?.GetValue(null);
            if (current is null) return "unavailable";
            var getService = current.GetType().GetMethod("GetService", new[] { typeof(Type) });
            var graphicsType = Type.GetType("Avalonia.Platform.IPlatformGraphics, Avalonia.Base");
            if (getService is null || graphicsType is null) return "unavailable";
            var service = getService.Invoke(current, new object?[] { graphicsType });
            return service?.GetType().FullName ?? "not-registered";
        }
        catch (Exception)
        {
            return "unavailable";
        }
    }
}

internal sealed class DisplayRefreshTicker
{
    private delegate int OutputCallback(IntPtr link, IntPtr inNow, IntPtr inOutputTime,
        ulong flagsIn, out ulong flagsOut, IntPtr context);

    [DllImport("/System/Library/Frameworks/CoreVideo.framework/CoreVideo")]
    private static extern int CVDisplayLinkCreateWithActiveCGDisplays(out IntPtr displayLink);
    [DllImport("/System/Library/Frameworks/CoreVideo.framework/CoreVideo")]
    private static extern int CVDisplayLinkSetOutputCallback(IntPtr link, OutputCallback callback, IntPtr userInfo);
    [DllImport("/System/Library/Frameworks/CoreVideo.framework/CoreVideo")]
    private static extern int CVDisplayLinkStart(IntPtr link);
    [DllImport("/System/Library/Frameworks/CoreVideo.framework/CoreVideo")]
    private static extern int CVDisplayLinkStop(IntPtr link);
    [DllImport("/System/Library/Frameworks/CoreVideo.framework/CoreVideo")]
    private static extern void CVDisplayLinkRelease(IntPtr link);

    private IntPtr _link;
    private OutputCallback? _callback;
    private readonly object _lock = new();
    private readonly List<long> _ticks = new();
    private bool _running;
    private string _error = "";

    public double MaxIntervalMs { get; private set; }

    public bool TryStart()
    {
        if (!OperatingSystem.IsMacOS())
        {
            _error = "CVDisplayLink is available on macOS only";
            return false;
        }
        try
        {
            int rc = CVDisplayLinkCreateWithActiveCGDisplays(out _link);
            if (rc != 0 || _link == IntPtr.Zero)
            {
                _error = "CVDisplayLinkCreateWithActiveCGDisplays failed: " + rc;
                return false;
            }
            _callback = OnTick;
            rc = CVDisplayLinkSetOutputCallback(_link, _callback, IntPtr.Zero);
            if (rc != 0)
            {
                _error = "CVDisplayLinkSetOutputCallback failed: " + rc;
                return false;
            }
            rc = CVDisplayLinkStart(_link);
            if (rc != 0)
            {
                _error = "CVDisplayLinkStart failed: " + rc;
                return false;
            }
            _running = true;
            return true;
        }
        catch (Exception ex)
        {
            _error = ex.GetType().Name + ": " + ex.Message;
            return false;
        }
    }

    private int OnTick(IntPtr link, IntPtr inNow, IntPtr inOutputTime, ulong flagsIn, out ulong flagsOut, IntPtr context)
    {
        flagsOut = 0;
        lock (_lock) _ticks.Add(Stopwatch.GetTimestamp());
        return 0;
    }

    public void Stop()
    {
        if (_running && _link != IntPtr.Zero)
        {
            try { CVDisplayLinkStop(_link); } catch (Exception) { }
            try { CVDisplayLinkRelease(_link); } catch (Exception) { }
            _link = IntPtr.Zero;
            _running = false;
        }
    }

    public Dictionary<string, object?> Stats()
    {
        List<long> ticks;
        lock (_lock) ticks = _ticks.ToList();
        var intervals = new List<double>();
        for (int i = 1; i < ticks.Count; i++)
            intervals.Add((ticks[i] - ticks[i - 1]) / (double)Stopwatch.Frequency * 1000.0);
        MaxIntervalMs = intervals.Count > 0 ? Math.Round(intervals.Max(), 3) : 0;
        var stats = MainWindowStats.Stats(intervals);
        stats["ticks"] = intervals.Count;
        stats["available"] = string.IsNullOrEmpty(_error);
        if (!string.IsNullOrEmpty(_error)) stats["error"] = _error;
        return stats;
    }
}

internal static class MainWindowStats
{
    public static Dictionary<string, object?> Stats(IEnumerable<double> source)
    {
        var values = source.Where(v => double.IsFinite(v) && v >= 0).OrderBy(v => v).ToList();
        if (values.Count == 0)
            return new Dictionary<string, object?> { ["count"] = 0, ["p50_ms"] = 0.0, ["p95_ms"] = 0.0, ["max_ms"] = 0.0, ["mean_ms"] = 0.0, ["min_ms"] = 0.0 };
        double P(double q)
        {
            int idx = (int)Math.Ceiling(q * values.Count) - 1;
            return values[Math.Clamp(idx, 0, values.Count - 1)];
        }
        return new Dictionary<string, object?>
        {
            ["count"] = values.Count,
            ["min_ms"] = Math.Round(values[0], 3),
            ["p50_ms"] = Math.Round(P(0.50), 3),
            ["p95_ms"] = Math.Round(P(0.95), 3),
            ["max_ms"] = Math.Round(values[^1], 3),
            ["mean_ms"] = Math.Round(values.Average(), 3)
        };
    }
}
