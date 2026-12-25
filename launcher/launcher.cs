// Silver Palace Assistant.exe：用附帶的 Python 打開輔助工具，然後自己結束。只用 Windows 內建的 .NET，不用另外安裝。
using System;
using System.Collections;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;

[assembly: AssemblyTitle("Silver Palace Assistant")]
[assembly: AssemblyProduct("Silver Palace Assistant")]
[assembly: AssemblyVersion("1.0.0.0")]

static class Launcher
{
    const string Title = "Silver Palace Assistant 開不起來";

    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    static extern int MessageBoxW(IntPtr owner, string text, string caption, uint type);

    static int Main()
    {
        try
        {
            // exe 有兩份：最上層一份，assistant 裡一份（桌面捷徑用）
            string root = AppDomain.CurrentDomain.BaseDirectory.TrimEnd('\\');
            if (!Directory.Exists(Path.Combine(root, "python")) && Path.GetFileName(root) == "assistant")
                root = Path.GetDirectoryName(root);
            string python = Path.Combine(root, "python\\pythonw.exe"), folder = Path.Combine(root, "assistant"), main = Path.Combine(folder, "sp_main.py");
            foreach (string f in new[] { python, main })
                if (!File.Exists(f))
                {
                    MessageBoxW(IntPtr.Zero, "少了必要的檔案：\n" + f + "\n\n請先把整個 zip 解壓縮（按右鍵選「解壓縮全部」），再打開解壓縮後的資料夾裡的 exe。\n不能只把 exe 拿出來用；想放桌面，請在程式的「介面設定」打開「桌面捷徑」。", Title, 0x10);
                    return 1;
                }
            var p = new ProcessStartInfo(python, "\"" + main + "\"") { WorkingDirectory = folder, UseShellExecute = false };
            foreach (string k in new ArrayList(p.EnvironmentVariables.Keys))
                if (k.StartsWith("PYTHON", StringComparison.OrdinalIgnoreCase))
                    p.EnvironmentVariables.Remove(k);          // 電腦上另外裝的 Python 不要影響這一份
            p.EnvironmentVariables["PYTHONNOUSERSITE"] = "1";
            Process.Start(p);
            return 0;
        }
        catch (Exception e)
        {
            MessageBoxW(IntPtr.Zero, e.Message, Title, 0x10);
            return 1;
        }
    }
}
