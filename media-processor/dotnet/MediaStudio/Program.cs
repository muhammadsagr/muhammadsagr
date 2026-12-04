using System.Diagnostics;
using MediaStudio;

return Cli.Run(args);

internal static class Cli
{
    private static readonly string[] ImageExtensions = [".png", ".jpg", ".jpeg", ".bmp", ".ppm", ".pnm", ".webp", ".tif", ".tiff", ".gif"];

    public static int Run(string[] args)
    {
        try
        {
            if (args.Length == 0) return Interactive();
            return Dispatch(args);
        }
        catch (DllNotFoundException ex)
        {
            Ui.Error("The native library 'mediacore' was not found. Build it first with CMake (see README).");
            Ui.Dim(ex.Message);
            return 1;
        }
        catch (MediaException ex) when (ex.Cancelled)
        {
            Ui.Warn("Cancelled: " + ex.Message);
            return 130;
        }
        catch (MediaException ex)
        {
            Ui.Error(ex.Message);
            return 1;
        }
        catch (UsageException ex)
        {
            Ui.Error(ex.Message);
            Console.WriteLine();
            Usage();
            return 2;
        }
    }

    private static int Dispatch(string[] args)
    {
        var opts = Options.Parse(args.Skip(1));
        switch (args[0].ToLowerInvariant())
        {
            case "filters": ListFilters(); return 0;
            case "info":    Info(opts.Need(0, "file")); return 0;
            case "image":   Image(opts.Need(0, "input"), opts.Need(1, "output"), opts.Need(2, "pipeline")); return 0;
            case "video":   Video(opts.Need(0, "input"), opts.Need(1, "output"), opts.Need(2, "pipeline"), opts.Int("threads", 0)); return 0;
            case "batch":   return Batch(opts.Need(0, "input folder"), opts.Need(1, "output folder"), opts.Need(2, "pipeline"),
                                         opts.Value("format"), opts.Int("parallel", Environment.ProcessorCount));
            case "help": case "--help": case "-h": Usage(); return 0;
            default: throw new UsageException($"unknown command '{args[0]}'");
        }
    }

    // ------------------------------------------------------------- commands

    private static void ListFilters()
    {
        Ui.Title($"Filters (mediacore {MediaEngine.Version})");
        foreach (var f in MediaEngine.Filters())
        {
            var param = f.HasParam ? $"{f.Default,6}  [{f.Min} .. {f.Max}]" : "";
            Console.WriteLine($"  {f.Name,-11} {f.Description,-50} {param}");
        }
        Console.WriteLine();
        Ui.Title("Presets (use as @name)");
        foreach (var (name, p) in Presets.All)
            Console.WriteLine($"  @{name,-10} {p.Description,-32} {p.Pipeline}");
        Console.WriteLine();
        Ui.Dim("Example pipeline:  \"grayscale,blur:2,contrast:1.4\"   or   \"@vintage,sharpen:0.5\"");
    }

    private static void Info(string path)
    {
        RequireFile(path);
        var i = MediaEngine.Probe(path);
        Ui.Title(Path.GetFileName(path));
        Console.WriteLine($"  Size      {i.Width} x {i.Height}");
        if (i.Duration > 0)
        {
            Console.WriteLine($"  Duration  {TimeSpan.FromSeconds(i.Duration):hh\\:mm\\:ss\\.ff}");
            Console.WriteLine($"  Frames    {i.Frames}  @ {i.Fps:0.###} fps");
            Console.WriteLine($"  Audio     {(i.HasAudio ? "yes" : "no")}");
        }
        else Console.WriteLine("  Type      still image");
    }

    private static void Image(string input, string output, string pipeline)
    {
        RequireFile(input);
        var expanded = PreparePipeline(pipeline);
        EnsureParent(output);
        var sw = Stopwatch.StartNew();
        MediaEngine.ProcessImage(input, output, expanded);
        Ui.Ok($"Saved {output}  ({sw.ElapsedMilliseconds} ms)");
    }

    private static void Video(string input, string output, string pipeline, int threads)
    {
        RequireFile(input);
        var expanded = PreparePipeline(pipeline);
        EnsureParent(output);
        var info = MediaEngine.Probe(input);
        Ui.Dim($"{info.Width}x{info.Height}, ~{info.Frames} frames @ {info.Fps:0.##} fps, audio: {(info.HasAudio ? "yes" : "no")}");
        Ui.Dim($"Threads: {(threads > 0 ? threads : Environment.ProcessorCount)}   (Ctrl+C to cancel)");

        using var cts = new CancellationTokenSource();
        ConsoleCancelEventHandler onCancel = (_, e) => { e.Cancel = true; cts.Cancel(); };
        Console.CancelKeyPress += onCancel;
        try
        {
            var bar = new ProgressBar();
            MediaEngine.ProcessVideo(input, output, expanded, threads, bar.Report, cts.Token);
            bar.Finish();
            Ui.Ok($"Saved {output}");
        }
        finally
        {
            Console.CancelKeyPress -= onCancel;
        }
    }

    private static int Batch(string inputDir, string outputDir, string pipeline, string? format, int parallel)
    {
        if (!Directory.Exists(inputDir)) throw new UsageException($"folder not found: {inputDir}");
        var expanded = PreparePipeline(pipeline);
        if (format is not null) format = "." + format.TrimStart('.').ToLowerInvariant();

        var files = Directory.EnumerateFiles(inputDir)
            .Where(f => ImageExtensions.Contains(Path.GetExtension(f).ToLowerInvariant()))
            .OrderBy(f => f, StringComparer.OrdinalIgnoreCase)
            .ToList();
        if (files.Count == 0)
        {
            Ui.Warn("No images found in " + inputDir);
            return 0;
        }
        Directory.CreateDirectory(outputDir);
        Ui.Dim($"{files.Count} images, {Math.Max(1, parallel)} at a time");

        // The native library is thread-safe, so C# can fan out across files.
        int done = 0, failed = 0;
        var errors = new System.Collections.Concurrent.ConcurrentBag<string>();
        var sw = Stopwatch.StartNew();
        var bar = new ProgressBar();
        Parallel.ForEach(files, new ParallelOptions { MaxDegreeOfParallelism = Math.Max(1, parallel) }, file =>
        {
            var name = Path.GetFileNameWithoutExtension(file) + (format ?? Path.GetExtension(file));
            try
            {
                MediaEngine.ProcessImage(file, Path.Combine(outputDir, name), expanded);
            }
            catch (MediaException ex)
            {
                Interlocked.Increment(ref failed);
                errors.Add($"{Path.GetFileName(file)}: {ex.Message}");
            }
            bar.Report(Interlocked.Increment(ref done), files.Count);
        });
        bar.Finish();
        foreach (var e in errors) Ui.Error(e);
        Ui.Ok($"{files.Count - failed} of {files.Count} images saved to {outputDir} in {sw.Elapsed.TotalSeconds:0.0} s");
        return failed == 0 ? 0 : 1;
    }

    // ---------------------------------------------------------- interactive

    private static int Interactive()
    {
        Ui.Title($"MediaStudio {MediaEngine.Version} - C + C++ + C# image and video processor");
        while (true)
        {
            Console.WriteLine();
            Console.WriteLine("  1) List filters and presets");
            Console.WriteLine("  2) Process an image");
            Console.WriteLine("  3) Process a video");
            Console.WriteLine("  4) Process a folder of images");
            Console.WriteLine("  5) Show file information");
            Console.WriteLine("  0) Exit");
            var choice = Ask("Choose");
            if (choice is null || choice == "0") return 0;
            try
            {
                switch (choice)
                {
                    case "1": ListFilters(); break;
                    case "2": Image(AskReq("Input image"), AskReq("Output image"), AskReq("Pipeline")); break;
                    case "3": Video(AskReq("Input video"), AskReq("Output video"), AskReq("Pipeline"), 0); break;
                    case "4": Batch(AskReq("Input folder"), AskReq("Output folder"), AskReq("Pipeline"),
                                    NullIfEmpty(Ask("Output format (blank = keep)")), Environment.ProcessorCount); break;
                    case "5": Info(AskReq("File")); break;
                    default: Ui.Warn("Unknown choice"); break;
                }
            }
            catch (MediaException ex) when (!ex.Cancelled) { Ui.Error(ex.Message); }
            catch (MediaException ex) { Ui.Warn("Cancelled: " + ex.Message); }
            catch (UsageException ex) { Ui.Error(ex.Message); }
        }
    }

    private static string? Ask(string prompt)
    {
        Console.Write($"  {prompt}: ");
        return Console.ReadLine()?.Trim().Trim('"');
    }

    private static string AskReq(string prompt)
    {
        var v = Ask(prompt);
        return string.IsNullOrEmpty(v) ? throw new UsageException($"{prompt} is required") : v;
    }

    private static string? NullIfEmpty(string? s) => string.IsNullOrWhiteSpace(s) ? null : s;

    // -------------------------------------------------------------- helpers

    private static string PreparePipeline(string pipeline)
    {
        var expanded = Presets.Expand(pipeline);
        MediaEngine.ValidatePipeline(expanded);
        if (expanded != pipeline) Ui.Dim("Pipeline: " + expanded);
        return expanded;
    }

    private static void RequireFile(string path)
    {
        if (!File.Exists(path)) throw new UsageException($"file not found: {path}");
    }

    private static void EnsureParent(string path)
    {
        var dir = Path.GetDirectoryName(Path.GetFullPath(path));
        if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);
    }

    private static void Usage()
    {
        Console.WriteLine("""
            Usage: mediastudio <command> [arguments]

              filters                                   list filters and presets
              info   <file>                             size, duration, frames, audio
              image  <in> <out> <pipeline>              process one image
              video  <in> <out> <pipeline> [--threads N]  process a video (audio is kept)
              batch  <in-dir> <out-dir> <pipeline> [--format png] [--parallel N]
              (no command)                              interactive menu

            Pipeline examples:
              "grayscale"   "blur:3,sharpen:1"   "@vintage"   "@noir,pixelate:6"
            """);
    }
}

internal sealed class UsageException(string message) : Exception(message);

/// <summary>Positional arguments plus --name value options.</summary>
internal sealed class Options
{
    private readonly List<string> _positional = [];
    private readonly Dictionary<string, string> _named = new(StringComparer.OrdinalIgnoreCase);

    public static Options Parse(IEnumerable<string> args)
    {
        var o = new Options();
        using var e = args.GetEnumerator();
        while (e.MoveNext())
        {
            if (e.Current.StartsWith("--") && e.Current.Length > 2)
            {
                var key = e.Current[2..];
                o._named[key] = e.MoveNext() ? e.Current : throw new UsageException($"--{key} needs a value");
            }
            else o._positional.Add(e.Current);
        }
        return o;
    }

    public string Need(int index, string what) =>
        index < _positional.Count ? _positional[index] : throw new UsageException($"missing {what}");

    public string? Value(string name) => _named.GetValueOrDefault(name);

    public int Int(string name, int fallback) =>
        !_named.TryGetValue(name, out var v) ? fallback
        : int.TryParse(v, out var n) && n >= 0 ? n
        : throw new UsageException($"--{name} expects a whole number");
}

/// <summary>A thread-safe single-line progress bar.</summary>
internal sealed class ProgressBar
{
    private readonly Stopwatch _sw = Stopwatch.StartNew();
    private readonly object _lock = new();
    private readonly bool _interactive = !Console.IsOutputRedirected;
    private int _lastPercent = -1;
    private long _lastDone;

    public void Report(long done, long total)
    {
        lock (_lock)
        {
            _lastDone = done;
            double rate = done / Math.Max(_sw.Elapsed.TotalSeconds, 1e-6);
            int percent = total > 0 ? (int)(100 * Math.Min(done, total) / total) : -1;
            if (!_interactive)
            {
                // Plain log lines every 10% when output goes to a file or pipe.
                if (percent / 10 == _lastPercent / 10) return;
                _lastPercent = percent;
                Console.WriteLine($"  {percent}%  ({done}/{total})");
                return;
            }
            const int width = 30;
            string text;
            if (percent >= 0)
            {
                int fill = percent * width / 100;
                var eta = rate > 0 ? TimeSpan.FromSeconds((total - done) / rate) : TimeSpan.Zero;
                text = $"  [{new string('#', fill)}{new string('-', width - fill)}] {percent,3}%  {done}/{total}  {rate:0.0}/s  ETA {eta:mm\\:ss}";
            }
            else text = $"  {done} done  {rate:0.0}/s";
            Console.Write("\r" + text.PadRight(Math.Max(text.Length, WindowWidth() - 1)));
        }
    }

    private static int WindowWidth()
    {
        try { return Console.WindowWidth; } catch (IOException) { return 0; }
    }

    public void Finish()
    {
        lock (_lock)
        {
            if (_interactive && _lastDone > 0) Console.WriteLine();
            Console.WriteLine($"  Done in {_sw.Elapsed.TotalSeconds:0.0} s");
        }
    }
}

internal static class Ui
{
    private static void Write(ConsoleColor color, string text)
    {
        var old = Console.ForegroundColor;
        Console.ForegroundColor = color;
        Console.WriteLine(text);
        Console.ForegroundColor = old;
    }

    public static void Title(string t) => Write(ConsoleColor.Cyan, t);
    public static void Ok(string t) => Write(ConsoleColor.Green, "✔ " + t);
    public static void Warn(string t) => Write(ConsoleColor.Yellow, "! " + t);
    public static void Error(string t) => Write(ConsoleColor.Red, "✖ " + t);
    public static void Dim(string t) => Write(ConsoleColor.DarkGray, "  " + t);
}
