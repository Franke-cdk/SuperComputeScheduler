// Compile as a Windows GUI application. Only the bundled interpreter can be launched.
using System;
using System.IO;
using System.Diagnostics;
using System.Security.Cryptography;
using System.Windows.Forms;
using System.Reflection;

[assembly: AssemblyTitle("SuperComputeScheduler")]
[assembly: AssemblyProduct("SuperComputeScheduler")]
[assembly: AssemblyVersion("SCS_VERSION.0")]

internal static class Launcher {
    private static int Verify(string folder) {
        string manifest = Path.Combine(folder, "files.sha256");
        if (!File.Exists(manifest)) return 11;
        int count = 0;
        using (var digest = SHA256.Create()) {
            foreach (var row in File.ReadLines(manifest)) {
                if (row.Length < 67 || row.Substring(64, 2) != "  ") return 12;
                string target = Path.GetFullPath(Path.Combine(folder, row.Substring(66)));
                if (!target.StartsWith(folder, StringComparison.OrdinalIgnoreCase)) return 13;
                using (var file = File.OpenRead(target)) {
                    string hash = BitConverter.ToString(digest.ComputeHash(file)).Replace("-", "");
                    if (!hash.Equals(row.Substring(0,64), StringComparison.OrdinalIgnoreCase)) return 14;
                }
                count++;
            }
        }
        return count > 0 ? 0 : 15;
    }

    [STAThread]
    static int Main(string[] args) {
        string role = args.Length == 0 ? "--home" : args[0];
        bool checking = role == "--verify" || role == "--self-test";
        try {
            string folder = AppDomain.CurrentDomain.BaseDirectory;
            if (role == "--verify") return Verify(folder);
            if (args.Length > 1 || Array.IndexOf(new[] {
                "--home","--client","--server","--lab","--results","--pool","--self-test"
            }, role) < 0) return 2;
            string runtime = Path.Combine(folder, "runtime");
            string python = Path.Combine(runtime, checking ? "python.exe" : "pythonw.exe");
            if (!File.Exists(Path.Combine(folder, "scs", "launcher.py"))) throw new FileNotFoundException();
            string cmd = checking ? "-B -E -s -m scs demo --neural"
                                  : "-B -E -s -m scs.launcher --windowed " + role;
            var task = new ProcessStartInfo(python, cmd);
            task.WorkingDirectory = folder;
            task.UseShellExecute = false;
            task.CreateNoWindow = true;
            foreach (string name in new[]{"PYTHONHOME","PYTHONPATH","TCL_LIBRARY","TK_LIBRARY","TCLLIBPATH"})
                task.EnvironmentVariables.Remove(name);
            task.EnvironmentVariables["PYTHONNOUSERSITE"] = "1";
            using (var process = Process.Start(task)) {
                if (process == null) return 3;
                if (!checking) return 0;
                process.WaitForExit();
                return process.ExitCode;
            }
        } catch (Exception) {
            if (!checking) MessageBox.Show("无法启动。请完整解压便携包，或使用安装程序修复。", "SuperComputeScheduler",
                MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 10;
        }
    }
}
