using System.Text;
using System.Runtime.InteropServices;

namespace MediaStudio;

public sealed record FilterInfo(string Name, string Description, bool HasParam, float Default, float Min, float Max);

public sealed record MediaInfo(int Width, int Height, double Fps, long Frames, double Duration, bool HasAudio);

public sealed class MediaException(int code, string message) : Exception(message)
{
    public int Code { get; } = code;
    public bool Cancelled => Code == MediaEngine.Cancelled;
}

/// <summary>Managed, exception-based wrapper around the native library.</summary>
public static class MediaEngine
{
    public const int Cancelled = -8;
    private const int ErrLen = 1024;

    public static string Version => Marshal.PtrToStringUTF8(Native.mp_version()) ?? "?";

    public static IReadOnlyList<FilterInfo> Filters()
    {
        var list = new List<FilterInfo>();
        int count = Native.mp_filter_count();
        for (int i = 0; i < count; i++)
        {
            Native.mp_filter_get(i, out var name, out var desc, out var hasParam, out var def, out var min, out var max);
            list.Add(new FilterInfo(Marshal.PtrToStringUTF8(name)!, Marshal.PtrToStringUTF8(desc)!, hasParam != 0, def, min, max));
        }
        return list;
    }

    public static void ValidatePipeline(string pipeline)
    {
        var err = new byte[ErrLen];
        Check(Native.mp_validate_pipeline(pipeline, err, err.Length), err);
    }

    public static MediaInfo Probe(string path)
    {
        var err = new byte[ErrLen];
        Check(Native.mp_media_info(path, out var w, out var h, out var fps, out var frames, out var duration, out var audio,
            err, err.Length), err);
        return new MediaInfo(w, h, fps, frames, duration, audio != 0);
    }

    public static void ProcessImage(string input, string output, string pipeline)
    {
        var err = new byte[ErrLen];
        Check(Native.mp_process_image(input, output, pipeline, err, err.Length), err);
    }

    /// <summary>Runs on the calling thread; progress is reported on the same thread.</summary>
    public static void ProcessVideo(string input, string output, string pipeline, int threads = 0,
        Action<long, long>? progress = null, CancellationToken cancel = default)
    {
        var err = new byte[ErrLen];
        // The delegate must stay alive for the whole native call.
        Native.ProgressCallback callback = (done, total, _) =>
        {
            progress?.Invoke(done, total);
            return cancel.IsCancellationRequested ? 1 : 0;
        };
        int rc = Native.mp_process_video(input, output, pipeline, threads, callback, IntPtr.Zero, err, err.Length);
        GC.KeepAlive(callback);
        Check(rc, err);
    }

    private static void Check(int rc, byte[] err)
    {
        if (rc == 0) return;
        int len = Array.IndexOf(err, (byte)0);
        string message = Encoding.UTF8.GetString(err, 0, len < 0 ? err.Length : len);
        if (message.Length == 0) message = Marshal.PtrToStringUTF8(Native.mp_status_message(rc)) ?? "error";
        throw new MediaException(rc, message);
    }
}
