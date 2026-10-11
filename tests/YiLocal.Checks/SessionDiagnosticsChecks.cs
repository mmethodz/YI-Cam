using System.Text;
using System.Text.Json;
using System.Collections.Concurrent;
using YiLocal.Core;
using L = YiLocal.Core.Localization.Texts;

internal static class SessionDiagnosticsChecks
{
    static void Require(bool value, string message) { if (!value) throw new Exception(message); }

    public static async Task RunAsync()
    {
        string folder = Path.Combine(Path.GetTempPath(), "openyi-diagnostics-checks-" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(folder);
        try
        {
            var profile = new DeviceProfile { Ip = "127.0.0.35", Password = "DIAGNOSTICKEY01", Uid = "DO-NOT-LOG-UID" };
            var log = new SessionDiagnostics(profile, folder);
            var frame = new VideoFrame(Encoding.ASCII.GetBytes("DO-NOT-LOG-MEDIA"), 8, 1280, 720, 1791705659, 59967, true, 1, 78);
            var error = new IOException(profile.Password, new IOException(profile.Uid));
            log.Write("disconnected", 1, "streaming", 100, 8, error, error, 1, frame, frame with { Milliseconds = 60034 }, true, "Motion");
            string text = File.ReadAllText(log.LogPath);
            Require(!text.Contains(profile.Password) && !text.Contains(profile.Uid) && !text.Contains("DO-NOT-LOG-MEDIA")
                && !text.Contains(Convert.ToBase64String(frame.Data)), "Diagnostics exposed secrets or media.");
            using (var row = JsonDocument.Parse(text))
            {
                Require(row.RootElement.GetProperty("lastFrame").GetProperty("milliseconds").GetUInt32() == 60034,
                    "Raw frame clock was lost from diagnostics.");
                Require(row.RootElement.GetProperty("previousFrame").GetProperty("milliseconds").GetUInt32() == 59967,
                    "Previous frame clock was lost from diagnostics.");
                Require(row.RootElement.GetProperty("recording").GetBoolean()
                    && row.RootElement.GetProperty("captureMode").GetString() == "Motion", "Capture context was lost from diagnostics.");
            }
            // Rotation is bounded; a locked or unwritable destination cannot throw into a session.
            File.WriteAllBytes(log.LogPath, new byte[SessionDiagnostics.MaximumBytes]);
            log.Write("connecting", 2, "discovery", 0);
            Require(new FileInfo(log.LogPath).Length < SessionDiagnostics.MaximumBytes
                && new FileInfo(Path.Combine(folder, "connections.previous.jsonl")).Length == SessionDiagnostics.MaximumBytes,
                "Connection history did not rotate at its limit.");
            using (var held = new FileStream(Path.Combine(folder, "connections.lock"), FileMode.Open, FileAccess.Write, FileShare.None))
                log.Write("connecting", 3, "discovery", 0);
            string blocked = Path.Combine(folder, "not-a-directory"); File.WriteAllText(blocked, "");
            new SessionDiagnostics(profile, blocked).Write("connecting", 4, "discovery", 0);

            // Both supported timestamp encodings cross minute/hour boundaries without a reconnect.
            var uptime = new FrameClock();
            Require(uptime.Time(frame) == 0 && uptime.Time(frame with { Milliseconds = 60034 }) == 67,
                "Normal uptime minute rollover was rejected.");
            var wall = new FrameClock();
            Require(wall.Time(frame with { Seconds = 3599, Milliseconds = 967 }) == 0
                && wall.Time(frame with { Seconds = 3600, Milliseconds = 34 }) == 67,
                "Normal wall-clock hour rollover was rejected.");

            string sessionFolder = Path.Combine(folder, "session");
            await using var camera = new MultiCameraChecks.SimulatedCamera("127.0.0.35", "123456789012345", 0x35, "test", 60034);
            var firstFrame = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
            var retry = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
            var statuses = new ConcurrentQueue<string>();
            int connecting = 0;
            await using (var session = new CameraSession(new DeviceProfile
                { Ip = "127.0.0.35", Password = camera.Key, Uid = camera.Uid }, sessionFolder))
            {
                session.Frame += (_, _, _) => firstFrame.TrySetResult();
                session.Status += status =>
                {
                    statuses.Enqueue(status);
                    if (status == L.Get("ConnectingOverTheLAN") && Interlocked.Increment(ref connecting) == 2) retry.TrySetResult();
                };
                session.Start();
                await firstFrame.Task.WaitAsync(TimeSpan.FromSeconds(5));
                // The simulated camera sends only one frame. Arm after it, then disconnect before
                // any decode is needed; ConnectionEnded's motion reset must not hide the error.
                string unusedDecoder = Path.Combine(folder, "unused-decoder"); File.WriteAllText(unusedDecoder, "");
                session.StartRecording(Path.Combine(folder, "recording"), new(),
                    new RecordingOptions(Mode: CaptureMode.Motion), unusedDecoder);
                await camera.EndSessionAsync();
                await retry.Task.WaitAsync(TimeSpan.FromSeconds(8));
            }
            var rows = File.ReadAllLines(Path.Combine(sessionFolder, "connections.jsonl")).Select(line => JsonDocument.Parse(line)).ToList();
            try
            {
                var failure = rows.Select(r => r.RootElement).Single(r => r.GetProperty("kind").GetString() == "disconnected");
                Require(failure.GetProperty("error").GetProperty("message").GetString() == L.Get("CameraEndedTheSession"),
                    "Original session failure was not retained through the retry.");
                Require(failure.GetProperty("transportError").GetProperty("message").GetString() == L.Get("CameraEndedTheSession")
                    && failure.GetProperty("frames").GetInt64() == 1 && failure.GetProperty("lastPacketAgeMilliseconds").ValueKind == JsonValueKind.Number,
                    "Session diagnostics omitted transport or frame context.");
                Require(failure.GetProperty("recording").GetBoolean() && failure.GetProperty("captureMode").GetString() == "Motion",
                    "Disconnect lost the armed motion recording state.");
                var messages = statuses.ToArray();
                int disconnected = Array.FindIndex(messages, text => text.StartsWith("Disconnected: ", StringComparison.Ordinal));
                Require(disconnected >= 0 && messages[disconnected + 1] == L.Get("ConnectingOverTheLAN"),
                    "A motion reset overwrote the original disconnect reason before retry.");
                Require(rows.Last().RootElement.GetProperty("kind").GetString() == "stopped", "Normal session shutdown was not recorded.");
            }
            finally { foreach (var row in rows) row.Dispose(); }
        }
        finally { Microsoft.Data.Sqlite.SqliteConnection.ClearAllPools(); Directory.Delete(folder, true); }
        Console.WriteLine("Connection diagnostics retained a simulated peer-close error through retry, excluded credentials/media, tolerated write failures, and rotated within bounds; minute rollover checks passed.");
    }
}
