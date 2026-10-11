using System.Text;
using System.Text.Json;

namespace YiLocal.Core;

/// <summary>Bounded, best-effort local connection history. Never serializes a profile or media payload.</summary>
internal sealed class SessionDiagnostics
{
    public const int MaximumBytes = 1024 * 1024;
    static readonly object gate = new();
    readonly string directory;
    readonly string session = Guid.NewGuid().ToString("N");
    readonly DeviceProfile profile;
    public static string DefaultDirectory => Path.Combine(DeviceProfile.SettingsDirectory, "diagnostics");
    public string LogPath => Path.Combine(directory, "connections.jsonl");

    public SessionDiagnostics(DeviceProfile profile, string? directory = null)
    { this.profile = profile; this.directory = directory ?? DefaultDirectory; }

    public void Write(string kind, int attempt, string stage, long elapsedMilliseconds, long frames = 0,
        Exception? error = null, Exception? transportError = null, long? lastPacketAgeMilliseconds = null,
        VideoFrame? previousFrame = null, VideoFrame? lastFrame = null, bool recording = false, string? captureMode = null)
    {
        try
        {
            // Only explicit diagnostic fields; no keys, authentication material, frame bytes or audio.
            var entry = new
            {
                utc = DateTimeOffset.UtcNow, process = Environment.ProcessId, session,
                camera = Safe(profile.Ip), kind, attempt, stage, elapsedMilliseconds, frames, recording, captureMode,
                error = Describe(error), transportError = Describe(transportError), lastPacketAgeMilliseconds,
                previousFrame = Stamp(previousFrame), lastFrame = Stamp(lastFrame)
            };
            byte[] line = Encoding.UTF8.GetBytes(JsonSerializer.Serialize(entry) + "\n");
            lock (gate)
            {
                Directory.CreateDirectory(directory);
                // Another app instance may write here too. Do not wait or interfere with streaming.
                using var writerLock = new FileStream(Path.Combine(directory, "connections.lock"),
                    FileMode.OpenOrCreate, FileAccess.Write, FileShare.None);
                if (File.Exists(LogPath) && new FileInfo(LogPath).Length + line.Length > MaximumBytes)
                    File.Move(LogPath, Path.Combine(directory, "connections.previous.jsonl"), true);
                using var file = new FileStream(LogPath, FileMode.Append, FileAccess.Write, FileShare.Read);
                file.Write(line);
            }
        }
        catch (Exception) { /* Diagnostic failure must never disconnect a camera or stop recording. */ }
    }

    object? Describe(Exception? error) => error is null ? null : new
    {
        type = error.GetType().Name, message = Safe(error.Message), code = error.HResult,
        innerType = error.InnerException?.GetType().Name, innerMessage = Safe(error.InnerException?.Message)
    };

    string? Safe(string? value)
    {
        if (value is null) return null;
        foreach (string? secret in new[] { profile.Password, profile.Uid })
            if (!string.IsNullOrEmpty(secret)) value = value.Replace(secret, "[redacted]", StringComparison.OrdinalIgnoreCase);
        return value.Length > 1024 ? value[..1024] : value;
    }

    static object? Stamp(VideoFrame? frame) => frame is null ? null : new
    {
        sequence = frame.Sequence, seconds = frame.Seconds, milliseconds = frame.Milliseconds,
        generation = frame.Generation, width = frame.Width, height = frame.Height, keyframe = frame.Keyframe
    };
}
