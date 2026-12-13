using System;
using System.IO;
using System.Reflection;
using System.Windows.Forms;

internal static class FlowClipInstaller
{
    [STAThread]
    private static int Main(string[] arguments)
    {
        bool quiet = arguments.Length == 1 && arguments[0] == "/quiet";
        if (arguments.Length != 0 && !quiet)
        {
            return 2;
        }

        try
        {
            string directory = Path.Combine(
                Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                "Programs", "FlowClip");
            Directory.CreateDirectory(directory);
            string application = Path.Combine(directory, "FlowClip.exe");
            InstallFile("FlowClip.Application", application);
            InstallFile("FlowClip.License", Path.Combine(directory, "LICENSE.txt"));
            InstallFile("FlowClip.PythonLicense", Path.Combine(directory, "Python-License.txt"));
            InstallFile("FlowClip.TclTkLicense", Path.Combine(directory, "Tcl-Tk-License.txt"));

            string programs = Environment.GetFolderPath(Environment.SpecialFolder.Programs);
            dynamic shell = Activator.CreateInstance(Type.GetTypeFromProgID("WScript.Shell"));
            dynamic shortcut = shell.CreateShortcut(Path.Combine(programs, "FlowClip.lnk"));
            shortcut.TargetPath = application;
            shortcut.WorkingDirectory = directory;
            shortcut.Description = "FlowClip Production assistant";
            shortcut.Save();

            if (!quiet)
            {
                MessageBox.Show("FlowClip was installed. Open it from the Start menu.", "FlowClip Setup",
                    MessageBoxButtons.OK, MessageBoxIcon.Information);
            }
            return 0;
        }
        catch (Exception error)
        {
            if (!quiet)
            {
                MessageBox.Show(error.Message, "FlowClip Setup", MessageBoxButtons.OK, MessageBoxIcon.Error);
            }
            return 1;
        }
    }

    private static void InstallFile(string resource, string destination)
    {
        string staged = destination + "." + Guid.NewGuid().ToString("N") + ".tmp";
        try
        {
            using (Stream source = Assembly.GetExecutingAssembly().GetManifestResourceStream(resource))
            {
                if (source == null)
                {
                    throw new InvalidDataException("A required installer payload is missing.");
                }
                using (FileStream output = new FileStream(staged, FileMode.CreateNew, FileAccess.Write))
                {
                    source.CopyTo(output);
                    output.Flush(true);
                }
            }
            if (File.Exists(destination))
            {
                File.Replace(staged, destination, null);
            }
            else
            {
                File.Move(staged, destination);
            }
        }
        finally
        {
            if (File.Exists(staged))
            {
                File.Delete(staged);
            }
        }
    }
}
