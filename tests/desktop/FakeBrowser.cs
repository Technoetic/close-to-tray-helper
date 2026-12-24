// A stand-in for the browser in the desktop tests. Compiled on the test machine by desktop.py:
//   <root>\Aside\Application\Aside.exe   product name "Aside"
//   <root>\cli\aside.exe                 product name "Aside CLI" (compiled with /define:CLI)
//
// It owns real top-level windows of class Chrome_WidgetWin_1 with the standard Windows frame, so the X and the
// minimize button are real caption buttons. It ends when its last window is destroyed. A second start opens one more
// window in the first process and ends, like Chromium.
//
// settings.ini next to the program (key=value lines) is read at start and again whenever it changes:
//   start_delay_ms    time before the first window appears (read at start)
//   windows           number of windows at start (read at start)
//   start_show        normal: ignore the requested show state, like a restored session; default: honour it
//   shared_mb         size of a pagefile-backed section that is kept committed and mapped
//   on_close          answer to WM_CLOSE: close | ask (stay open until told) | keep (close the window, not the process)
//   leave             any new value answers the open questions with "leave": those windows are destroyed
//   hittest_delay_ms  time every WM_NCHITTEST takes
//   block             "<id>:<ms>": a new id blocks the window thread once for that time
//
// events.log next to the program gets one line per event: <unix ms> <process id> <event> <details>
using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;

[assembly: AssemblyTitle("Fake browser for desktop tests")]
[assembly: AssemblyVersion("1.0.0.0")]
#if CLI
[assembly: AssemblyProduct("Aside CLI")]
#else
[assembly: AssemblyProduct("Aside")]
#endif

internal static class FakeBrowser
{
    private delegate IntPtr WndProc(IntPtr hwnd, uint msg, IntPtr wParam, IntPtr lParam);

    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    private struct WNDCLASSEX
    {
        public int cbSize;
        public uint style;
        public WndProc lpfnWndProc;
        public int cbClsExtra;
        public int cbWndExtra;
        public IntPtr hInstance;
        public IntPtr hIcon;
        public IntPtr hCursor;
        public IntPtr hbrBackground;
        public string lpszMenuName;
        public string lpszClassName;
        public IntPtr hIconSm;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct MSG
    {
        public IntPtr hwnd;
        public uint message;
        public IntPtr wParam;
        public IntPtr lParam;
        public uint time;
        public int x;
        public int y;
    }

    [DllImport("user32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern ushort RegisterClassEx(ref WNDCLASSEX wc);
    [DllImport("user32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern IntPtr CreateWindowEx(int exStyle, string cls, string title, uint style, int x, int y,
        int w, int h, IntPtr parent, IntPtr menu, IntPtr instance, IntPtr param);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    private static extern IntPtr DefWindowProc(IntPtr hwnd, uint msg, IntPtr wParam, IntPtr lParam);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    private static extern int GetMessage(out MSG msg, IntPtr hwnd, uint min, uint max);
    [DllImport("user32.dll")]
    private static extern bool TranslateMessage(ref MSG msg);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    private static extern IntPtr DispatchMessage(ref MSG msg);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    private static extern bool PostMessage(IntPtr hwnd, uint msg, IntPtr wParam, IntPtr lParam);
    [DllImport("user32.dll")]
    private static extern void PostQuitMessage(int code);
    [DllImport("user32.dll")]
    private static extern bool DestroyWindow(IntPtr hwnd);
    [DllImport("user32.dll")]
    private static extern bool ShowWindow(IntPtr hwnd, int cmd);
    [DllImport("user32.dll")]
    private static extern bool SetForegroundWindow(IntPtr hwnd);
    [DllImport("user32.dll")]
    private static extern IntPtr SetTimer(IntPtr hwnd, IntPtr id, uint ms, IntPtr proc);
    [DllImport("user32.dll")]
    private static extern bool KillTimer(IntPtr hwnd, IntPtr id);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    private static extern IntPtr LoadCursor(IntPtr instance, IntPtr name);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    private static extern IntPtr LoadIcon(IntPtr instance, IntPtr name);
    [DllImport("user32.dll")]
    private static extern bool SetProcessDPIAware();
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode)]
    private static extern IntPtr GetModuleHandle(string name);
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern IntPtr CreateFileMapping(IntPtr file, IntPtr attributes, uint protect, uint high, uint low, string name);
    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern IntPtr MapViewOfFile(IntPtr mapping, uint access, uint high, uint low, UIntPtr bytes);

    private const uint WM_DESTROY = 0x0002, WM_CLOSE = 0x0010, WM_NCHITTEST = 0x0084, WM_SYSCOMMAND = 0x0112, WM_TIMER = 0x0113;
    private const uint WM_NCLBUTTONDOWN = 0x00A1, WM_LBUTTONDOWN = 0x0201;
    private const uint WM_BLOCK = 0x8001, WM_NEWWINDOW = 0x8002, WM_LEAVE = 0x8003;
    private const uint WS_OVERLAPPEDWINDOW = 0x00CF0000;

    private static readonly int Pid = System.Diagnostics.Process.GetCurrentProcess().Id;
    private static readonly string Exe = Assembly.GetExecutingAssembly().Location;
    private static readonly string Folder = Path.GetDirectoryName(Exe);
    private static readonly object LogLock = new object();
    private static readonly List<IntPtr> Windows = new List<IntPtr>();
    private static readonly HashSet<IntPtr> Asking = new HashSet<IntPtr>();
    private static volatile Dictionary<string, string> _settings = new Dictionary<string, string>();
    private static volatile int _hitTestDelay;
    private static WndProc _browserProc, _controlProc;   // keep the delegates alive
    private static IntPtr _control;
    private static int _created;
    private static IntPtr _section;

    [STAThread]
    private static int Main(string[] args)
    {
        Log("start", Environment.CommandLine);
        _settings = ReadSettings() ?? _settings;
#if CLI
        Thread.Sleep(Number("cli_run_ms", 600000));
        Log("exit", "");
        return 0;
#else
        string key = Exe.ToLowerInvariant().Replace('\\', '/');
        bool first;
        using (var single = new Mutex(true, "Local\\FakeBrowser.Single." + key.GetHashCode().ToString("x"), out first))
        using (var again = new EventWaitHandle(false, EventResetMode.AutoReset, "Local\\FakeBrowser.Again." + key.GetHashCode().ToString("x")))
        {
            if (!first)
            {
                again.Set();
                Log("exit", "handed over to the first process");
                return 0;
            }
            Run(again);
            GC.KeepAlive(single);
        }
        return 0;
#endif
    }

    private static void Run(EventWaitHandle again)
    {
        SetProcessDPIAware();
        _browserProc = BrowserProc;
        _controlProc = ControlProc;
        Register("Chrome_WidgetWin_1", _browserProc);
        Register("FakeBrowserControl", _controlProc);
        _control = CreateWindowEx(0, "FakeBrowserControl", "", 0, 0, 0, 0, 0, new IntPtr(-3), IntPtr.Zero, IntPtr.Zero, IntPtr.Zero);
        ApplySettings(null);

        var opener = new Thread(() =>
        {
            while (true)
            {
                again.WaitOne();
                PostMessage(_control, WM_NEWWINDOW, IntPtr.Zero, IntPtr.Zero);
            }
        });
        opener.IsBackground = true;
        opener.Start();
        var watcher = new Thread(WatchSettings);
        watcher.IsBackground = true;
        watcher.Start();

        SetTimer(_control, new IntPtr(1), (uint)Math.Max(10, Number("start_delay_ms", 0)), IntPtr.Zero);
        MSG msg;
        while (GetMessage(out msg, IntPtr.Zero, 0, 0) > 0)
        {
            TranslateMessage(ref msg);
            DispatchMessage(ref msg);
        }
        Log("exit", "");
    }

    private static void Register(string name, WndProc proc)
    {
        var wc = new WNDCLASSEX();
        wc.cbSize = Marshal.SizeOf(typeof(WNDCLASSEX));
        wc.lpfnWndProc = proc;
        wc.hInstance = GetModuleHandle(null);
        wc.hCursor = LoadCursor(IntPtr.Zero, new IntPtr(32512));
        wc.hIcon = LoadIcon(IntPtr.Zero, new IntPtr(32512));
        wc.hbrBackground = new IntPtr(6);
        wc.lpszClassName = name;
        if (RegisterClassEx(ref wc) == 0) throw new InvalidOperationException("RegisterClassEx " + Marshal.GetLastWin32Error());
    }

    // Two columns on a 1024 x 768 screen, so the captions of two consecutive windows never cover each other.
    private static void OpenWindow()
    {
        int n = ++_created;
        int left = n % 2 == 1 ? 40 : 540;
        int top = 60 + 40 * ((n - 1) / 2 % 6);
        IntPtr h = CreateWindowEx(0, "Chrome_WidgetWin_1", "FakePage " + Pid + "-" + n, WS_OVERLAPPEDWINDOW,
            left, top, 460, 340, IntPtr.Zero, IntPtr.Zero, GetModuleHandle(null), IntPtr.Zero);
        if (h == IntPtr.Zero) throw new InvalidOperationException("CreateWindowEx " + Marshal.GetLastWin32Error());
        Windows.Add(h);
        // The first SW_SHOWDEFAULT honours the show state asked for by the starting program; SW_RESTORE never does.
        ShowWindow(h, Text("start_show", "normal") == "default" ? 10 : 9);
        if (Text("start_show", "normal") != "default") SetForegroundWindow(h);
        Log("window", h.ToInt64().ToString());
    }

    private static IntPtr ControlProc(IntPtr hwnd, uint msg, IntPtr wParam, IntPtr lParam)
    {
        switch (msg)
        {
            case WM_TIMER:
                KillTimer(hwnd, wParam);
                for (int i = 0; i < Number("windows", 1); i++) OpenWindow();
                return IntPtr.Zero;
            case WM_NEWWINDOW:
                OpenWindow();
                return IntPtr.Zero;
            case WM_BLOCK:
                Log("block", wParam.ToInt32().ToString());
                Thread.Sleep(wParam.ToInt32());
                Log("unblock", "");
                return IntPtr.Zero;
            case WM_LEAVE:
                foreach (IntPtr h in new List<IntPtr>(Asking)) DestroyWindow(h);
                return IntPtr.Zero;
        }
        return DefWindowProc(hwnd, msg, wParam, lParam);
    }

    private static IntPtr BrowserProc(IntPtr hwnd, uint msg, IntPtr wParam, IntPtr lParam)
    {
        switch (msg)
        {
            case WM_NCHITTEST:
                if (_hitTestDelay > 0) Thread.Sleep(_hitTestDelay);
                break;
            case WM_NCLBUTTONDOWN:
            case WM_LBUTTONDOWN:
                Log("press", hwnd.ToInt64().ToString());
                break;
            case WM_SYSCOMMAND:
                Log("syscommand", hwnd.ToInt64() + " " + (wParam.ToInt64() & 0xFFF0).ToString("x"));
                break;
            case WM_CLOSE:
                string answer = Text("on_close", "close");
                Log("close", hwnd.ToInt64() + " " + answer);
                if (answer == "ask") Asking.Add(hwnd);
                else DestroyWindow(hwnd);
                return IntPtr.Zero;
            case WM_DESTROY:
                Log("destroyed", hwnd.ToInt64().ToString());
                Windows.Remove(hwnd);
                Asking.Remove(hwnd);
                if (Windows.Count == 0 && Text("on_close", "close") != "keep") PostQuitMessage(0);
                return IntPtr.Zero;
        }
        return DefWindowProc(hwnd, msg, wParam, lParam);
    }

    private static void WatchSettings()
    {
        while (true)
        {
            Thread.Sleep(30);
            var next = ReadSettings();
            if (next == null) continue;
            var before = _settings;
            _settings = next;
            ApplySettings(before);
        }
    }

    // before is null at start.
    private static void ApplySettings(Dictionary<string, string> before)
    {
        int delay = Number("hittest_delay_ms", 0);
        if (delay != _hitTestDelay)
        {
            _hitTestDelay = delay;
            Log("hittest_delay", delay.ToString());
        }
        int mb = Number("shared_mb", 0);
        if (mb > 0 && _section == IntPtr.Zero)
        {
            ulong bytes = (ulong)mb << 20;
            _section = CreateFileMapping(new IntPtr(-1), IntPtr.Zero, 4, (uint)(bytes >> 32), (uint)bytes, null);
            IntPtr view = _section == IntPtr.Zero ? IntPtr.Zero : MapViewOfFile(_section, 2, 0, 0, UIntPtr.Zero);
            Log("shared", mb + " MB mapped=" + (view != IntPtr.Zero));
        }
        if (before == null) return;
        string old, now = Text("block", "");
        before.TryGetValue("block", out old);
        if (now != "" && now != (old ?? ""))
            PostMessage(_control, WM_BLOCK, new IntPtr(int.Parse(now.Split(':')[1], CultureInfo.InvariantCulture)), IntPtr.Zero);
        now = Text("leave", "");
        before.TryGetValue("leave", out old);
        if (now != "" && now != (old ?? "")) PostMessage(_control, WM_LEAVE, IntPtr.Zero, IntPtr.Zero);
    }

    private static string Text(string key, string fallback)
    {
        string v;
        return _settings.TryGetValue(key, out v) ? v : fallback;
    }

    private static int Number(string key, int fallback)
    {
        int n;
        return int.TryParse(Text(key, ""), NumberStyles.Integer, CultureInfo.InvariantCulture, out n) ? n : fallback;
    }

    private static Dictionary<string, string> ReadSettings()
    {
        try
        {
            var found = new Dictionary<string, string>();
            using (var fs = new FileStream(Path.Combine(Folder, "settings.ini"), FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete))
            using (var reader = new StreamReader(fs, Encoding.UTF8))
            {
                string line;
                while ((line = reader.ReadLine()) != null)
                {
                    int eq = line.IndexOf('=');
                    if (eq > 0) found[line.Substring(0, eq).Trim()] = line.Substring(eq + 1).Trim();
                }
            }
            return found;
        }
        catch (IOException) { return null; }
        catch (UnauthorizedAccessException) { return null; }
    }

    private static void Log(string what, string details)
    {
        long ms = (long)(DateTime.UtcNow - new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc)).TotalMilliseconds;
        byte[] line = new UTF8Encoding(false).GetBytes((ms + " " + Pid + " " + what + " " + details).TrimEnd() + "\n");
        lock (LogLock)
        {
            for (int attempt = 0; attempt < 50; attempt++)
            {
                try
                {
                    using (var fs = new FileStream(Path.Combine(Folder, "events.log"), FileMode.Append, FileAccess.Write, FileShare.Read | FileShare.Delete))
                        fs.Write(line, 0, line.Length);
                    return;
                }
                catch (IOException) { Thread.Sleep(10); }
            }
        }
    }
}
