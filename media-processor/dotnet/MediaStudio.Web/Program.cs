using MediaStudio;
using MediaStudio.Web;
using Microsoft.AspNetCore.Http.Features;
using Microsoft.AspNetCore.StaticFiles;

var builder = WebApplication.CreateBuilder(args);
var limits = builder.Configuration.GetSection("MediaStudio").Get<Limits>() ?? new Limits();

builder.WebHost.ConfigureKestrel(k => k.Limits.MaxRequestBodySize = limits.MaxVideoBytes + 1024 * 1024);
builder.Services.Configure<FormOptions>(f => f.MultipartBodyLengthLimit = limits.MaxVideoBytes);
builder.Services.AddSingleton(limits);
builder.Services.AddSingleton<Workspace>();
builder.Services.AddSingleton<JobStore>();
builder.Services.AddHostedService(sp => sp.GetRequiredService<JobStore>());

var app = builder.Build();
app.UseDefaultFiles();
app.UseStaticFiles();

// Fail fast with a clear message if the C/C++ library is missing.
try
{
    app.Logger.LogInformation("mediacore {Version} loaded", MediaEngine.Version);
}
catch (DllNotFoundException)
{
    app.Logger.LogCritical("The native library 'mediacore' was not found. Build it with CMake first (see README).");
    return 1;
}

var api = app.MapGroup("/api");

api.MapGet("/info", (Limits l) => new
{
    version = MediaEngine.Version,
    filters = MediaEngine.Filters().Select(f => new { name = f.Name, description = f.Description, hasParam = f.HasParam, @default = f.Default, min = f.Min, max = f.Max }),
    presets = Presets.All.Select(p => new { name = p.Key, pipeline = p.Value.Pipeline, description = p.Value.Description }),
    imageFormats = Formats.ImageOutputs,
    maxImageMb = l.MaxImageBytes / (1024 * 1024),
    maxVideoMb = l.MaxVideoBytes / (1024 * 1024),
});

// Image: upload -> process -> the result comes back in the response.
api.MapPost("/image", async (HttpRequest request, Workspace workspace, Limits l, CancellationToken ct) =>
{
    var form = await request.ReadFormAsync(ct);
    var file = form.Files.GetFile("file");
    if (file is null || file.Length == 0) return Problem("لم تُرفع أي صورة");
    if (file.Length > l.MaxImageBytes) return Problem($"الصورة أكبر من {l.MaxImageBytes / (1024 * 1024)} ميغابايت");

    var inExt = Formats.Extension(file.FileName);
    if (!Formats.ImageInputs.Contains(inExt)) return Problem("صيغة الصورة غير مدعومة");
    var outExt = ((string?)form["format"])?.Trim().ToLowerInvariant() is { Length: > 0 } f ? f : "png";
    if (!Formats.ImageOutputs.Contains(outExt)) return Problem("صيغة الحفظ غير مدعومة");
    if (!TryPipeline(form["pipeline"], out var pipeline, out var error)) return Problem(error);

    using var dir = workspace.CreateTemp();
    var input = dir.File("input." + inExt);
    var output = dir.File("output." + outExt);
    await using (var fs = File.Create(input)) await file.CopyToAsync(fs, ct);

    try
    {
        await workspace.RunImageAsync(() => MediaEngine.ProcessImage(input, output, pipeline), ct);
    }
    catch (MediaException ex)
    {
        return Problem("تعذّرت معالجة الصورة: " + dir.Clean(ex.Message));
    }
    var bytes = await File.ReadAllBytesAsync(output, ct);
    return Results.File(bytes, Formats.ContentType(outExt), Formats.DownloadName(file.FileName, outExt));
});

// Video: upload -> background job; poll /api/jobs/{id} and download the result.
api.MapPost("/video", async (HttpRequest request, JobStore jobs, Workspace workspace, Limits l, CancellationToken ct) =>
{
    var form = await request.ReadFormAsync(ct);
    var file = form.Files.GetFile("file");
    if (file is null || file.Length == 0) return Problem("لم يُرفع أي فيديو");
    var ext = Formats.Extension(file.FileName);
    if (!Formats.VideoInputs.Contains(ext)) return Problem("صيغة الفيديو غير مدعومة");
    if (!TryPipeline(form["pipeline"], out var pipeline, out var error)) return Problem(error);
    if (!jobs.HasRoom) return Results.Json(new { error = "الخادم مشغول، حاول بعد قليل" }, statusCode: 429);

    var dir = workspace.CreateTemp();
    var input = dir.File("input." + ext);
    await using (var fs = File.Create(input)) await file.CopyToAsync(fs, ct);

    MediaInfo info;
    try
    {
        info = MediaEngine.Probe(input);
    }
    catch (MediaException ex)
    {
        dir.Dispose();
        return Problem("تعذّرت قراءة الفيديو: " + dir.Clean(ex.Message));
    }
    var job = jobs.Enqueue(dir, input, pipeline, file.FileName, info);
    return Results.Accepted($"/api/jobs/{job.Id}", job.ToStatus());
});

api.MapGet("/jobs/{id}", (string id, JobStore jobs) =>
    jobs.Get(id) is { } job ? Results.Ok(job.ToStatus()) : Results.NotFound());

api.MapGet("/jobs/{id}/result", (string id, JobStore jobs) =>
    jobs.Get(id) is { State: JobState.Done } job
        ? Results.File(job.OutputPath, "video/mp4", Formats.DownloadName(job.OriginalName, "mp4"), enableRangeProcessing: true)
        : Results.NotFound());

api.MapDelete("/jobs/{id}", (string id, JobStore jobs) =>
    jobs.Remove(id) ? Results.NoContent() : Results.NotFound());

app.Run();
return 0;

static IResult Problem(string message) => Results.BadRequest(new { error = message });

static bool TryPipeline(string? raw, out string pipeline, out string error)
{
    pipeline = error = "";
    if (string.IsNullOrWhiteSpace(raw)) { error = "اختر فلتراً واحداً على الأقل"; return false; }
    try
    {
        pipeline = Presets.Expand(raw);
        MediaEngine.ValidatePipeline(pipeline);
        return true;
    }
    catch (MediaException ex)
    {
        error = ex.Message;
        return false;
    }
}

namespace MediaStudio.Web
{
    public sealed class Limits
    {
        public long MaxImageBytes { get; set; } = 40L * 1024 * 1024;
        public long MaxVideoBytes { get; set; } = 500L * 1024 * 1024;
        public int MaxQueuedJobs { get; set; } = 8;
        public int ConcurrentVideos { get; set; } = 1;
        public int ThreadsPerVideo { get; set; } = 0; // 0 = all cores
        public int KeepResultsMinutes { get; set; } = 60;
    }

    internal static class Formats
    {
        public static readonly string[] ImageInputs = ["png", "jpg", "jpeg", "bmp", "webp", "gif", "tif", "tiff", "ppm"];
        public static readonly string[] ImageOutputs = ["png", "jpg", "webp", "bmp"];
        public static readonly string[] VideoInputs = ["mp4", "mov", "mkv", "webm", "avi", "m4v", "gif"];
        private static readonly FileExtensionContentTypeProvider Types = new();

        // Only the extension of the client's file name is ever used, never the name itself.
        public static string Extension(string fileName) =>
            Path.GetExtension(fileName).TrimStart('.').ToLowerInvariant();

        public static string ContentType(string ext) =>
            Types.TryGetContentType("x." + ext, out var type) ? type : "application/octet-stream";

        public static string DownloadName(string original, string ext)
        {
            var stem = Path.GetFileNameWithoutExtension(original);
            stem = new string(stem.Where(c => !Path.GetInvalidFileNameChars().Contains(c)).ToArray());
            return (string.IsNullOrWhiteSpace(stem) ? "media" : stem) + "-mediastudio." + ext;
        }
    }
}
