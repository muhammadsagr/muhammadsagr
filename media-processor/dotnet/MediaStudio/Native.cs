using System.Reflection;
using System.Runtime.InteropServices;

namespace MediaStudio;

/// <summary>
/// P/Invoke declarations for the C API in native/include/mediacore.h.
/// The library itself is C++ (engine) on top of C (filters and codecs).
/// </summary>
internal static class Native
{
    private const string Lib = "mediacore";

    [UnmanagedFunctionPointer(CallingConvention.Cdecl)]
    internal delegate int ProgressCallback(long done, long total, IntPtr user);

    static Native()
    {
        // MEDIACORE_LIB lets you point at a library outside the app folder.
        NativeLibrary.SetDllImportResolver(typeof(Native).Assembly, Resolve);
    }

    private static IntPtr Resolve(string name, Assembly assembly, DllImportSearchPath? path)
    {
        if (name != Lib) return IntPtr.Zero;
        var custom = Environment.GetEnvironmentVariable("MEDIACORE_LIB");
        if (!string.IsNullOrEmpty(custom) && NativeLibrary.TryLoad(custom, out var handle)) return handle;
        return NativeLibrary.TryLoad(name, assembly, path, out handle) ? handle : IntPtr.Zero;
    }

    [DllImport(Lib, CallingConvention = CallingConvention.Cdecl)]
    internal static extern IntPtr mp_version();

    [DllImport(Lib, CallingConvention = CallingConvention.Cdecl)]
    internal static extern IntPtr mp_status_message(int status);

    [DllImport(Lib, CallingConvention = CallingConvention.Cdecl)]
    internal static extern int mp_filter_count();

    [DllImport(Lib, CallingConvention = CallingConvention.Cdecl)]
    internal static extern int mp_filter_get(int index, out IntPtr name, out IntPtr description,
        out int hasParam, out float defaultParam, out float minParam, out float maxParam);

    [DllImport(Lib, CallingConvention = CallingConvention.Cdecl)]
    internal static extern int mp_validate_pipeline(
        [MarshalAs(UnmanagedType.LPUTF8Str)] string pipeline,
        [Out] byte[] err, int errLen);

    [DllImport(Lib, CallingConvention = CallingConvention.Cdecl)]
    internal static extern int mp_media_info(
        [MarshalAs(UnmanagedType.LPUTF8Str)] string path,
        out int width, out int height, out double fps, out long frames, out double duration, out int hasAudio,
        [Out] byte[] err, int errLen);

    [DllImport(Lib, CallingConvention = CallingConvention.Cdecl)]
    internal static extern int mp_process_image(
        [MarshalAs(UnmanagedType.LPUTF8Str)] string input,
        [MarshalAs(UnmanagedType.LPUTF8Str)] string output,
        [MarshalAs(UnmanagedType.LPUTF8Str)] string pipeline,
        [Out] byte[] err, int errLen);

    [DllImport(Lib, CallingConvention = CallingConvention.Cdecl)]
    internal static extern int mp_process_video(
        [MarshalAs(UnmanagedType.LPUTF8Str)] string input,
        [MarshalAs(UnmanagedType.LPUTF8Str)] string output,
        [MarshalAs(UnmanagedType.LPUTF8Str)] string pipeline,
        int threads, ProgressCallback? progress, IntPtr user,
        [Out] byte[] err, int errLen);
}
