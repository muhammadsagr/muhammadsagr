namespace MediaStudio;

/// <summary>
/// Named looks built from the native filters. Use them in a pipeline with '@',
/// e.g. "@vintage" or "@noir,sharpen:0.5".
/// </summary>
public static class Presets
{
    public static readonly IReadOnlyDictionary<string, (string Pipeline, string Description)> All =
        new Dictionary<string, (string, string)>(StringComparer.OrdinalIgnoreCase)
        {
            ["vintage"]   = ("sepia:0.85,contrast:1.15,vignette:0.55,blur:1", "Old warm photograph"),
            ["noir"]      = ("grayscale,contrast:1.6,vignette:0.7",            "High-contrast black and white"),
            ["comic"]     = ("saturation:1.8,posterize:5,sharpen:1",           "Flat, punchy cartoon colors"),
            ["sketch"]    = ("grayscale,edges:1.5,invert",                     "Pencil drawing"),
            ["dream"]     = ("blur:3,brightness:20,saturation:1.3,vignette:0.3", "Soft and glowing"),
            ["cinematic"] = ("contrast:1.2,saturation:0.85,gamma:1.1,vignette:0.45", "Muted film look"),
        };

    /// <summary>Replaces every "@name" token with the preset's filters.</summary>
    public static string Expand(string pipeline)
    {
        var parts = pipeline.Split(',', StringSplitOptions.TrimEntries | StringSplitOptions.RemoveEmptyEntries)
            .Select(part =>
            {
                if (!part.StartsWith('@')) return part;
                var name = part[1..];
                return All.TryGetValue(name, out var preset)
                    ? preset.Pipeline
                    : throw new MediaException(-6, $"unknown preset '@{name}' (try: {string.Join(", ", All.Keys.Select(k => "@" + k))})");
            });
        return string.Join(',', parts);
    }
}
