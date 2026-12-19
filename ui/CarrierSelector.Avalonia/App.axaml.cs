using Avalonia;
using Avalonia.Controls.ApplicationLifetimes;
using Avalonia.Markup.Xaml;

namespace CarrierSelector.Avalonia;

public partial class App : Application
{
    public override void Initialize()
    {
        AvaloniaXamlLoader.Load(this);
    }

    public override void OnFrameworkInitializationCompleted()
    {
        if (ApplicationLifetime is IClassicDesktopStyleApplicationLifetime desktop)
        {
            PrototypeArgs args;
            try
            {
                args = PrototypeArgs.Parse(Environment.GetCommandLineArgs().Skip(1).ToArray());
            }
            catch (Exception ex)
            {
                Console.Error.WriteLine(ex.Message);
                desktop.Shutdown(64);
                return;
            }
            desktop.MainWindow = new MainWindow(args);
        }
        base.OnFrameworkInitializationCompleted();
    }
}
