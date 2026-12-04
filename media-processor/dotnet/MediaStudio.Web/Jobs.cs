using System.Collections.Concurrent;
using System.Threading.Channels;

namespace MediaStudio.Web;

/// <summary>A private temporary folder, deleted on Dispose.</summary>
public sealed class TempDir(string path) : IDisposable
{
    public string Path { get; } = path;
    public string File(string name) => System.IO.Path.Combine(Path, name);

    /// <summary>Removes this folder's location from a message, so server paths never reach the client.</summary>
    public string Clean(string message) =>
        message.Replace(Path + System.IO.Path.DirectorySeparatorChar, "").Replace(Path, "");

    public void Dispose()
    {
        try { Directory.Delete(Path, recursive: true); } catch (IOException) { } catch (UnauthorizedAccessException) { }
    }
}

/// <summary>Temp storage and a cap on how many images are processed at once.</summary>
public sealed class Workspace
{
    private readonly string _root = Path.Combine(Path.GetTempPath(), "mediastudio-web");
    private readonly SemaphoreSlim _imageSlots = new(Math.Max(2, Environment.ProcessorCount));

    public Workspace()
    {
        // Leftovers from a previous run of this server.
        if (Directory.Exists(_root)) new TempDir(_root).Dispose();
        Directory.CreateDirectory(_root);
    }

    public TempDir CreateTemp()
    {
        var dir = Path.Combine(_root, Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(dir);
        return new TempDir(dir);
    }

    public async Task RunImageAsync(Action work, CancellationToken ct)
    {
        await _imageSlots.WaitAsync(ct);
        try { await Task.Run(work, ct); }
        finally { _imageSlots.Release(); }
    }
}

public enum JobState { Queued, Running, Done, Failed, Cancelled }

public sealed class VideoJob
{
    public required string Id { get; init; }
    public required TempDir Dir { get; init; }
    public required string InputPath { get; init; }
    public required string OutputPath { get; init; }
    public required string Pipeline { get; init; }
    public required string OriginalName { get; init; }
    public required MediaInfo Info { get; init; }
    public CancellationTokenSource Cancel { get; } = new();
    public DateTime Created { get; } = DateTime.UtcNow;

    public volatile JobState State = JobState.Queued;
    public long Done;
    public long Total;
    public string? Error;
    public DateTime? Started;
    public DateTime? Finished;

    public object ToStatus()
    {
        var elapsed = ((Finished ?? DateTime.UtcNow) - (Started ?? DateTime.UtcNow)).TotalSeconds;
        var done = Interlocked.Read(ref Done);
        return new
        {
            id = Id,
            state = State.ToString().ToLowerInvariant(),
            done,
            total = Math.Max(Interlocked.Read(ref Total), done),
            fps = elapsed > 0 ? Math.Round(done / elapsed, 1) : 0,
            error = Error,
            width = Info.Width,
            height = Info.Height,
            hasAudio = Info.HasAudio,
            pipeline = Pipeline,
        };
    }
}

/// <summary>
/// Queue of video jobs, processed in the background a few at a time,
/// plus a sweep that deletes old results.
/// </summary>
public sealed class JobStore(Limits limits, ILogger<JobStore> log) : BackgroundService
{
    private readonly ConcurrentDictionary<string, VideoJob> _jobs = new();
    private readonly Channel<VideoJob> _queue = Channel.CreateUnbounded<VideoJob>();

    public bool HasRoom => _jobs.Values.Count(j => j.State is JobState.Queued or JobState.Running) < limits.MaxQueuedJobs;

    public VideoJob Enqueue(TempDir dir, string input, string pipeline, string originalName, MediaInfo info)
    {
        var job = new VideoJob
        {
            Id = Guid.NewGuid().ToString("N"),
            Dir = dir,
            InputPath = input,
            OutputPath = dir.File("output.mp4"),
            Pipeline = pipeline,
            OriginalName = originalName,
            Info = info,
            Total = info.Frames,
        };
        _jobs[job.Id] = job;
        _queue.Writer.TryWrite(job);
        return job;
    }

    public VideoJob? Get(string id) => _jobs.GetValueOrDefault(id);

    /// <summary>Cancels a running job, or deletes a finished one.</summary>
    public bool Remove(string id)
    {
        if (!_jobs.TryGetValue(id, out var job)) return false;
        job.Cancel.Cancel();
        if (job.State is not JobState.Running && _jobs.TryRemove(id, out _)) job.Dir.Dispose();
        return true;
    }

    protected override Task ExecuteAsync(CancellationToken stop)
    {
        var workers = Enumerable.Range(0, Math.Max(1, limits.ConcurrentVideos)).Select(_ => Task.Run(() => WorkAsync(stop), stop));
        return Task.WhenAll(workers.Append(SweepAsync(stop)));
    }

    private async Task WorkAsync(CancellationToken stop)
    {
        await foreach (var job in _queue.Reader.ReadAllAsync(stop))
        {
            if (job.Cancel.IsCancellationRequested) continue;
            job.State = JobState.Running;
            job.Started = DateTime.UtcNow;
            using var linked = CancellationTokenSource.CreateLinkedTokenSource(job.Cancel.Token, stop);
            try
            {
                // Blocking native call: runs on this worker's thread pool thread.
                MediaEngine.ProcessVideo(job.InputPath, job.OutputPath, job.Pipeline, limits.ThreadsPerVideo,
                    (done, total) =>
                    {
                        Interlocked.Exchange(ref job.Done, done);
                        Interlocked.Exchange(ref job.Total, total);
                    },
                    linked.Token);
                job.State = JobState.Done;
            }
            catch (MediaException ex) when (ex.Cancelled)
            {
                job.State = JobState.Cancelled;
            }
            catch (MediaException ex)
            {
                job.Error = job.Dir.Clean(ex.Message);
                job.State = JobState.Failed;
                log.LogWarning("Video job {Id} failed: {Error}", job.Id, ex.Message);
            }
            job.Finished = DateTime.UtcNow;
            TryDelete(job.InputPath); // only the result is needed from here on
            if (job.State is JobState.Cancelled && _jobs.TryRemove(job.Id, out _)) job.Dir.Dispose();
        }
    }

    private async Task SweepAsync(CancellationToken stop)
    {
        using var timer = new PeriodicTimer(TimeSpan.FromMinutes(1));
        while (await timer.WaitForNextTickAsync(stop))
        {
            var cutoff = DateTime.UtcNow.AddMinutes(-limits.KeepResultsMinutes);
            foreach (var job in _jobs.Values)
                if (job.Finished < cutoff && _jobs.TryRemove(job.Id, out _))
                    job.Dir.Dispose();
        }
    }

    private static void TryDelete(string path)
    {
        try { File.Delete(path); } catch (IOException) { }
    }
}
