using System;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Text;
using System.Windows.Forms;

[assembly: AssemblyTitle("Paraskeva Alert")]
[assembly: AssemblyProduct("Paraskeva Alert")]

internal static class Launcher
{
    // Windows CreateProcess command-line quoting (including trailing backslashes).
    private static string Quote(string value)
    {
        var quoted = new StringBuilder("\"");
        int slashes = 0;
        foreach (char ch in value)
        {
            if (ch == '\\') { slashes++; continue; }
            if (ch == '"') quoted.Append('\\', slashes + 1);
            quoted.Append('\\', slashes);
            quoted.Append(ch);
            slashes = 0;
        }
        quoted.Append('\\', slashes * 2);
        return quoted.Append('"').ToString();
    }

    [STAThread]
    private static int Main(string[] args)
    {
        try
        {
            string directory = AppDomain.CurrentDomain.BaseDirectory;
            string executable = Path.Combine(directory, "runtime", "pythonw.exe");
            string script = Path.Combine(directory, "app", "client.py");
            if (!File.Exists(executable) || !File.Exists(script))
                throw new FileNotFoundException("Не знайдено файли клієнта. Розпакуйте всю папку застосунку.");

            var command = new StringBuilder(Quote(script));
            foreach (string arg in args) command.Append(' ').Append(Quote(arg));
            var info = new ProcessStartInfo(executable, command.ToString());
            info.WorkingDirectory = directory;
            info.UseShellExecute = false;
            info.CreateNoWindow = true;
            info.EnvironmentVariables["PARASKEVA_INSTALL_DIR"] = directory;
            using (Process process = Process.Start(info))
            {
                process.WaitForExit();
                return process.ExitCode;
            }
        }
        catch (Exception error)
        {
            MessageBox.Show(error.Message, "Параскева · Сповіщення", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
    }
}
