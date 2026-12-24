// Behaviour of the real controller (AsideTrayContext) with real windows, on a desktop of its own.
// Every public method of Cases is one test; tests/test_controller.py turns each into a unittest case.
// What the helper would ask of the rest of the system goes through the class Outside of close-to-tray.ps1 and is
// replaced here, so no case starts a program other than its own test windows or depends on what the user does.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Windows.Forms;
using Microsoft.Win32;

namespace CloseToTrayHelper.Tests
{
    internal sealed class Failed : Exception
    {
        public Failed(string message) : base(message) { }
    }

    internal static class Native
    {
        [DllImport("user32.dll")]
        public static extern bool IsZoomed(IntPtr hwnd);
        [DllImport("user32.dll")]
        public static extern bool ShowWindow(IntPtr hwnd, int cmd);
        [DllImport("user32.dll")]
        public static extern bool SetWindowPos(IntPtr hwnd, IntPtr after, int x, int y, int width, int height, uint flags);
        [DllImport("user32.dll")]
        public static extern IntPtr GetWindowLongPtrW(IntPtr hwnd, int index);
        [DllImport("user32.dll")]
        public static extern IntPtr SetWindowLongPtrW(IntPtr hwnd, int index, IntPtr value);
        [DllImport("user32.dll", CharSet = CharSet.Unicode)]
        public static extern bool SetWindowTextW(IntPtr hwnd, string text);
        [DllImport("winmm.dll")]
        public static extern uint waveOutGetNumDevs();
        [DllImport("winmm.dll", EntryPoint = "PlaySoundW")]
        public static extern bool PlaySound(IntPtr sound, IntPtr module, uint flags);
        [DllImport("user32.dll")]
        public static extern IntPtr GetThreadDesktop(uint thread);
        [DllImport("kernel32.dll")]
        public static extern uint GetCurrentThreadId();
        [DllImport("user32.dll", CharSet = CharSet.Unicode)]
        public static extern bool GetUserObjectInformationW(IntPtr handle, int index, StringBuilder text, int bytes, out int needed);
    }

    // What the helper finds outside itself during one case.
    internal static class World
    {
        public static readonly object Gate = new object();
        private static readonly HashSet<int> s_browsers = new HashSet<int>();
        private static readonly HashSet<int> s_tools = new HashSet<int>();
        private static readonly List<string> s_messages = new List<string>();
        private static readonly List<ProcessStartInfo> s_starts = new List<ProcessStartInfo>();
        private static readonly Dictionary<IntPtr, bool> s_buttonGone = new Dictionary<IntPtr, bool>();
        private static readonly Dictionary<IntPtr, int> s_removals = new Dictionary<IntPtr, int>();
        public static volatile int Idle;
        public static volatile bool FullScreen;
        public static volatile bool Sound;
        public static volatile int SoundDelayMs;
        public static int SoundChecks;
        public static int Opened;   // how many times the helper opened a process to see what it is
        public static volatile Action<ProcessStartInfo> OnStart;
        private static readonly Action<NotifyIcon, string, string, ToolTipIcon> s_showBalloon = Outside.Balloon;

        public static void Reset()
        {
            lock (Gate)
            {
                s_browsers.Clear();
                s_tools.Clear();
                s_messages.Clear();
                s_starts.Clear();
                s_buttonGone.Clear();
                s_removals.Clear();
            }
            Idle = 3600;
            FullScreen = false;
            Sound = false;
            SoundDelayMs = 0;
            SoundChecks = 0;
            Opened = 0;
            OnStart = null;
            Outside.Classify = pid =>
            {
                lock (Gate)
                {
                    Opened++;
                    return s_browsers.Contains(pid) ? AsideTrayContext.KIND_BROWSER
                        : s_tools.Contains(pid) ? AsideTrayContext.KIND_CLI : AsideTrayContext.KIND_OTHER;
                }
            };
            Outside.Start = info =>
            {
                lock (Gate) s_starts.Add(info);
                var start = OnStart;
                if (start != null) start(info);
                return null;
            };
            Outside.WindowDpi = NativeMethods.WindowDpi;
            Outside.IdleSeconds = () => Idle;
            Outside.FullScreen = () => FullScreen;
            Outside.Audio = pids =>
            {
                Interlocked.Increment(ref SoundChecks);
                Thread.Sleep(SoundDelayMs);
                return Sound ? AudioState.Playing : AudioState.Silent;
            };
            Outside.Balloon = (tray, title, message, icon) =>
            {
                lock (Gate) s_messages.Add(message);
                s_showBalloon(tray, title, message, icon);
            };
            Outside.TaskbarButton = (hwnd, remove) =>
            {
                lock (Gate)
                {
                    int n;
                    s_removals.TryGetValue(hwnd, out n);
                    s_buttonGone[hwnd] = remove;
                    if (remove) s_removals[hwnd] = n + 1;
                }
            };
            Outside.CloseWaitMs = 5000;
            Outside.SlowExitWaitMs = 5000;
            Outside.PromptWaitMs = 60000;
            Outside.RelaunchSettleMs = 20000;
        }

        // Call with Gate held while the process starts, so the helper never sees it unclassified.
        public static void AddBrowser(int pid) { lock (Gate) s_browsers.Add(pid); }
        public static void RemoveBrowser(int pid) { lock (Gate) s_browsers.Remove(pid); }
        public static void AddTool(int pid) { lock (Gate) s_tools.Add(pid); }
        public static void RemoveTool(int pid) { lock (Gate) s_tools.Remove(pid); }

        public static bool ButtonGone(IntPtr hwnd)
        {
            lock (Gate)
            {
                bool gone;
                return s_buttonGone.TryGetValue(hwnd, out gone) && gone;
            }
        }

        public static bool ButtonPutBack(IntPtr hwnd)
        {
            lock (Gate)
            {
                bool gone;
                return s_buttonGone.TryGetValue(hwnd, out gone) && !gone;
            }
        }

        public static int Removals(IntPtr hwnd)
        {
            lock (Gate)
            {
                int n;
                s_removals.TryGetValue(hwnd, out n);
                return n;
            }
        }

        public static int StartCount { get { lock (Gate) return s_starts.Count; } }
        public static ProcessStartInfo Started(int index) { lock (Gate) return s_starts[index]; }

        public static bool Told(string part)
        {
            lock (Gate) return s_messages.Exists(m => m.IndexOf(part, StringComparison.Ordinal) >= 0);
        }

        public static string Messages { get { lock (Gate) return string.Join(" | ", s_messages.ToArray()); } }
        public static int MessageCount { get { lock (Gate) return s_messages.Count; } }
    }

    // One browser window, in this process or in another one. Talks to it with window messages only.
    internal sealed class Target
    {
        public readonly IntPtr Handle;

        public Target(IntPtr handle) { Handle = handle; }

        public bool Exists { get { return NativeMethods.IsWindow(Handle); } }
        public bool Visible { get { return NativeMethods.IsWindowVisible(Handle); } }
        public bool Minimized { get { return NativeMethods.IsIconic(Handle); } }
        public bool Maximized { get { return Native.IsZoomed(Handle); } }
        public bool Open { get { return Exists && Visible && !Minimized; } }

        // In the tray with only its taskbar button gone / with the whole window hidden.
        public bool ButtonHidden { get { return Exists && Visible && Minimized && World.ButtonGone(Handle); } }
        public bool WindowHidden { get { return Exists && !Visible; } }

        private int Ask(int msg, int wParam)
        {
            IntPtr answer;
            IntPtr ok = NativeMethods.SendMessageTimeout(Handle, (uint)msg, new IntPtr(wParam), IntPtr.Zero, 0, 5000, out answer);
            return ok == IntPtr.Zero ? 0 : answer.ToInt32();
        }

        public int CloseRequests { get { return Ask(BrowserWindow.CLOSE_COUNT, 0) - 1; } }
        public void AskBeforeClose(bool on) { Ask(BrowserWindow.ASK_BEFORE_CLOSE, on ? 1 : 0); }
        public void DelayHitTests(int ms) { Ask(BrowserWindow.DELAY_HIT_TESTS, ms); }
        public void XIsEverywhere(bool on) { Ask(BrowserWindow.WHERE_THE_X_IS, on ? 1 : 0); }
        public void XIsNowhere(bool on) { Ask(BrowserWindow.WHERE_THE_X_IS, on ? 2 : 0); }
        public void Block(int ms) { NativeMethods.PostMessage(Handle, BrowserWindow.BLOCK, new IntPtr(ms), IntPtr.Zero); }
        public void Destroy() { if (Exists) Ask(BrowserWindow.DESTROY, 0); }
        public void Close() { NativeMethods.PostMessage(Handle, NativeMethods.WM_CLOSE, IntPtr.Zero, IntPtr.Zero); }
        public void Move(int x, int y) { Native.SetWindowPos(Handle, IntPtr.Zero, x, y, 0, 0, 0x0001 | 0x0004 | 0x0010); }

        // The middle of the X, found the way Windows finds it: by asking the window.
        public POINT X()
        {
            RECT r;
            NativeMethods.GetWindowRect(Handle, out r);
            int y = r.Top + 20, first = 0, last = 0;
            for (int x = r.Right - 2; x > r.Right - 180; x -= 2)
            {
                IntPtr hit;
                NativeMethods.SendMessageTimeout(Handle, NativeMethods.WM_NCHITTEST, IntPtr.Zero,
                    NativeMethods.MakeScreenLParam(x, y), 0, 3000, out hit);
                if (hit.ToInt32() == NativeMethods.HTCLOSE)
                {
                    if (first == 0) first = x;
                    last = x;
                }
                else if (first != 0) break;
            }
            if (first == 0) throw new Failed("the test window has no X");
            return new POINT { X = (first + last) / 2, Y = y };
        }
    }

    // The controller on its own thread with its own message loop, as in the real program.
    internal sealed class Helper : IDisposable
    {
        private const BindingFlags Private = BindingFlags.NonPublic | BindingFlags.Instance;
        private readonly ManualResetEvent _ready = new ManualResetEvent(false);
        private readonly ManualResetEvent _ended = new ManualResetEvent(false);
        private Control _door;
        private Exception _error;
        private AsideTrayContext _context;
        public long LastClickMs;

        public Helper(TraySettings settings)
        {
            var thread = new Thread(() =>
            {
                try
                {
                    _door = new Control();
                    if (_door.Handle == IntPtr.Zero) throw new Failed("no window");
                    _context = new AsideTrayContext(settings);
                    _ready.Set();
                    Application.Run(_context);
                }
                catch (Exception ex) { _error = ex; }
                finally
                {
                    _ready.Set();
                    _ended.Set();
                }
            });
            thread.SetApartmentState(ApartmentState.STA);
            thread.IsBackground = true;
            thread.Start();
            if (!_ready.WaitOne(20000)) throw new Failed("the helper did not start");
            if (_error != null) throw new Failed("the helper did not start: " + _error);
        }

        public bool Ended { get { return _ended.WaitOne(0); } }

        // Runs something on the helper's own thread. The limit is how long the helper may be busy with other things.
        public T On<T>(Func<T> work, int limitMs)
        {
            T result = default(T);
            Exception error = null;
            IAsyncResult wait;
            try
            {
                wait = _door.BeginInvoke(new Action(() =>
                {
                    try { result = work(); }
                    catch (Exception ex) { error = ex; }
                }));
            }
            catch (InvalidOperationException) { throw new Failed("the helper has ended"); }
            int first = WaitHandle.WaitAny(new[] { wait.AsyncWaitHandle, _ended }, limitMs);
            if (first == WaitHandle.WaitTimeout) throw new Failed("the helper did not answer within " + limitMs + " ms");
            if (first == 1 && !wait.IsCompleted) throw new Failed("the helper has ended");
            if (error != null) throw new Failed("on the helper's thread: " + (error.InnerException ?? error).Message);
            return result;
        }

        public T On<T>(Func<T> work) { return On(work, 8000); }

        private static object Member(object owner, string name)
        {
            var field = owner.GetType().GetField(name, Private);
            if (field == null) throw new Failed("no field " + name);
            return field.GetValue(owner);
        }

        public object Get(string name) { return Member(_context, name); }

        public void Set(string name, object value)
        {
            On(() => { typeof(AsideTrayContext).GetField(name, Private).SetValue(_context, value); return 0; });
        }

        // Reads or changes what the helper noted about a window that it hid, or about a browser that runs.
        public T Note<T>(Target hidden, Func<HiddenEntry, T> work)
        {
            return On(() => work(((Dictionary<IntPtr, HiddenEntry>)Get("_hidden"))[hidden.Handle]));
        }

        public T Note<T>(int browser, Func<BrowserProcess, T> work)
        {
            return On(() => work(((Dictionary<int, BrowserProcess>)Get("_browsers"))[browser]));
        }

        // The next pass looks at every process again, as the helper does once a minute.
        public void LookAgain() { Set("_recheckProcessesAt", 0L); }

        private CloseButtonInterceptor Hook { get { return (CloseButtonInterceptor)Get("_closeInterceptor"); } }

        public bool Watches(Target target)
        {
            return On(() => ((HashSet<IntPtr>)Member(Hook, "_trackedWindows")).Contains(target.Handle));
        }

        public bool KnowsX(Target target)
        {
            RECT unused;
            return On(() => Hook.TryGetCachedCloseRect(target.Handle, out unused));
        }

        public void ForgetX() { On(() => { Hook.ClearUiaCache(); return 0; }); }

        // Stops the 350 ms pass, so that a case sees what one message alone does.
        public void StopTimer() { On(() => { ((System.Windows.Forms.Timer)Get("_timer")).Stop(); return 0; }); }

        // Windows no longer lets the helper watch the mouse: no hook, and none can be registered.
        public void LoseHook()
        {
            On(() =>
            {
                var hook = Hook;
                typeof(CloseButtonInterceptor).GetMethod("UninstallHook", Private).Invoke(hook, null);
                typeof(CloseButtonInterceptor).GetField("_retryHookAt", Private).SetValue(hook, long.MaxValue);
                return 0;
            });
        }

        public void AllowHook()
        {
            On(() => { typeof(CloseButtonInterceptor).GetField("_retryHookAt", Private).SetValue(Hook, 0L); return 0; });
        }

        // One left click as Windows handles it: the mouse hook sees both messages first, and what it lets through
        // reaches the window, which then closes. True when the hook took the click.
        public bool Click(Target target, POINT at)
        {
            var info = new MSLLHOOKSTRUCT();
            info.pt = at;
            bool down = false, up = false;
            LastClickMs = On(() =>
            {
                IntPtr memory = Marshal.AllocHGlobal(Marshal.SizeOf(typeof(MSLLHOOKSTRUCT)));
                try
                {
                    Marshal.StructureToPtr(info, memory, false);
                    var watch = Stopwatch.StartNew();
                    down = HookTakes(NativeMethods.WM_LBUTTONDOWN, memory);
                    long ms = watch.ElapsedMilliseconds;
                    up = HookTakes(NativeMethods.WM_LBUTTONUP, memory);
                    // A release that belongs to somebody else, for example to a drag that began long before.
                    if (HookTakes(NativeMethods.WM_LBUTTONUP, memory)) throw new Failed("the hook took a second release of the button");
                    return ms;
                }
                finally { Marshal.FreeHGlobal(memory); }
            }, 15000);
            if (!down) NativeMethods.PostMessage(target.Handle, 0x0112, new IntPtr(0xF060), IntPtr.Zero);   // SC_CLOSE
            if (down != up) throw new Failed("the hook took only one half of the click");
            return down;
        }

        private bool HookTakes(int message, IntPtr info)
        {
            var callback = typeof(CloseButtonInterceptor).GetMethod("MouseHookCallback", Private);
            return (IntPtr)callback.Invoke(Hook, new object[] { 0, new IntPtr(message), info }) == new IntPtr(1);
        }

        public bool ClickX(Target target) { return Click(target, target.X()); }

        // What Explorer sends to the owner of a tray icon.
        private void SendToIcon(params int[] messages)
        {
            IntPtr owner = On(() => ((NativeWindow)typeof(NotifyIcon).GetField("window", Private).GetValue(Get("_tray"))).Handle);
            foreach (int message in messages) NativeMethods.PostMessage(owner, 0x0800, IntPtr.Zero, new IntPtr(message));
        }

        public void ClickIcon() { SendToIcon(NativeMethods.WM_LBUTTONDOWN, NativeMethods.WM_LBUTTONUP); }
        public void RightClickIcon() { SendToIcon(0x0204, 0x0205); }   // WM_RBUTTONDOWN, WM_RBUTTONUP
        public bool MenuIsOpen { get { return On(() => ((ContextMenuStrip)Get("_menu")).Visible); } }
        public void CloseMenu() { On(() => { ((ContextMenuStrip)Get("_menu")).Close(); return 0; }); }

        // Opens the menu, clicks one item and closes it.
        public void Menu(string item)
        {
            On(() =>
            {
                var menu = (ContextMenuStrip)Get("_menu");
                menu.Show(30, 30);
                var entry = (ToolStripMenuItem)Get(item);
                bool can = entry.Enabled && menu.Items.Contains(entry);
                string text = entry.Text;
                menu.Close();
                if (!can) throw new Failed("the menu item cannot be clicked: " + text);
                entry.PerformClick();
                return 0;
            });
        }

        // What the open menu shows for one item.
        public T Item<T>(string item, Func<ToolStripMenuItem, T> read)
        {
            return On(() =>
            {
                var menu = (ContextMenuStrip)Get("_menu");
                menu.Show(30, 30);
                try
                {
                    var entry = (ToolStripMenuItem)Get(item);
                    if (!menu.Items.Contains(entry)) throw new Failed("the menu has no " + item);
                    return read(entry);
                }
                finally { menu.Close(); }
            });
        }

        public string[] MenuTexts()
        {
            return On(() =>
            {
                var menu = (ContextMenuStrip)Get("_menu");
                menu.Show(30, 30);
                var texts = new List<string>();
                foreach (ToolStripItem entry in menu.Items)
                    if (entry is ToolStripMenuItem && entry.Available) texts.Add(entry.Text);
                menu.Close();
                return texts.ToArray();
            });
        }

        public string Tooltip { get { return On(() => ((NotifyIcon)Get("_tray")).Text); } }

        private IntPtr Listener { get { return On(() => ((NativeWindow)Get("_listener")).Handle); } }

        // The message that "close-to-tray.ps1 -Stop" and the other one-shot commands send.
        public void Command(TrayIpcCommand command)
        {
            NativeMethods.PostMessage(Listener, NativeMethods.RegisterWindowMessage(AsideIpc.IpcMessageName), new IntPtr((int)command), IntPtr.Zero);
        }

        public void ExplorerRestarted()
        {
            NativeMethods.PostMessage(Listener, NativeMethods.RegisterWindowMessage("TaskbarCreated"), IntPtr.Zero, IntPtr.Zero);
        }

        // Tells everyone who subscribed to an event of SystemEvents, as .NET does when Windows sends its message.
        private static void Tell(string name, EventArgs args)
        {
            const BindingFlags inside = BindingFlags.NonPublic | BindingFlags.Static;
            object key = typeof(SystemEvents).GetField("On" + name + "Event", inside).GetValue(null);
            typeof(SystemEvents).GetMethod("RaiseEvent", inside, null, new[] { typeof(object), typeof(object[]) }, null)
                .Invoke(null, new[] { key, new object[] { null, args } });
        }

        // Windows first asks whether the session may end (another program can still say no) and then ends it.
        public void SessionMayEnd() { Tell("SessionEnding", new SessionEndingEventArgs(SessionEndReasons.Logoff)); }
        public void SessionEnds() { Tell("SessionEnded", new SessionEndedEventArgs(SessionEndReasons.Logoff)); }

        // Lets the once-a-minute check run in the next pass, with the command line tool quiet for long enough.
        public string Decide()
        {
            Set("_lastCliSeenUtc", DateTime.UtcNow.AddHours(-1));
            return DecideNow();
        }

        // The same without touching when the command line tool was last seen.
        public string DecideNow()
        {
            On(() =>
            {
                typeof(AsideTrayContext).GetField("_lastDecision", Private).SetValue(_context, "");
                typeof(AsideTrayContext).GetField("_lastPolicyCheck", Private).SetValue(_context, DateTime.MinValue);
                return 0;
            });
            string decision = "";
            Check.Until(() => (decision = (string)Get("_lastDecision")) != "" && decision != "audio-check", "a decision about restarting");
            return decision;
        }

        // The helper is ended by force: nothing is restored and nothing is cleaned up.
        public void Kill()
        {
            On(() =>
            {
                ((System.Windows.Forms.Timer)Get("_timer")).Stop();
                Hook.Dispose();
                ((IDisposable)Get("_listener")).Dispose();
                ((NotifyIcon)Get("_tray")).Visible = false;
                typeof(AsideTrayContext).GetField("_cleanedUp", Private).SetValue(_context, true);
                _context.ExitThread();
                return 0;
            });
            Check.Until(() => Ended, "the end of the helper");
        }

        public void Dispose()
        {
            if (Ended) return;
            try
            {
                Set("_restartCritical", false);
                Set("_exitPending", false);
                On(() => { _context.RequestExit(); return 0; });
            }
            catch (Failed) { }   // it is ending at this very moment
            _ended.WaitOne(8000);
        }
    }

    internal static class Check
    {
        public static void That(bool ok, string what)
        {
            if (!ok) throw new Failed("expected: " + what + Heard());
        }

        public static void Same(string expected, string got, string what)
        {
            if (expected != got) throw new Failed(what + ": expected <" + expected + ">, got <" + got + ">");
        }

        // Windows spells the same path with different capitals.
        public static void SamePath(string expected, string got, string what)
        {
            Same(expected.ToLowerInvariant(), got.ToLowerInvariant(), what);
        }

        public static void Until(Func<bool> done, string what) { Until(done, what, 6000); }

        public static void Until(Func<bool> done, string what, int limitMs)
        {
            if (!Within(limitMs, done)) throw new Failed("waited " + limitMs + " ms for: " + what + Heard());
        }

        public static bool Within(int limitMs, Func<bool> done)
        {
            var watch = Stopwatch.StartNew();
            while (!done())
            {
                if (watch.ElapsedMilliseconds > limitMs) return false;
                Thread.Sleep(10);
            }
            return true;
        }

        public static void Stays(Func<bool> ok, string what, int ms)
        {
            var watch = Stopwatch.StartNew();
            while (watch.ElapsedMilliseconds < ms)
            {
                if (!ok()) throw new Failed("did not stay: " + what + Heard());
                Thread.Sleep(10);
            }
        }

        private static string Heard()
        {
            string messages = World.Messages;
            return messages.Length == 0 ? "" : " (messages shown: " + messages + ")";
        }
    }

    // The windows, processes, settings and the helper of one case; everything is gone afterwards.
    internal sealed class Scene : IDisposable
    {
        public static string Work;
        public static string BrowserScript;
        private static int s_count;

        public readonly string Folder;
        public readonly TraySettings Settings = new TraySettings();
        public Helper Helper;
        private readonly List<Target> _windows = new List<Target>();
        private readonly List<Process> _processes = new List<Process>();

        public Scene()
        {
            World.Reset();
            Folder = Path.Combine(Work, "case" + ++s_count);
            Directory.CreateDirectory(Folder);
            Settings.Language = "en";
            Settings.WelcomeShown = true;
            Settings.PrefsPath = Path.Combine(Folder, "prefs.json");
            Settings.StartupDir = Path.Combine(Folder, "startup");
        }

        // A window of a browser that runs in this process.
        public Target Open() { return Open("Chrome_WidgetWin_1"); }

        public Target Open(string className)
        {
            using (var self = Process.GetCurrentProcess()) World.AddBrowser(self.Id);
            Thread unused;
            int at = 40 + 330 * _windows.Count;
            var window = new Target(BrowserWindow.Open("Page " + (_windows.Count + 1) + " - Test browser", at, 60 + at / 4, 320, 240, false, false,
                out unused, className));
            _windows.Add(window);
            return window;
        }

        // A window in the place of the taskbar, which this desktop does not have. BrowserWindow notes what it is told.
        public void OpenTaskbar()
        {
            BrowserWindow.ForgetTaskbar();
            Open("Shell_TrayWnd");
        }

        public Helper Start()
        {
            return Helper = new Helper(Settings);
        }

        // One window in the browser and a helper that watches it.
        public Target OpenAndStart()
        {
            var window = Open();
            Start();
            Check.That(Helper.Watches(window), "the helper sees the browser window at once");
            return window;
        }

        public static string PowerShell
        {
            get { return Path.Combine(Environment.SystemDirectory, @"WindowsPowerShell\v1.0\powershell.exe"); }
        }

        // A browser in a process of its own. "switches" are what the user started the browser with.
        public Process StartBrowser(string options, string switches)
        {
            var info = new ProcessStartInfo(PowerShell,
                "-NoProfile -NonInteractive -ExecutionPolicy Bypass -File \"" + BrowserScript + "\" " + options + " " + switches);
            info.UseShellExecute = false;
            info.CreateNoWindow = true;
            lock (World.Gate)
            {
                var process = Process.Start(info);
                World.AddBrowser(process.Id);
                _processes.Add(process);
                return process;
            }
        }

        public Target WindowOf(Process process)
        {
            IntPtr found = IntPtr.Zero;
            var pids = new HashSet<int> { process.Id };
            Check.Until(() =>
            {
                NativeMethods.EnumWindows((h, l) =>
                {
                    uint pid;
                    NativeMethods.GetWindowThreadProcessId(h, out pid);
                    var name = new StringBuilder(64);
                    if (pids.Contains((int)pid) && NativeMethods.GetClassName(h, name, 64) > 0
                        && name.ToString() == "Chrome_WidgetWin_1" && NativeMethods.IsWindowVisible(h)) found = h;
                    return true;
                }, IntPtr.Zero);
                return found != IntPtr.Zero || process.HasExited;
            }, "the window of the test browser", 25000);
            Check.That(found != IntPtr.Zero, "the test browser runs");
            return new Target(found);
        }

        // The helper's next start of a program opens the browser again.
        public Func<Process> BrowserStartsAgain(string options)
        {
            Process again = null;
            World.OnStart = info => { if (again == null) again = StartBrowser(options, ""); };
            return () =>
            {
                Check.Until(() => again != null, "the browser is started", 15000);
                return again;
            };
        }

        public string Prefs { get { return File.ReadAllText(Settings.PrefsPath); } }

        public void Dispose()
        {
            World.OnStart = null;
            try { if (Helper != null) Helper.Dispose(); }
            finally
            {
                // Whatever happened: a window that stays would be a second browser window for every later case.
                foreach (var window in _windows) window.Destroy();
                foreach (var process in _processes)
                {
                    try { if (!process.HasExited) process.Kill(); }
                    catch (InvalidOperationException) { }
                    catch (System.ComponentModel.Win32Exception) { }
                    process.Dispose();
                }
            }
        }
    }

    public static class Cases
    {
        private const string HIDES_ON_X = "the X hides the window";

        // ---- hiding and bringing back ----

        public static void X_of_the_only_window_hides_it_and_the_icon_brings_it_back()
        {
            using (var s = new Scene())
            {
                var w = s.OpenAndStart();
                Check.That(s.Helper.ClickX(w), HIDES_ON_X);
                Check.Until(() => w.ButtonHidden, "minimized, without a taskbar button");
                Check.That(w.CloseRequests == 0, "the browser is not asked to close");
                Check.Until(() => s.Helper.Tooltip.Contains("hidden"), "the tooltip says that the browser is hidden");
                s.Helper.ClickIcon();
                Check.Until(() => w.Open && World.ButtonPutBack(w.Handle), "the window is back, with its taskbar button");
                Check.Stays(() => w.Open, "the window is open", 900);
                Check.That(w.CloseRequests == 0, "the browser is not asked to close");
            }
        }

        public static void Icon_hides_an_open_window()
        {
            using (var s = new Scene())
            {
                var w = s.OpenAndStart();
                s.Helper.ClickIcon();
                Check.Until(() => w.ButtonHidden, "hidden by a click on the icon");
            }
        }

        public static void Second_click_right_after_the_first_does_not_undo_it()
        {
            using (var s = new Scene())
            {
                var w = s.OpenAndStart();
                s.Helper.ClickIcon();
                s.Helper.ClickIcon();
                Check.Until(() => w.ButtonHidden, "hidden by the first click");
                Check.Stays(() => w.ButtonHidden, "hidden after the second click", 700);
                s.Helper.ClickIcon();
                Check.Until(() => w.Open, "a click after that opens it");
            }
        }

        public static void Right_click_on_the_icon_only_opens_the_menu()
        {
            using (var s = new Scene())
            {
                var w = s.OpenAndStart();
                s.Helper.RightClickIcon();
                Check.Until(() => s.Helper.MenuIsOpen, "the menu is open");
                Check.Stays(() => w.Open, "the browser window is open", 700);
                s.Helper.CloseMenu();
            }
        }

        // The other cases note what the helper wants to say. This one looks at what leaves the helper.
        public static void Icon_and_its_messages_reach_the_taskbar()
        {
            using (var s = new Scene())
            {
                s.OpenTaskbar();
                s.Settings.WelcomeShown = false;
                var w = s.OpenAndStart();
                Check.Until(() => BrowserWindow.TaskbarWasTold("add", "Tray helper"), "the icon appears");
                Check.Until(() => BrowserWindow.TaskbarWasTold("change", "The icon is next to the clock"), "the first message appears");
                s.Helper.Command(TrayIpcCommand.Hide);
                Check.Until(() => w.ButtonHidden, "hidden");
                Check.Until(() => BrowserWindow.TaskbarWasTold("change", "(browser hidden"), "the icon says that the browser is hidden");
                s.Helper.Command(TrayIpcCommand.AlreadyRunning);
                Check.Until(() => BrowserWindow.TaskbarWasTold("change", "Already running"), "a later message appears");
                Check.That(!BrowserWindow.TaskbarWasTold("remove", ""), "the icon stays while the helper runs");
                s.Helper.Command(TrayIpcCommand.Stop);
                Check.Until(() => BrowserWindow.TaskbarWasTold("remove", ""), "the icon goes with the helper");
                Check.Until(() => s.Helper.Ended, "the helper ends");
            }
        }

        public static void Two_windows_are_hidden_opened_and_given_back_together()
        {
            foreach (HideMode mode in new[] { HideMode.DeleteTab, HideMode.HideWindow })
            using (var s = new Scene())
            {
                s.Settings.Mode = mode;
                Target one = s.Open(), two = s.Open();
                s.Start();
                Func<bool> hidden = () => mode == HideMode.HideWindow ? one.WindowHidden && two.WindowHidden : one.ButtonHidden && two.ButtonHidden;
                s.Helper.Command(TrayIpcCommand.Hide);
                Check.Until(hidden, "-Hide hides both in mode " + mode);
                s.Helper.ClickIcon();
                Check.Until(() => one.Open && two.Open, "the icon opens both");
                Check.Stays(() => one.Open && two.Open, "both are open", 700);
                s.Helper.Menu("_miHide");
                Check.Until(hidden, "the menu hides both");
                s.Helper.Command(TrayIpcCommand.Stop);
                Check.Until(() => s.Helper.Ended, "the helper ends");
                Check.Until(() => one.Visible && two.Visible, "both windows can be reached again");
                if (mode == HideMode.DeleteTab)
                    Check.That(World.ButtonPutBack(one.Handle) && World.ButtonPutBack(two.Handle), "both taskbar buttons return");
            }
        }

        public static void Minimized_window_loses_its_taskbar_button()
        {
            using (var s = new Scene())
            {
                var w = s.OpenAndStart();
                Native.ShowWindow(w.Handle, NativeMethods.SW_MINIMIZE);
                Check.Until(() => w.ButtonHidden, "no taskbar button after minimizing");
            }
        }

        public static void Window_the_user_brings_back_stays_open()
        {
            using (var s = new Scene())
            {
                var w = s.OpenAndStart();
                s.Helper.ClickX(w);
                Check.Until(() => w.ButtonHidden, "hidden");
                Thread.Sleep(500);
                Native.ShowWindow(w.Handle, NativeMethods.SW_RESTORE);   // Alt+Tab, or a second start of the browser
                Check.Until(() => World.ButtonPutBack(w.Handle), "the taskbar button returns at once", 2000);
                Check.Stays(() => w.Open, "the window is open", 900);
            }
        }

        public static void Window_minimized_right_after_it_was_opened_keeps_its_button_for_a_moment()
        {
            using (var s = new Scene())
            {
                var w = s.OpenAndStart();
                s.Helper.Command(TrayIpcCommand.Hide);
                Check.Until(() => w.ButtonHidden && s.Helper.Note(w, e => e.Settled), "hidden");
                DateTime before = NativeMethods.AwakeTime();
                s.Helper.ClickIcon();
                Check.Until(() => w.Open && World.ButtonPutBack(w.Handle), "open again");
                var until = (DateTime)s.Helper.Get("_suppressHideUntil");
                Check.That((until - before).TotalMilliseconds >= 1500, "a window that was opened is left alone for 1.5 seconds");
                Native.ShowWindow(w.Handle, NativeMethods.SW_MINIMIZE);
                while (NativeMethods.AwakeTime() < until)
                {
                    bool gone = w.ButtonHidden;
                    Check.That(!gone || NativeMethods.AwakeTime() >= until, "its taskbar button stays until then");
                    Thread.Sleep(10);
                }
                Check.Until(() => w.ButtonHidden, "hidden when that time is over");
            }
        }

        // Windows can put the button back, for example when a page changes its title.
        public static void Taskbar_button_is_removed_again_for_a_new_title_and_now_and_then()
        {
            using (var s = new Scene())
            {
                var w = s.OpenAndStart();
                s.Helper.Command(TrayIpcCommand.Hide);
                Check.Until(() => w.ButtonHidden && s.Helper.Note(w, e => e.Settled), "hidden");
                int before = World.Removals(w.Handle);
                Check.Until(() => World.Removals(w.Handle) > before, "removed again after a while");
                s.Helper.Note(w, e => e.LastEnforced = NativeMethods.AwakeTime().AddHours(1));   // the time is no reason now
                before = World.Removals(w.Handle);
                Check.Stays(() => World.Removals(w.Handle) == before, "left alone without a reason", 800);
                Native.SetWindowTextW(w.Handle, "Another page - Test browser");
                Check.Until(() => World.Removals(w.Handle) > before, "removed again for the new title");
            }
        }

        public static void Exit_in_the_menu_gives_the_window_back_and_ends()
        {
            foreach (HideMode mode in new[] { HideMode.DeleteTab, HideMode.HideWindow })
            using (var s = new Scene())
            {
                s.Settings.Mode = mode;
                var w = s.OpenAndStart();
                s.Helper.ClickX(w);
                Check.Until(() => mode == HideMode.HideWindow ? w.WindowHidden : w.ButtonHidden, "hidden in mode " + mode);
                s.Helper.Menu("_miExit");
                Check.Until(() => s.Helper.Ended, "the helper ends");
                Check.Until(() => w.Visible, "the window can be reached again");
                if (mode == HideMode.DeleteTab) Check.That(World.ButtonPutBack(w.Handle), "the taskbar button returns");
                Check.That(w.CloseRequests == 0, "the browser is not asked to close");
            }
        }

        public static void Stop_command_gives_the_window_back_and_ends()
        {
            using (var s = new Scene())
            {
                var w = s.OpenAndStart();
                s.Helper.ClickX(w);
                Check.Until(() => w.ButtonHidden, "hidden");
                s.Helper.Command(TrayIpcCommand.Stop);
                Check.Until(() => s.Helper.Ended, "the helper ends");
                Check.That(World.ButtonPutBack(w.Handle), "the taskbar button returns");
            }
        }

        public static void Windows_sign_out_gives_the_window_back()
        {
            using (var s = new Scene())
            {
                s.Settings.Mode = HideMode.HideWindow;
                var w = s.OpenAndStart();
                s.Helper.ClickX(w);
                Check.Until(() => w.WindowHidden, "hidden");
                s.Helper.SessionMayEnd();
                Check.Stays(() => w.WindowHidden && !s.Helper.Ended, "a sign-out that can still be cancelled changes nothing", 600);
                s.Helper.SessionEnds();
                Check.Until(() => w.Visible, "the window can be reached again");
            }
        }

        public static void Commands_show_hide_and_toggle()
        {
            using (var s = new Scene())
            {
                var w = s.OpenAndStart();
                s.Helper.Command(TrayIpcCommand.Hide);
                Check.Until(() => w.ButtonHidden, "-Hide hides");
                s.Helper.Command(TrayIpcCommand.Show);
                Check.Until(() => w.Open, "-Show shows");
                Check.Stays(() => w.Open, "the window is open", 700);
                s.Helper.Command(TrayIpcCommand.Toggle);
                Check.Until(() => w.ButtonHidden, "-Toggle hides an open window");
                s.Helper.Command(TrayIpcCommand.Toggle);
                Check.Until(() => w.Open, "-Toggle shows a hidden window");
                s.Helper.Menu("_miHide");
                Check.Until(() => w.ButtonHidden, "the menu hides");
                s.Helper.Menu("_miShow");
                Check.Until(() => w.Open, "the menu shows");
            }
        }

        public static void Hide_window_mode_hides_completely_and_comes_back()
        {
            using (var s = new Scene())
            {
                s.Settings.Mode = HideMode.HideWindow;
                var w = s.OpenAndStart();
                Check.That(s.Helper.ClickX(w), HIDES_ON_X);
                Check.Until(() => w.WindowHidden, "invisible");
                Check.Stays(() => w.WindowHidden, "invisible", 700);
                Native.ShowWindow(w.Handle, NativeMethods.SW_SHOWMINNOACTIVE);
                Check.Until(() => w.WindowHidden, "invisible again after something showed it only on the taskbar");
                s.Helper.ClickIcon();
                Check.Until(() => w.Open, "open again");
                Check.Stays(() => w.Open, "the window is open", 700);
            }
        }

        // A browser can go on without a window: it hides its last one instead of destroying it.
        public static void Window_that_the_browser_hides_itself_is_left_alone()
        {
            using (var s = new Scene())
            {
                s.Settings.Mode = HideMode.HideWindow;
                s.Settings.AsideExe = Scene.PowerShell;
                var w = s.OpenAndStart();
                s.Helper.ClickX(w);
                Check.Until(() => w.WindowHidden, "hidden by the helper");
                s.Helper.ClickIcon();
                Check.Until(() => w.Open, "open again");
                Thread.Sleep(900);
                Native.ShowWindow(w.Handle, NativeMethods.SW_HIDE);
                Check.Until(() => !s.Helper.Watches(w), "the helper does not think that it hid this window");
                s.Helper.ClickIcon();
                Check.Until(() => World.StartCount == 1, "a click asks the browser for a window");
                Check.That(w.WindowHidden, "the hidden window is left alone");
            }
        }

        public static void Hide_window_mode_keeps_a_maximized_window_maximized()
        {
            using (var s = new Scene())
            {
                s.Settings.Mode = HideMode.HideWindow;
                var w = s.OpenAndStart();
                Native.ShowWindow(w.Handle, 3);
                Check.Until(() => w.Maximized, "maximized");
                s.Helper.Command(TrayIpcCommand.Hide);
                Check.Until(() => w.WindowHidden, "invisible");
                s.Helper.ClickIcon();
                Check.Until(() => w.Open, "open again");
                Check.Stays(() => w.Maximized, "maximized", 300);
            }
        }

        public static void Switching_the_mode_changes_a_hidden_window()
        {
            using (var s = new Scene())
            {
                var w = s.OpenAndStart();
                s.Helper.ClickX(w);
                Check.Until(() => w.ButtonHidden, "without a taskbar button");
                Check.That(s.Helper.Item("_miModeDel", i => i.Checked) && !s.Helper.Item("_miModeHide", i => i.Checked), "the menu marks the way that is used");
                s.Helper.Menu("_miModeHide");
                Check.Until(() => w.WindowHidden, "invisible");
                Check.That(s.Prefs.Contains("\"mode\":\"HideWindow\""), "the mode is saved");
                Check.That(!s.Helper.Item("_miModeDel", i => i.Checked) && s.Helper.Item("_miModeHide", i => i.Checked), "the mark has moved");
                s.Helper.Menu("_miModeDel");
                Check.Until(() => w.ButtonHidden, "minimized, without a taskbar button");
                s.Helper.ClickIcon();
                Check.Until(() => w.Open, "open again");
            }
        }

        public static void Window_hidden_by_a_helper_that_was_killed_is_found_again()
        {
            using (var s = new Scene())
            {
                s.Settings.Mode = HideMode.HideWindow;
                var w = s.OpenAndStart();
                s.Helper.ClickX(w);
                Check.Until(() => w.WindowHidden, "invisible");
                s.Helper.Kill();
                Check.That(w.WindowHidden, "still invisible after the helper was killed");
                s.Start();
                s.Helper.ClickIcon();
                Check.Until(() => w.Open, "a new helper brings it back");
            }
        }

        public static void Explorer_restart_removes_the_button_again_at_once()
        {
            using (var s = new Scene())
            {
                var w = s.OpenAndStart();
                s.Helper.ClickX(w);
                Check.Until(() => w.ButtonHidden, "hidden");
                s.Helper.StopTimer();
                int before = World.Removals(w.Handle);
                Thread.Sleep(100);
                Check.That(World.Removals(w.Handle) == before, "nothing happens without the timer");
                s.Helper.ExplorerRestarted();
                Check.Until(() => World.Removals(w.Handle) > before, "the new taskbar loses the button too", 2000);
            }
        }

        // ---- which click counts as the X ----

        public static void X_works_while_the_browser_is_busy_after_a_move()
        {
            using (var s = new Scene())
            {
                var w = s.OpenAndStart();
                Check.Until(() => s.Helper.KnowsX(w), "the place of the X is known");
                w.Move(120, 200);
                var x = w.X();
                w.DelayHitTests(150);
                Check.That(s.Helper.Click(w, x), "the X still hides a window that was moved and answers slowly");
                Check.That(s.Helper.LastClickMs < 140, "no waiting for the slow browser, took " + s.Helper.LastClickMs + " ms");
                w.DelayHitTests(0);
                Check.Until(() => w.ButtonHidden, "hidden");
            }
        }

        public static void Click_on_a_window_that_does_not_answer_is_let_through_quickly()
        {
            using (var s = new Scene())
            {
                var w = s.OpenAndStart();
                Check.Until(() => s.Helper.KnowsX(w), "the place of the X is known");
                var x = w.X();
                s.Helper.StopTimer();
                s.Helper.ForgetX();
                w.AskBeforeClose(true);
                w.Block(2500);
                Thread.Sleep(50);
                Check.That(!s.Helper.Click(w, x), "a click that cannot be identified is let through");
                Check.That(s.Helper.LastClickMs < 900, "the mouse is not held up, took " + s.Helper.LastClickMs + " ms");
            }
        }

        public static void X_of_a_maximized_window_hides_it()
        {
            using (var s = new Scene())
            {
                var w = s.OpenAndStart();
                Check.Until(() => s.Helper.KnowsX(w), "the place of the X is known");
                Native.ShowWindow(w.Handle, 3);
                Check.That(s.Helper.ClickX(w), HIDES_ON_X);
                Check.Until(() => w.ButtonHidden, "hidden");
            }
        }

        // Frames grow with the scaling of the screen: at 250 % the X lies farther from the corner than 160 pixels.
        public static void X_far_from_the_corner_counts_on_a_scaled_screen()
        {
            using (var s = new Scene())
            {
                var w = s.OpenAndStart();
                w.AskBeforeClose(true);
                RECT frame, button = new RECT();
                NativeMethods.GetWindowRect(w.Handle, out frame);
                var far = new POINT { X = frame.Right - 250, Y = w.X().Y };

                // The search for the button, told that the corner is 50 pixels away from it.
                Outside.WindowDpi = h => 96;
                Check.Until(() => CloseButtonInterceptor.TryFindCloseButtonRectViaUia(w.Handle, frame, out button), "the X is found");
                frame.Right = button.Right + 50;
                Check.That(!CloseButtonInterceptor.TryFindCloseButtonRectViaUia(w.Handle, frame, out button), "at 100 % that is the X of a tab");
                Outside.WindowDpi = h => 240;
                Check.Until(() => CloseButtonInterceptor.TryFindCloseButtonRectViaUia(w.Handle, frame, out button), "at 250 % it is the X of the window");

                // A click 250 pixels away from the corner, on a window that takes it for a click on its X.
                w.XIsEverywhere(true);
                Outside.WindowDpi = h => 96;
                Check.That(!s.Helper.Click(w, far), "at 100 % nothing so far from the corner is an X");
                Outside.WindowDpi = h => 240;
                Check.That(s.Helper.Click(w, far), HIDES_ON_X + " at 250 %");
            }
        }

        // What was read from the window belongs to its frame and scaling. In full screen a page is in that corner.
        public static void Place_of_the_X_counts_only_for_the_same_frame_and_scaling()
        {
            using (var s = new Scene())
            {
                var w = s.OpenAndStart();
                w.AskBeforeClose(true);
                Check.Until(() => s.Helper.KnowsX(w), "the place of the X is known");
                s.Helper.StopTimer();   // nothing is read again from here on
                POINT x = w.X();
                w.XIsNowhere(true);     // what the window answers from here on

                uint dpi = NativeMethods.WindowDpi(w.Handle);
                Outside.WindowDpi = h => 2 * dpi;
                Check.That(!s.Helper.Click(w, x), "a place that was read at another scaling does not count");
                Outside.WindowDpi = NativeMethods.WindowDpi;

                IntPtr style = Native.GetWindowLongPtrW(w.Handle, -16);
                Native.SetWindowLongPtrW(w.Handle, -16, new IntPtr(style.ToInt64() & ~0x00C40000L));   // no title bar, no border
                Check.That(!s.Helper.Click(w, x), "a window without its frame has no X there");
                Native.SetWindowLongPtrW(w.Handle, -16, style);

                Check.That(s.Helper.Click(w, x), "the place still counts for the window as it was");
            }
        }

        public static void Click_beside_the_X_is_let_through()
        {
            using (var s = new Scene())
            {
                var w = s.OpenAndStart();
                w.AskBeforeClose(true);
                var x = w.X();
                x.Y += 60;
                Check.That(!s.Helper.Click(w, x), "a click below the X belongs to the page");
                x = w.X();
                x.X -= 110;
                Check.That(!s.Helper.Click(w, x), "a click on the title bar belongs to the window");
                Check.Stays(() => w.Open, "the window is open", 500);
            }
        }

        public static void With_two_windows_X_closes_one_and_hides_the_last()
        {
            using (var s = new Scene())
            {
                var first = s.Open();
                var second = s.Open();
                s.Start();
                var x = second.X();
                Check.That(!s.Helper.ClickX(first), "the X of one of two windows closes it");
                Check.Until(() => !first.Exists, "the first window is closed");
                // At once, long before the next pass of the helper.
                Check.That(s.Helper.Click(second, x), "the X of the window that is now the last one hides it");
                Check.Until(() => second.ButtonHidden, "hidden");
            }
        }

        public static void Window_opened_a_moment_ago_counts()
        {
            using (var s = new Scene())
            {
                var first = s.OpenAndStart();
                var x = first.X();
                s.Open();
                Check.That(!s.Helper.Click(first, x), "with a second window the X closes, also right after it opened");
                Check.Until(() => !first.Exists, "the first window is closed");
            }
        }

        public static void Hidden_window_counts_as_a_window()
        {
            using (var s = new Scene())
            {
                s.Settings.Mode = HideMode.HideWindow;
                var first = s.OpenAndStart();
                s.Helper.ClickX(first);
                Check.Until(() => first.WindowHidden, "invisible");
                var second = s.Open();
                Check.Until(() => s.Helper.Watches(second), "the new window is seen");
                Check.That(!s.Helper.ClickX(second), "the other window is still open, so this one closes");
            }
        }

        // The browser has more windows than its pages. While one is open, the X of the only page still has to hide it.
        public static void Menus_dialogs_and_other_windows_do_not_count()
        {
            foreach (string kind in new[] { "menu", "dialog", "window of another class" })
            using (var s = new Scene())
            {
                var page = s.Open();
                var other = s.Open(kind == "window of another class" ? "Another_class" : "Chrome_WidgetWin_1");
                if (kind == "menu")   // no minimize button
                    Native.SetWindowLongPtrW(other.Handle, -16, new IntPtr(Native.GetWindowLongPtrW(other.Handle, -16).ToInt64() & ~0x20000L));
                if (kind == "dialog") Native.SetWindowLongPtrW(other.Handle, -8, page.Handle);   // belongs to the page
                s.Start();
                Check.That(s.Helper.ClickX(page), HIDES_ON_X + " although a " + kind + " is open");
                Check.Until(() => page.ButtonHidden, "hidden");
                Check.That(page.CloseRequests == 0 && !World.ButtonGone(other.Handle), "the " + kind + " is left alone");
            }
        }

        public static void X_of_another_program_is_left_alone()
        {
            using (var s = new Scene())
            {
                var page = s.Open();
                var other = s.Open("Another_class");
                s.Start();
                Check.That(!s.Helper.ClickX(other), "the click is let through");
                Check.Until(() => !other.Exists, "the other window closes");
                Check.Stays(() => page.Open, "the browser window is open", 500);
            }
        }

        public static void Turned_off_the_X_closes_as_usual()
        {
            using (var s = new Scene())
            {
                var w = s.OpenAndStart();
                s.Helper.Menu("_miCloseToTray");
                Check.That(s.Prefs.Contains("\"closeToTray\":false"), "the choice is saved");
                Check.That(!s.Helper.Item("_miCloseToTray", i => i.Checked), "the menu shows it as off");
                Check.That(!s.Helper.ClickX(w), "the click is let through");
                Check.Until(() => !w.Exists, "the window closes");
            }
            using (var s = new Scene())
            {
                s.Settings.CloseToTray = false;
                var w = s.OpenAndStart();
                w.AskBeforeClose(true);
                Check.That(!s.Helper.ClickX(w), "off from the start: the click is let through");
                s.Helper.Menu("_miCloseToTray");
                Check.That(s.Prefs.Contains("\"closeToTray\":true") && s.Helper.Item("_miCloseToTray", i => i.Checked), "turned on again");
                Check.That(s.Helper.ClickX(w), HIDES_ON_X);
                Check.Until(() => w.ButtonHidden, "hidden");
            }
        }

        public static void Lost_mouse_hook_is_shown_and_tried_again()
        {
            using (var s = new Scene())
            {
                s.OpenAndStart();
                Check.That(s.Helper.Item("_miCloseToTray", i => i.Checked), "the menu shows it as on");
                s.Helper.LoseHook();
                Check.Until(() => World.Told("cannot be watched"), "the user is told");
                Check.Until(() => s.Helper.Tooltip.Contains("not working"), "the tooltip says so");
                Check.That(!s.Helper.Item("_miCloseToTray", i => i.Checked), "no check mark while it does not work");
                Check.That(s.Helper.Item("_miCloseToTray", i => i.Text).Contains("not working"), "the menu says so");
                s.Helper.AllowHook();
                Check.Until(() => s.Helper.Item("_miCloseToTray", i => i.Checked), "it works again");
                Check.That(World.MessageCount == 1, "told once");
            }
        }

        // ---- a browser that hangs ----

        public static void Hung_browser_does_not_block_the_helper()
        {
            foreach (HideMode mode in new[] { HideMode.DeleteTab, HideMode.HideWindow })
            using (var s = new Scene())
            {
                s.Settings.Mode = mode;
                var browser = s.StartBrowser("", "");
                var w = s.WindowOf(browser);
                s.Start();
                w.Block(4000);
                Thread.Sleep(50);
                s.Helper.Command(TrayIpcCommand.Hide);
                s.Helper.On(() => 0, 1000);
                Thread.Sleep(700);   // the window is still open, but the user knows that it was hidden
                s.Helper.ClickIcon();
                s.Helper.On(() => 0, 1000);
                Check.Until(() => w.CloseRequests == 0, "the browser answers again", 9000);
                Check.Until(() => w.Open, "open in the end, as asked for last");
                w.Block(4000);
                Thread.Sleep(50);
                s.Helper.Command(TrayIpcCommand.Hide);
                s.Helper.Command(TrayIpcCommand.Stop);
                Check.Until(() => s.Helper.Ended, "-Stop works while the browser hangs", 2000);
                Check.Until(() => w.CloseRequests == 0, "the browser answers again", 9000);
                Check.Until(() => w.Visible, "the window can be reached afterwards");
            }
        }

        // A click asks the busy browser to show its window. Until it does, the window must not be forgotten.
        public static void Icon_clicked_again_while_the_browser_is_busy_starts_nothing()
        {
            foreach (HideMode mode in new[] { HideMode.HideWindow, HideMode.DeleteTab })
            using (var s = new Scene())
            {
                s.Settings.Mode = mode;
                s.Settings.AsideExe = Scene.PowerShell;
                var w = s.WindowOf(s.StartBrowser("", ""));
                s.Start();
                s.Helper.Command(TrayIpcCommand.Hide);
                Check.Until(() => mode == HideMode.HideWindow ? w.WindowHidden : w.ButtonHidden, "hidden in mode " + mode);
                Thread.Sleep(500);
                w.Block(2000);
                Thread.Sleep(50);
                s.Helper.ClickIcon();
                Thread.Sleep(900);
                s.Helper.ClickIcon();
                Check.Until(() => w.Open, "open as soon as the browser answers");
                Check.Stays(() => w.Open && World.StartCount == 0, "open, and no second browser is started", 1000);
            }
        }

        // An update gives the program file of the browser that runs another name.
        public static void Browser_is_known_although_its_file_was_renamed()
        {
            using (var s = new Scene())
            {
                s.Settings.AsideExe = Scene.PowerShell;
                Outside.RelaunchSettleMs = 500;
                var browser = s.StartBrowser("", "");
                var w = s.WindowOf(browser);
                s.Start();
                s.Helper.Command(TrayIpcCommand.Hide);
                Check.Until(() => w.ButtonHidden, "hidden");
                World.RemoveBrowser(browser.Id);   // from now on its name says nothing
                s.Helper.LookAgain();
                Thread.Sleep(900);
                s.Helper.ClickIcon();
                Check.Until(() => w.Open, "the icon brings the window back");
                Check.That(World.StartCount == 0, "no second browser is started");
                // The name that the file had at first is the one that the new version has now.
                string first = Path.Combine(s.Folder, "Aside.exe");
                File.WriteAllText(first, "stands for the new version");
                s.Helper.Note(browser.Id, b => b.Path = first);
                s.Helper.Command(TrayIpcCommand.RestartBrowser);
                Check.Until(() => World.StartCount == 1, "started again", 12000);
                Check.SamePath(first, World.Started(0).FileName, "program");
            }
            using (var s = new Scene())
            {
                s.OpenAndStart();
                int self = Process.GetCurrentProcess().Id;
                World.RemoveBrowser(self);
                s.Helper.Note(self, b => b.Started = b.Started.AddSeconds(-1));   // the number was used before, by a browser
                s.Helper.LookAgain();
                Check.Until(() => s.Helper.Tooltip.Contains("not running"), "another program with the same number is no browser");
            }
        }

        public static void Browser_processes_that_ended_are_forgotten()
        {
            using (var s = new Scene())
            {
                s.OpenAndStart();
                var known = (Dictionary<int, BrowserProcess>)s.Helper.Get("_browsers");
                Check.Until(() => s.Helper.On(() => known.Count) == 1, "the browser that runs is known");
                // One more that ended just before the helper looks at every process again.
                s.Helper.On(() => { known[int.MaxValue - 3] = new BrowserProcess { Started = DateTime.UtcNow, Path = "ended" }; return 0; });
                s.Helper.LookAgain();
                Check.Until(() => s.Helper.On(() => known.Count) == 1, "only the browser that runs is still known");
            }
        }

        // Opening every process on every pass took nearly 5 % of one processor core in version 0.4.1.
        public static void Processes_are_opened_once_and_not_on_every_pass()
        {
            using (var s = new Scene())
            {
                s.OpenAndStart();
                Check.That(World.Opened > 20, "the first pass opens every process, not only " + World.Opened);
                int before = World.Opened;
                Thread.Sleep(2000);
                int more = World.Opened - before;
                Check.That(more < before, "only new processes are opened afterwards, not " + more);
                s.Helper.LookAgain();
                Check.Until(() => World.Opened - before - more > before / 2, "all of them again once a minute");
            }
        }

        // ---- starting the browser ----

        public static void Icon_clicked_twice_starts_the_browser_once_and_shows_it()
        {
            using (var s = new Scene())
            {
                s.Settings.AsideExe = Scene.PowerShell;
                s.Start();
                var again = s.BrowserStartsAgain("-DelayMs 1200");
                s.Helper.ClickIcon();
                Check.Until(() => World.StartCount == 1, "started");
                Thread.Sleep(600);
                s.Helper.ClickIcon();
                var w = s.WindowOf(again());
                Check.Stays(() => w.Open, "the window the user asked for is on screen", 1500);
                Check.That(World.StartCount == 1, "started once, not " + World.StartCount + " times");
                Check.That(World.Started(0).WindowStyle == ProcessWindowStyle.Normal, "started as an open window");
            }
        }

        public static void Menu_and_settings_start_the_browser_into_the_tray()
        {
            using (var s = new Scene())
            {
                s.Settings.AsideExe = Scene.PowerShell;
                s.Start();
                Check.That(s.Helper.Get("_ownedIcon") != null, "the icon is the one of the browser");
                Check.Same("Memory held by the browser: not running", s.Helper.Item("_miMemInfo", i => i.Text), "the menu without a browser");
                s.Helper.Menu("_miStart");
                Check.Until(() => World.StartCount == 1, "started");
                Check.That(World.Started(0).WindowStyle == ProcessWindowStyle.Minimized, "started minimized");
                Check.SamePath(Scene.PowerShell, World.Started(0).FileName, "program");
                // In the helper's own folder it would keep that folder from being removed.
                Check.SamePath(Path.GetDirectoryName(Scene.PowerShell), World.Started(0).WorkingDirectory, "working folder");
                Check.That(!s.Helper.Item("_miStart", i => i.Enabled), "the menu does not offer a second start");
            }
            foreach (string way in new[] { "autoStartAside", "-StartAside", "-StartAside while the helper runs" })
            using (var s = new Scene())
            {
                s.Settings.AsideExe = Scene.PowerShell;
                s.Settings.AutoStartAside = way == "autoStartAside";
                s.Settings.StartAsideNow = way == "-StartAside";
                s.Start();
                if (way == "-StartAside while the helper runs") s.Helper.Command(TrayIpcCommand.StartBrowser);
                Check.Until(() => World.StartCount == 1, "started by " + way);
                Check.That(World.Started(0).WindowStyle == ProcessWindowStyle.Minimized, "started minimized by " + way);
            }
            using (var s = new Scene())
            {
                s.Settings.AsideExe = Scene.PowerShell;
                s.Settings.AutoStartAside = true;
                s.OpenAndStart();
                s.Helper.Command(TrayIpcCommand.StartBrowser);
                Check.Stays(() => World.StartCount == 0, "a browser that runs is not started again", 700);
            }
        }

        public static void Browser_started_into_the_tray_stays_there_until_the_icon_is_clicked()
        {
            foreach (bool click in new[] { false, true })
            using (var s = new Scene())
            {
                s.Settings.AsideExe = Scene.PowerShell;
                s.Start();
                var again = s.BrowserStartsAgain("-DelayMs 800 -Minimized");
                s.Helper.Menu("_miStart");
                Check.Until(() => World.StartCount == 1, "started");
                if (click) s.Helper.ClickIcon();
                var w = s.WindowOf(again());
                Func<bool> asWanted = () => click ? w.Open : w.ButtonHidden;
                Check.Until(asWanted, click ? "the window the user asked for is on screen" : "in the tray");
                Check.Stays(() => asWanted() && World.StartCount == 1, "it stays there, started once", 1000);
            }
        }

        public static void Menu_offers_only_what_is_possible()
        {
            using (var s = new Scene())
            {
                s.Start();
                Check.That(s.Helper.Tooltip.Contains("not running"), "the icon says that there is no browser");
                Check.Same("_miStart _miExit", Offers(s), "without a browser");
                s.Open();
                s.Helper.LookAgain();   // this process was there before it became a browser
                Check.Until(() => s.Helper.Tooltip.Contains("window open"), "the icon says that the window is open");
                Check.Same("_miShow _miHide _miRestartNow _miExit", Offers(s), "with a browser");
            }
        }

        private static string Offers(Scene s)
        {
            var can = new List<string>();
            foreach (string item in new[] { "_miShow", "_miHide", "_miStart", "_miRestartNow", "_miExit", "_miMemInfo", "_miRestartInfo" })
                if (s.Helper.Item(item, i => i.Enabled)) can.Add(item);
            return string.Join(" ", can.ToArray());
        }

        public static void Own_start_script_is_used()
        {
            using (var s = new Scene())
            {
                s.Settings.AsideExe = Scene.PowerShell;
                s.Settings.AsideUpScript = Path.Combine(s.Folder, "aside-up.ps1");
                File.WriteAllText(s.Settings.AsideUpScript, "# start script of a test");
                s.Start();
                s.Helper.Menu("_miStart");
                Check.Until(() => World.StartCount == 1, "started");
                Check.That(World.Started(0).Arguments.Contains("-File \"" + s.Settings.AsideUpScript + "\""), "the script is run");
                Check.SamePath(s.Folder, World.Started(0).WorkingDirectory, "working folder");
            }
        }

        public static void Failed_start_is_told_and_can_be_tried_again()
        {
            using (var s = new Scene())
            {
                s.Settings.AsideExe = Scene.PowerShell;
                s.Start();
                World.OnStart = info => { throw new InvalidOperationException("refused"); };
                s.Helper.Menu("_miStart");
                Check.Until(() => World.Told("could not be started"), "the user is told");
                Check.Until(() => s.Helper.Item("_miStart", i => i.Enabled), "the menu offers it again");
            }
        }

        public static void Start_without_a_window_is_told()
        {
            using (var s = new Scene())
            {
                s.Settings.AsideExe = Scene.PowerShell;
                s.Start();
                s.Helper.ClickIcon();
                Check.Until(() => World.StartCount == 1, "started");
                Thread.Sleep(500);
                Check.That(World.MessageCount == 0, "nothing is wrong yet");
                s.Helper.Set("_launchedTicks", NativeMethods.AwakeTime().AddSeconds(-31).Ticks);
                Check.Until(() => World.Told("no window has appeared"), "after 30 s without a window the user is told");
            }
        }

        // The first start after sign-in can take longer than 30 s.
        public static void Slow_start_is_waited_for_while_the_browser_runs()
        {
            using (var s = new Scene())
            {
                Outside.RelaunchSettleMs = 90000;
                s.Settings.AsideExe = Scene.PowerShell;
                s.Start();
                var again = s.BrowserStartsAgain("-DelayMs 60000");   // runs, but has no window during this case
                s.Helper.ClickIcon();
                again();
                Check.Until(() => !(bool)s.Helper.Get("_launchingAside"), "the start is over");
                s.Helper.Set("_launchedTicks", NativeMethods.AwakeTime().AddSeconds(-31).Ticks);
                Check.Stays(() => World.MessageCount == 0, "no false alarm while the browser is still starting", 1500);
                s.Helper.ClickIcon();
                Check.Stays(() => World.StartCount == 1, "a second click does not start it a second time", 700);
                s.Helper.Set("_launchedTicks", NativeMethods.AwakeTime().AddSeconds(-91).Ticks);
                Check.Until(() => World.Told("no window has appeared"), "after 90 s without a window the user is told");
            }
        }

        public static void Unknown_browser_location_is_told_and_learned()
        {
            using (var s = new Scene())
            {
                s.Start();
                s.Helper.ClickIcon();
                Check.Until(() => World.Told("program file was not found"), "the user is told");
                Check.That(World.StartCount == 0, "nothing is started");
                Check.That(s.Helper.Get("_ownedIcon") == null, "without its program file the browser's icon is not known");
                s.WindowOf(s.StartBrowser("", ""));
                string kept = "\"asideExe\":" + AsideTrayContext.JsonText(Scene.PowerShell);
                Check.Until(() => File.Exists(s.Settings.PrefsPath) && s.Prefs.IndexOf(kept, StringComparison.OrdinalIgnoreCase) >= 0,
                    "the place of the running browser is remembered");
                Check.That(s.Helper.On(() => ((NotifyIcon)s.Helper.Get("_tray")).Icon == s.Helper.Get("_ownedIcon")), "the icon becomes the browser's");
            }
        }

        // The helper starts the browser for the user, so it must not remember a place that somebody else can change.
        public static void Browser_on_a_network_share_is_not_remembered()
        {
            using (var s = new Scene())
            {
                string share = @"\\.\" + Scene.PowerShell;   // begins like the name of a share, and the file exists on every PC
                Check.That(File.Exists(share), "the file is found by this name");
                var browser = s.StartBrowser("", "");
                s.WindowOf(browser);
                s.Start();
                Check.Until(() => (string)s.Helper.Get("_asideExe") != "", "the place of the running browser is remembered");
                s.Helper.Note(browser.Id, b => b.Path = share);
                s.Helper.Set("_asideExe", "");
                Check.Stays(() => (string)s.Helper.Get("_asideExe") == "", "a place on a share is not remembered", 1500);
            }
        }

        // ---- restarting the browser ----

        public static void Restart_closes_opens_again_and_goes_back_to_the_tray()
        {
            using (var s = new Scene())
            {
                // Windows opens links and files with --single-argument: what follows is a name that somebody else chose.
                var browser = s.StartBrowser("", "\"--user-data-dir=C:\\my profile\" --new-window --single-argument Invoice --gpu-launcher=x.exe");
                var w = s.WindowOf(browser);
                s.Start();
                s.Helper.Command(TrayIpcCommand.Hide);
                Check.Until(() => w.ButtonHidden, "hidden");
                var again = s.BrowserStartsAgain("-DelayMs 300");
                s.Helper.Menu("_miRestartNow");
                Check.Until(() => browser.HasExited, "the browser ends by itself", 10000);
                var second = s.WindowOf(again());
                Check.SamePath(Scene.PowerShell, World.Started(0).FileName, "program");
                // PowerShell plays the browser here, so its own options with one "-" are carried along, too.
                Check.Same("--restore-last-session --NoProfile --NonInteractive --ExecutionPolicy --File \"--user-data-dir=C:\\my profile\"",
                    World.Started(0).Arguments, "options");
                Check.SamePath(Path.GetDirectoryName(Scene.PowerShell), World.Started(0).WorkingDirectory, "working folder");
                Check.That(World.Started(0).WindowStyle == ProcessWindowStyle.Minimized, "started minimized");
                Check.Until(() => second.ButtonHidden, "the new window goes to the tray");
                Check.Until(() => World.Told("was restarted"), "the user is told");
                Check.Stays(() => second.ButtonHidden && World.StartCount == 1, "in the tray, started once", 1500);
                Check.That(s.Helper.Item("_miLastRestart", i => i.Available && i.Text.Contains("done")), "the menu shows the last restart");
                s.Helper.ClickIcon();
                Check.Until(() => second.Open, "the icon opens it");
                Check.Stays(() => second.Open, "the window is open", 1500);
            }
        }

        public static void Restart_of_an_open_window_opens_it_again()
        {
            using (var s = new Scene())
            {
                var browser = s.StartBrowser("", "");
                s.WindowOf(browser);
                s.Start();
                var again = s.BrowserStartsAgain("");
                s.Helper.Command(TrayIpcCommand.RestartBrowser);
                Check.Until(() => browser.HasExited, "the browser ends by itself", 10000);
                var second = s.WindowOf(again());
                Check.Stays(() => second.Open, "a window that was open is open again", 2000);
                Check.That(World.Started(0).WindowStyle == ProcessWindowStyle.Normal, "started as an open window");
            }
        }

        public static void Icon_clicked_during_a_restart_leaves_the_window_open()
        {
            foreach (int wait in new[] { 0, 900 })   // the closed window is still on the helper's list, or not any more
            using (var s = new Scene())
            {
                s.Settings.AsideExe = Scene.PowerShell;   // a second start would be possible
                var browser = s.StartBrowser("", "");
                var w = s.WindowOf(browser);
                s.Start();
                s.Helper.Command(TrayIpcCommand.Hide);
                Check.Until(() => w.ButtonHidden, "hidden");
                var again = s.BrowserStartsAgain("-DelayMs 1800");
                s.Helper.Menu("_miRestartNow");
                Check.Until(() => World.StartCount == 1, "started again", 12000);
                Thread.Sleep(wait);
                s.Helper.ClickIcon();
                var second = s.WindowOf(again());
                Check.Stays(() => second.Open, "the window the user asked for is on screen", 2000);
                Check.That(World.StartCount == 1, "started once, not " + World.StartCount + " times");
            }
        }

        public static void Icon_clicked_during_a_restart_opens_a_window_that_comes_up_minimized()
        {
            using (var s = new Scene())
            {
                s.Settings.AsideExe = Scene.PowerShell;
                var browser = s.StartBrowser("", "");
                var w = s.WindowOf(browser);
                s.Start();
                s.Helper.Command(TrayIpcCommand.Hide);
                Check.Until(() => w.ButtonHidden, "hidden");
                var again = s.BrowserStartsAgain("-DelayMs 800 -Minimized");
                s.Helper.Menu("_miRestartNow");
                Check.Until(() => World.StartCount == 1, "started again", 12000);
                Check.That(World.Started(0).WindowStyle == ProcessWindowStyle.Minimized, "the start asked for a minimized window");
                s.Helper.ClickIcon();
                var second = s.WindowOf(again());
                Check.Until(() => second.Open, "the window the user asked for is on screen");
                Check.Stays(() => second.Open && World.StartCount == 1, "it stays there, started once", 1500);
            }
        }

        public static void Click_during_one_restart_does_not_change_the_next()
        {
            using (var s = new Scene())
            {
                var w = s.WindowOf(s.StartBrowser("", ""));
                s.Start();
                foreach (bool click in new[] { true, false })
                {
                    s.Helper.Command(TrayIpcCommand.Hide);
                    Check.Until(() => w.ButtonHidden, "hidden");
                    int before = World.StartCount;
                    var again = s.BrowserStartsAgain("-DelayMs 500");
                    s.Helper.Command(TrayIpcCommand.RestartBrowser);
                    Check.Until(() => World.StartCount == before + 1, "started again", 12000);
                    if (click) s.Helper.ClickIcon();
                    w = s.WindowOf(again());
                    Check.Until(() => !(bool)s.Helper.Get("_restarting"), "the restart is over", 10000);
                    Check.Until(() => click ? w.Open : w.ButtonHidden, click ? "on screen after the click" : "in the tray without a click");
                    Check.Stays(() => click ? w.Open : w.ButtonHidden, "it stays there", 1000);
                }
            }
        }

        // The helper minimizes what the restarted browser opens, but it must not fight with the user.
        public static void Window_brought_back_after_a_restart_stays_open()
        {
            using (var s = new Scene())
            {
                var w = s.WindowOf(s.StartBrowser("", ""));
                s.Start();
                s.Helper.Command(TrayIpcCommand.Hide);
                Check.Until(() => w.ButtonHidden, "hidden");
                var again = s.BrowserStartsAgain("");
                s.Helper.Command(TrayIpcCommand.RestartBrowser);
                w = s.WindowOf(again());
                Check.Until(() => w.ButtonHidden, "the new window goes to the tray");
                Check.Until(() => !(bool)s.Helper.Get("_restarting"), "the restart is over", 10000);
                // The helper minimizes new windows for a few seconds. Here it goes on, so it has to notice the user, who
                // brings the window back again and again (Alt+Tab). It may take the window away twice, but not every time.
                s.Helper.Set("_rehideUntilTicks", NativeMethods.AwakeTime().AddMinutes(1).Ticks);
                int taken = -1;
                do
                {
                    Check.That(++taken < 3, "a window that the user brings back stays open");
                    Check.Until(() => w.ButtonHidden && s.Helper.Note(w, e => e.Settled), "hidden");
                    Native.ShowWindow(w.Handle, NativeMethods.SW_RESTORE);
                }
                while (Check.Within(3000, () => !w.Open));
            }
        }

        public static void Restart_waits_for_a_page_that_asks()
        {
            using (var s = new Scene())
            {
                Outside.CloseWaitMs = 1000;
                var browser = s.StartBrowser("-Asks", "");
                var w = s.WindowOf(browser);
                s.Start();
                s.Helper.Command(TrayIpcCommand.Hide);
                Check.Until(() => w.ButtonHidden, "hidden");
                var again = s.BrowserStartsAgain("");
                s.Helper.Menu("_miRestartNow");
                Check.Until(() => w.Open, "the window with the question is shown");
                Check.Until(() => World.Told("asks before it closes"), "the user is told");
                Check.That(!browser.HasExited && World.StartCount == 0, "nothing is ended or started without the answer");
                Check.That(s.Helper.Item("_miExit", i => i.Enabled), "the helper can be ended meanwhile");
                w.AskBeforeClose(false);
                w.Close();
                var second = s.WindowOf(again());
                Check.Stays(() => second.Open, "the browser is open again, on screen", 1500);
                Check.Until(() => s.Helper.Item("_miLastRestart", i => i.Available && i.Text.Contains("done")), "the menu shows the restart as done");
                Check.That(World.MessageCount == 1, "nothing else is said");
            }
        }

        public static void Page_that_goes_on_asking_is_left_alone()
        {
            using (var s = new Scene())
            {
                Outside.CloseWaitMs = 500;
                Outside.PromptWaitMs = 1500;
                s.Settings.AutoRestart = true;
                s.Settings.RestartAfterHours = 0.0001;
                var browser = s.StartBrowser("-Asks", "");
                var w = s.WindowOf(browser);
                s.Start();
                s.Helper.Command(TrayIpcCommand.RestartBrowser);
                Check.Until(() => World.Told("asks before it closes"), "the user is told");
                s.Helper.Command(TrayIpcCommand.RestartBrowser);
                Check.Until(() => World.Told("starting or restarting"), "a second request is answered");
                Check.Same("backoff", Later(s), "the helper gives up for some hours");
                Check.That(w.Open && !browser.HasExited && World.StartCount == 0, "the browser is left as it is");
                Check.That(w.CloseRequests == 1, "asked to close once, not " + w.CloseRequests + " times");
                Check.That(s.Helper.Item("_miLastRestart", i => i.Text).Contains("a page kept it open"), "the menu says so");
            }
        }

        public static void Browser_that_stays_without_a_window_gets_its_window_back()
        {
            using (var s = new Scene())
            {
                Outside.CloseWaitMs = 800;
                Outside.SlowExitWaitMs = 800;
                s.Settings.AutoRestart = true;
                s.Settings.RestartAfterHours = 0.0001;
                var browser = s.StartBrowser("-StaysWithoutWindow", "");
                var w = s.WindowOf(browser);
                s.Start();
                var second = s.BrowserStartsAgain("");
                s.Helper.Command(TrayIpcCommand.RestartBrowser);
                Check.Until(() => !w.Exists, "the window closes");
                Check.Until(() => World.StartCount == 1, "a window is asked for again");
                Check.That(!browser.HasExited, "the browser is not ended by force");
                Check.Until(() => World.Told("did not end after its window closed"), "the user is told");
                s.WindowOf(second());
                Check.That(s.Helper.Item("_miLastRestart", i => i.Text).Contains("did not end"), "the menu says so");
            }
        }

        public static void Browser_that_did_not_end_is_not_restarted_automatically_again()
        {
            using (var s = new Scene())
            {
                Outside.CloseWaitMs = 400;
                Outside.SlowExitWaitMs = 400;
                s.Settings.AutoRestart = true;
                s.Settings.RestartAfterHours = 0.0001;
                var w = s.OpenAndStart();   // a window of this process, which goes on without it
                World.OnStart = info => s.Open();
                s.Helper.Command(TrayIpcCommand.RestartBrowser);
                Check.Until(() => World.Told("did not end after its window closed"), "the user is told");
                Check.That(!w.Exists && World.StartCount == 1, "the window was closed and opened again");
                Check.Same("backoff", Later(s), "right after a restart that did not work");
                s.Helper.Set("_backoffUntilTicks", 0L);
                Check.Same("no-exit-earlier", s.Helper.Decide(), "when that pause is over");
            }
        }

        public static void Browser_that_ends_slowly_is_started_again()
        {
            using (var s = new Scene())
            {
                Outside.CloseWaitMs = 500;
                Outside.SlowExitWaitMs = 20000;
                var browser = s.StartBrowser("-StaysWithoutWindow", "");
                var w = s.WindowOf(browser);
                s.Start();
                var second = s.BrowserStartsAgain("");
                s.Helper.Command(TrayIpcCommand.RestartBrowser);
                Check.Until(() => !w.Exists, "the window closes");
                Check.Stays(() => World.StartCount == 0, "nothing is started while the old browser runs", 1500);
                browser.Kill();   // the end that took so long
                s.WindowOf(second());
                Check.That(World.StartCount == 1, "started once");
                Check.Until(() => s.Helper.Item("_miLastRestart", i => i.Available && i.Text.Contains("done")), "the menu shows the restart as done");
            }
        }

        public static void Exit_during_a_restart_waits_until_the_browser_is_back()
        {
            using (var s = new Scene())
            {
                var browser = s.StartBrowser("", "");
                var w = s.WindowOf(browser);
                s.Start();
                s.Helper.Command(TrayIpcCommand.Hide);
                Check.Until(() => w.ButtonHidden, "hidden");
                w.Block(1500);
                var again = s.BrowserStartsAgain("");
                s.Helper.Command(TrayIpcCommand.RestartBrowser);
                Thread.Sleep(300);
                s.Helper.Command(TrayIpcCommand.Stop);
                Check.Stays(() => !s.Helper.Ended || World.StartCount == 1, "the helper does not leave the browser closed", 1000);
                Check.Until(() => s.Helper.Ended, "the helper ends afterwards", 15000);
                Check.That(World.StartCount == 1, "started again");
                Check.That(World.Started(0).WindowStyle == ProcessWindowStyle.Normal, "started as an open window");
                var second = s.WindowOf(again());
                Check.Stays(() => second.Open, "the window is on screen, because nobody could bring it back", 800);
            }
        }

        public static void Restart_that_cannot_open_the_browser_is_told()
        {
            using (var s = new Scene())
            {
                s.Settings.AutoRestart = true;
                var browser = s.StartBrowser("", "");
                s.WindowOf(browser);
                s.Start();
                World.OnStart = info => { throw new InvalidOperationException("refused"); };
                s.Helper.Command(TrayIpcCommand.RestartBrowser);
                Check.Until(() => World.Told("could not be opened again"), "the user is told", 15000);
                Check.That(World.StartCount == 2, "tried twice");
                Check.That(s.Helper.Item("_miLastRestart", i => i.Text).Contains("could not open it again"), "the menu says so");
                s.WindowOf(s.StartBrowser("", ""));   // the user opens it
                Check.Same("backoff", Later(s), "right after a restart that did not work");
            }
        }

        public static void Restarted_browser_without_a_window_is_told_and_not_started_twice()
        {
            using (var s = new Scene())
            {
                Outside.RelaunchSettleMs = 1500;
                var browser = s.StartBrowser("", "");
                s.WindowOf(browser);
                s.Start();
                s.Helper.Command(TrayIpcCommand.RestartBrowser);
                Check.Until(() => World.StartCount == 1, "started again", 12000);
                Check.Stays(() => World.MessageCount == 0, "still waiting for the window", 700);
                Check.Until(() => World.Told("could not be opened again"), "the user is told");
                Check.That(World.StartCount == 1, "started once");
            }
        }

        public static void Browser_stays_closed_when_Windows_is_closing()
        {
            using (var s = new Scene())
            {
                var browser = s.StartBrowser("", "");
                var w = s.WindowOf(browser);
                s.Start();
                w.Block(1200);
                s.Helper.Command(TrayIpcCommand.RestartBrowser);
                Check.Until(() => (bool)s.Helper.Get("_restarting"), "the restart has begun");
                s.Helper.SessionEnds();
                Check.Until(() => browser.HasExited, "the browser ends", 10000);
                Check.Stays(() => World.StartCount == 0, "nothing is started while Windows closes", 1000);
            }
        }

        // First Windows asks every program whether the session may end, and each of them can still say no.
        public static void Browser_waits_until_Windows_has_decided_about_a_sign_out()
        {
            foreach (bool cancelled in new[] { false, true })
            using (var s = new Scene())
            {
                var browser = s.StartBrowser("", "");
                s.WindowOf(browser);
                s.Start();
                s.Helper.SessionMayEnd();
                s.Helper.Command(TrayIpcCommand.RestartBrowser);
                Check.Until(() => browser.HasExited, "the browser ends", 10000);
                Check.Stays(() => World.StartCount == 0, "nothing is started before Windows has decided", 1500);
                if (cancelled) Check.Until(() => World.StartCount == 1, "the browser is opened again when nothing came of it", 15000);
                else
                {
                    s.Helper.SessionEnds();
                    Check.Stays(() => World.StartCount == 0, "nothing is started while Windows closes", 1000);
                }
            }
        }

        public static void Restart_that_cannot_happen_says_why()
        {
            using (var s = new Scene())
            {
                s.Start();
                s.Helper.Command(TrayIpcCommand.RestartBrowser);
                Check.Until(() => World.Told("The browser is not running"), "the user is told that there is no browser");
                World.AddBrowser(ToolPid());
                s.Helper.LookAgain();
                Check.Until(() => !s.Helper.Tooltip.Contains("not running"), "a browser runs, but has no window");
                s.Helper.Command(TrayIpcCommand.RestartBrowser);
                Check.Until(() => World.Told("No browser window is open"), "the user is told that there is no window");
            }
            using (var s = new Scene())
            {
                var w = s.OpenAndStart();
                s.Helper.Note(Process.GetCurrentProcess().Id, b => b.Path = Path.Combine(s.Folder, "gone.exe"));
                s.Helper.Set("_asideExe", "");
                s.Helper.Command(TrayIpcCommand.RestartBrowser);
                Check.Until(() => World.Told("The program file to open the browser again was not found"), "the user is told that the file is gone");
                Check.That(w.CloseRequests == 0 && World.StartCount == 0, "nothing is closed or started");
            }
        }

        public static void Restart_is_refused_with_two_windows_or_a_running_tool()
        {
            using (var s = new Scene())
            {
                var one = s.Open();
                var two = s.Open();
                s.Start();
                s.Helper.Menu("_miRestartNow");
                Check.Until(() => World.Told("two or more windows"), "the user is told why");
                two.Destroy();
                Check.Until(() => !s.Helper.Watches(two), "one window is left");
                World.AddTool(Process.GetCurrentProcess().SessionId == 0 ? 4 : ToolPid());
                s.Helper.Set("_recheckProcessesAt", 0L);
                s.Helper.Menu("_miRestartNow");
                Check.Until(() => World.Told("command line tool is working"), "the user is told why");
                Check.That(one.CloseRequests == 0 && World.StartCount == 0, "nothing is closed or started");
            }
        }

        public static void Invisible_window_of_the_browser_prevents_the_restart()
        {
            using (var s = new Scene())
            {
                var one = s.Open();
                var two = s.Open();
                Native.ShowWindow(two.Handle, NativeMethods.SW_HIDE);   // hidden by the browser itself, not by a helper
                s.Start();
                s.Helper.Menu("_miRestartNow");
                Check.Until(() => World.Told("a window that is not visible"), "the user is told why");
                Check.That(one.CloseRequests == 0 && World.StartCount == 0, "nothing is closed or started");
                Check.That(two.WindowHidden, "the invisible window stays as it is");
            }
        }

        // Any other running process can play the command line tool: only its number counts.
        private static int ToolPid()
        {
            using (var self = Process.GetCurrentProcess())
            foreach (int pid in NativeMethods.ProcessIds())
                if (pid > 4 && pid != self.Id) return pid;
            return 4;
        }

        public static void Automatic_restart_needs_every_condition()
        {
            using (var s = new Scene())
            {
                s.Settings.AutoRestart = true;
                s.Settings.RestartAtGB = 0.05;
                var browser = s.StartBrowser("-SharedMB 100", "");
                var w = s.WindowOf(browser);
                s.Start();
                bool measured;
                using (var self = Process.GetCurrentProcess()) measured = MemoryProbe.SharedCommit(self.Id) >= 0;
                if (!measured)
                {
                    // Windows Server 2022 and older versions of Windows 10 do not report this memory. The helper has to
                    // say so, and hours take the place of the memory.
                    Check.Same("unmeasurable", s.Helper.Decide(), "without a number from Windows");
                    s.Helper.Set("_restartAfterHours", 0.0001);
                }
                Check.Same("window-open", s.Helper.Decide(), "with an open window");
                Check.That(s.Helper.Item("_miRestartInfo", i => i.Text).Contains("once the window is in the tray"), "the menu says what is missing");
                Check.That(s.Helper.Item("_miMemInfo", i => i.Text).Contains(measured ? "0.1 GB" : "cannot be measured"), "the menu shows the memory");
                s.Helper.Command(TrayIpcCommand.Hide);
                Check.Until(() => w.ButtonHidden, "hidden");
                World.Idle = 599;
                Check.Same("not-idle", s.Helper.Decide(), "one second before the 10 minutes are over");
                World.Idle = 600;
                World.FullScreen = true;
                Check.Same("full-screen", s.Helper.Decide(), "with a full-screen program");
                World.FullScreen = false;
                World.Sound = true;
                Check.Same("media-playing", s.Helper.Decide(), "while sound is playing");
                Check.That(w.CloseRequests == 0 && World.StartCount == 0, "nothing was closed so far");
                World.Sound = false;
                var again = s.BrowserStartsAgain("");
                Check.Same("restart", s.Helper.Decide(), "when nothing is in the way");
                var second = s.WindowOf(again());
                Check.Until(() => second.ButtonHidden, "the new window goes to the tray");
                Check.That(browser.HasExited, "the old browser ended");
                Check.Until(() => World.Told(measured ? "was restarted (it was holding 0.1 GB)." : "was restarted. "), "the user is told");
                Check.Same("backoff", Later(s), "right after a restart");
            }
        }

        // The help for people who leave automatic restart off.
        public static void Memory_far_over_the_limit_is_told_once_an_hour()
        {
            using (var s = new Scene())
            {
                s.Settings.RestartAtGB = 0.04;   // less than half of what the browser holds
                s.WindowOf(s.StartBrowser("-SharedMB 100", ""));
                bool measured;
                using (var self = Process.GetCurrentProcess()) measured = MemoryProbe.SharedCommit(self.Id) >= 0;
                s.Start();
                Check.Same("off", s.Helper.Decide(), "automatic restart is off");
                s.Helper.On(() => 0);
                if (!measured)   // see above: this Windows does not report the memory
                {
                    Check.That(World.MessageCount == 0, "nothing is said about memory that nobody can measure");
                    return;
                }
                Check.That(World.Told("holding a lot of memory"), "the user is told");
                Check.That(World.MessageCount == 1, "not again within the hour");
                s.Helper.Set("_lastBalloonUtc", DateTime.UtcNow.AddMinutes(-61));
                s.Helper.Decide();
                Check.Until(() => World.MessageCount == 2, "again after an hour");
            }
        }

        private static string Later(Scene s)
        {
            Check.Until(() => !(bool)s.Helper.Get("_restarting"), "the restart is over", 10000);
            return s.Helper.Decide();
        }

        public static void Sound_is_checked_last_and_does_not_hold_up_the_helper()
        {
            using (var s = new Scene())
            {
                s.Settings.AutoRestart = true;
                s.Settings.RestartAfterHours = 0.0001;
                var w = s.OpenAndStart();
                s.Helper.Command(TrayIpcCommand.Hide);
                Check.Until(() => w.ButtonHidden, "hidden");
                World.Idle = 10;
                Check.Same("not-idle", s.Helper.Decide(), "decision");
                Check.That(World.SoundChecks == 0, "sound is not looked at while something else is in the way");
                World.Idle = 3600;
                World.Sound = true;
                World.SoundDelayMs = 1500;
                s.Helper.Set("_lastCliSeenUtc", DateTime.UtcNow.AddHours(-1));
                s.Helper.Set("_lastPolicyCheck", DateTime.MinValue);
                Check.Until(() => World.SoundChecks == 1, "sound is looked at");
                s.Helper.On(() => 0, 700);
                Check.Until(() => (string)s.Helper.Get("_lastDecision") == "media-playing", "the answer counts when it comes");
                Check.That(w.CloseRequests == 0, "nothing is closed");
            }
        }

        public static void Automatic_restart_stays_off_when_it_is_off()
        {
            using (var s = new Scene())
            {
                s.Settings.RestartAtGB = 0.05;
                Check.That(!s.Settings.AutoRestart, "off unless it was turned on");
                var browser = s.StartBrowser("-SharedMB 100", "");
                var w = s.WindowOf(browser);
                s.Start();
                s.Helper.Command(TrayIpcCommand.Hide);
                Check.Until(() => w.ButtonHidden, "hidden");
                Check.Same("off", s.Helper.Decide(), "decision");
                Check.Stays(() => w.Exists && World.StartCount == 0, "nothing happens", 1000);
                Check.That(s.Helper.Item("_miRestartInfo", i => i.Text) == "Automatic restart: off", "the menu says that it is off");
                s.Helper.Menu("_miAutoRestart");
                Check.Until(() => World.Told("Unsaved input"), "turning it on tells what can be lost");
                Check.That(s.Prefs.Contains("\"autoRestart\":true"), "the choice is saved");
                Check.That(s.Helper.Item("_miAutoRestart", i => i.Checked), "the menu shows it as on");
                int told = World.MessageCount;
                s.Helper.Menu("_miAutoRestart");
                Check.That(s.Prefs.Contains("\"autoRestart\":false") && !s.Helper.Item("_miAutoRestart", i => i.Checked), "it can be turned off again");
                Check.Same("off", s.Helper.Decide(), "decision after that");
                Check.That(World.MessageCount == told, "turning it off needs no warning");
            }
        }

        public static void Command_line_tool_seen_a_moment_ago_delays_the_restart()
        {
            using (var s = new Scene())
            {
                s.Settings.AutoRestart = true;
                s.Settings.RestartAfterHours = 0.0001;
                s.Settings.RestartCliQuietMinutes = 90;
                var w = s.OpenAndStart();
                s.Helper.Command(TrayIpcCommand.Hide);
                Check.Until(() => w.ButtonHidden, "hidden");
                Check.Same("cli-recent", s.Helper.DecideNow(), "right after the helper started: it cannot know what ran before");
                Check.Same("cli-recent", s.Helper.Decide(), "60 of 90 quiet minutes");
                int tool = ToolPid();
                World.AddTool(tool);
                s.Helper.Set("_recheckProcessesAt", 0L);
                Check.Same("cli-running", s.Helper.DecideNow(), "while the tool runs");
                World.RemoveTool(tool);
                s.Helper.Set("_cliQuietMinutes", 30);
                s.Helper.Set("_recheckProcessesAt", 0L);
                Check.Until(() => !(bool)s.Helper.Get("_cliAlive"), "the tool has ended");
                Check.Same("cli-recent", s.Helper.DecideNow(), "a moment after the tool ended");
            }
        }

        // The cases above say how long the user has been away and whether sound is playing. These two ask Windows.
        public static void Time_since_the_last_input_comes_from_Windows()
        {
            Func<uint> lastInput = () =>
            {
                var last = new LASTINPUTINFO();
                last.cbSize = (uint)Marshal.SizeOf(typeof(LASTINPUTINFO));
                if (!NativeMethods.GetLastInputInfo(ref last)) throw new Failed("Windows does not say when the last input was");
                return last.dwTime;
            };
            Check.Until(() =>
            {
                uint before = lastInput();
                int got = NativeMethods.IdleSeconds();
                uint passed = unchecked((uint)Environment.TickCount - before);
                if (passed < 100 || lastInput() != before) return false;   // somebody uses this PC: right at an input every answer is 0
                Check.That(Math.Abs(got - (long)(passed / 1000)) <= 1, (passed / 1000) + " seconds since the last input, not " + got);
                return true;
            }, "a moment without mouse and keyboard");
        }

        public static void Sound_of_a_program_is_noticed()
        {
            HashSet<int> me = new HashSet<int>(), others = new HashSet<int>();
            using (var self = Process.GetCurrentProcess()) me.Add(self.Id);
            others.Add(ToolPid());
            if (Native.waveOutGetNumDevs() == 0)   // for example on GitHub's servers
            {
                Check.That(AudioActivity.Probe(me) != AudioState.Playing, "no sound without a sound device");
                return;
            }
            byte[] silence = SilentWave(2);   // an open stream counts as sound, so nothing has to be heard
            IntPtr memory = Marshal.AllocHGlobal(silence.Length);
            Marshal.Copy(silence, 0, memory, silence.Length);
            try
            {
                Check.That(AudioActivity.Probe(me) == AudioState.Silent, "silent at first");
                Check.That(Native.PlaySound(memory, IntPtr.Zero, 0x000D), "the stream opens");   // from memory, looped, in the background
                Check.Until(() => AudioActivity.Probe(me) == AudioState.Playing, "the sound of this process is noticed");
                Check.That(AudioActivity.Probe(others) == AudioState.Silent, "it belongs to this process only");
                Native.PlaySound(IntPtr.Zero, IntPtr.Zero, 0);
                Check.Until(() => AudioActivity.Probe(me) == AudioState.Silent, "silent again");
            }
            finally
            {
                Native.PlaySound(IntPtr.Zero, IntPtr.Zero, 0);
                Marshal.FreeHGlobal(memory);
            }
        }

        private static byte[] SilentWave(int seconds)
        {
            const int rate = 8000;
            var wave = new MemoryStream();
            var w = new BinaryWriter(wave);
            w.Write(Encoding.ASCII.GetBytes("RIFF")); w.Write(36 + rate * seconds * 2);
            w.Write(Encoding.ASCII.GetBytes("WAVEfmt ")); w.Write(16);
            w.Write((short)1); w.Write((short)1); w.Write(rate); w.Write(rate * 2); w.Write((short)2); w.Write((short)16);
            w.Write(Encoding.ASCII.GetBytes("data")); w.Write(rate * seconds * 2);
            w.Write(new byte[rate * seconds * 2]);
            return wave.ToArray();
        }

        // ---- settings and texts ----

        public static void Every_setting_reaches_the_helper_and_the_file()
        {
            using (var s = new Scene())
            {
                s.Settings.Mode = HideMode.HideWindow;
                s.Settings.AutoStartAside = true;
                s.Settings.CloseToTray = false;
                s.Settings.AutoRestart = true;
                s.Settings.RestartAtGB = 6.5;
                s.Settings.RestartAfterHours = 24;
                s.Settings.RestartIdleMinutes = 7;
                s.Settings.RestartCliQuietMinutes = 21;
                s.Settings.Language = "ko";
                s.Settings.AsideExe = Scene.PowerShell;
                s.Settings.StoredAsideExe = "C:\\kept\\Aside.exe";
                s.Start();
                s.Helper.Menu("_miAutoStart");
                Check.Same("{\"mode\":\"HideWindow\",\"autoStartAside\":false,\"closeToTray\":false,\"autoRestart\":true,\"restartAtGB\":6.5,"
                    + "\"restartAfterHours\":24,\"restartIdleMinutes\":7,\"restartCliQuietMinutes\":21,\"language\":\"ko\","
                    + "\"asideExe\":\"C:\\\\kept\\\\Aside.exe\",\"welcomeShown\":true}", s.Prefs, "the settings file");
            }
        }

        public static void Setting_that_cannot_be_saved_is_told()
        {
            using (var s = new Scene())
            {
                string blocked = Path.Combine(s.Folder, "file");
                File.WriteAllText(blocked, "not a folder");
                s.Settings.PrefsPath = Path.Combine(blocked, "prefs.json");
                s.Start();
                s.Helper.Menu("_miAutoStart");
                Check.Until(() => World.Told("could not be saved"), "the user is told");
                Check.That(s.Helper.Item("_miAutoStart", i => i.Checked), "it works for now");
            }
        }

        public static void Settings_that_cannot_be_read_are_told_and_kept()
        {
            using (var s = new Scene())
            {
                const string broken = "{ \"closeToTray\": false, ";
                File.WriteAllText(s.Settings.PrefsPath, broken);
                File.WriteAllText(s.Settings.PrefsPath + ".bad", "from an earlier time");
                s.Settings.PrefsUnreadable = true;
                s.Settings.WelcomeShown = false;
                s.OpenAndStart();
                Check.That(World.Told("could not be read") && World.MessageCount == 1, "the user is told that, and not how it works");
                Check.That(((string)s.Helper.Get("_storedAsideExe")).Length > 0, "the helper has learned something that it would save");
                Check.Same(broken, s.Prefs, "the file is left to the user");
                s.Helper.Menu("_miAutoStart");
                Check.That(s.Prefs.Contains("\"autoStartAside\":true"), "a choice in the menu is saved");
                Check.Same(broken, File.ReadAllText(s.Settings.PrefsPath + ".bad"), "the old file is kept");
                s.Helper.Menu("_miAutoStart");
                Check.That(s.Prefs.Contains("\"autoStartAside\":false"), "the next choice is saved, too");
                Check.Same(broken, File.ReadAllText(s.Settings.PrefsPath + ".bad"), "the old file is still kept");
            }
        }

        public static void Language_follows_Windows_unless_one_is_chosen()
        {
            Thread thread = Thread.CurrentThread;
            foreach (string windows in new[] { "ko-KR", "en-US", "de-DE" })
            {
                thread.CurrentUICulture = System.Globalization.CultureInfo.GetCultureInfo(windows);
                UiText.Use("auto");
                Check.That(UiText.Korean == (windows == "ko-KR"), "\"auto\" on a Windows in " + windows);
                UiText.Use("ko");
                Check.That(UiText.Korean, "\"ko\" on a Windows in " + windows);
                UiText.Use("en");
                Check.That(!UiText.Korean, "\"en\" on a Windows in " + windows);
            }
        }

        public static void First_start_says_where_the_icon_is_and_only_once()
        {
            using (var s = new Scene())
            {
                s.Settings.WelcomeShown = false;
                s.Start();
                Check.That(World.Told("next to the clock") && World.Told("now hides it here"), "the first start tells where the icon is");
                Check.That(s.Prefs.Contains("\"welcomeShown\":true"), "that is remembered");
            }
            using (var s = new Scene())
            {
                s.Settings.WelcomeShown = false;
                s.Settings.CloseToTray = false;
                s.Start();
                Check.That(World.Told("next to the clock") && World.Told("that you minimize now hides here"), "nothing is promised about the X while it is off");
            }
            using (var s = new Scene())
            {
                s.Start();
                s.Helper.Command(TrayIpcCommand.AlreadyRunning);
                Check.Until(() => World.Told("Already running. Click the icon"), "a second start is answered");
                Check.That(World.MessageCount == 1, "no welcome on later starts");
                s.Helper.Command(TrayIpcCommand.OptionsNotUsed);
                Check.Until(() => World.Told("the options of this start were not used"), "a second start with options is answered");
            }
        }

        public static void Menu_is_complete_in_both_languages()
        {
            foreach (string language in new[] { "en", "ko" })
            using (var s = new Scene())
            {
                s.Settings.Language = language;
                s.Settings.Version = "9.8.7";
                s.OpenAndStart();
                string[] texts = s.Helper.MenuTexts();
                Check.That(texts.Length == 13, "13 items, not " + texts.Length);
                Check.That(texts[12].Contains(" 9.8.7 "), "the last item names the version: " + texts[12]);
                foreach (string text in texts)
                {
                    bool hangul = false;
                    foreach (char c in text) if (c >= '\uac00' && c <= '\ud7a3') hangul = true;
                    Check.That(hangul == (language == "ko"), language + " text: " + text);
                }
            }
        }

        public static void Start_at_sign_in_is_switched_and_respects_other_shortcuts()
        {
            using (var s = new Scene())
            {
                s.Settings.LauncherVbs = Path.Combine(s.Folder, "close-to-tray-launch.vbs");
                File.WriteAllText(s.Settings.LauncherVbs, "' launcher of a test");
                string link = Path.Combine(s.Settings.StartupDir, "Close To Tray Helper.lnk");
                s.Start();
                Check.That(!s.Helper.Item("_miStartup", i => i.Checked), "off at first");
                s.Helper.Menu("_miStartup");
                Check.That(File.Exists(link) && s.Helper.Item("_miStartup", i => i.Checked), "on");
                s.Helper.Menu("_miStartup");
                Check.That(!File.Exists(link) && !s.Helper.Item("_miStartup", i => i.Checked), "off again");
                File.WriteAllText(link, "someone else's");
                s.Helper.Menu("_miStartup");
                Check.Until(() => World.Told("Another startup shortcut"), "the user is told");
                Check.Same("someone else's", File.ReadAllText(link), "the other shortcut");
                File.Delete(link);
                File.Delete(s.Settings.LauncherVbs);
                s.Helper.Menu("_miStartup");
                Check.Until(() => World.Told("sign-in could not be changed"), "the user is told that it did not work");
                Check.That(!File.Exists(link), "no shortcut to a file that is not there");
            }
        }
    }

    public static class Runner
    {
        private static string DesktopName()
        {
            var name = new StringBuilder(256);
            int needed;
            IntPtr desktop = Native.GetThreadDesktop(Native.GetCurrentThreadId());
            return Native.GetUserObjectInformationW(desktop, 2, name, 512, out needed) ? name.ToString() : "";
        }

        // Runs the named cases ("" = all) and writes one JSON line for each. Returns how many failed.
        public static int Run(string cases, string results, string work, string browserScript, bool stopAtFirstFailure)
        {
            string desktop = DesktopName();
            if (!desktop.StartsWith("ctth-test-", StringComparison.Ordinal))
                throw new InvalidOperationException("These tests run only on a desktop of their own (this one is \"" + desktop + "\"). Use tests/test_controller.py.");
            NativeMethods.TryEnablePerMonitorDpi();
            Scene.Work = work;
            Scene.BrowserScript = browserScript;
            var wanted = new List<string>(cases.Split(new[] { ',' }, StringSplitOptions.RemoveEmptyEntries));
            int failed = 0;
            foreach (var method in typeof(Cases).GetMethods(BindingFlags.Public | BindingFlags.Static | BindingFlags.DeclaredOnly))
            {
                if (wanted.Count > 0 && !wanted.Contains(method.Name)) continue;
                string error = null;
                var watch = Stopwatch.StartNew();
                var body = (Action)Delegate.CreateDelegate(typeof(Action), method);
                var thread = new Thread(() =>
                {
                    try { body(); }
                    catch (Failed ex) { error = ex.Message; }
                    catch (Exception ex) { error = ex.ToString(); }
                });
                thread.IsBackground = true;
                thread.Start();
                bool done = thread.Join(90000);
                if (!done) error = "did not finish within 90 s";
                File.AppendAllText(results, string.Format("{{\"case\":\"{0}\",\"ok\":{1},\"ms\":{2},\"error\":{3}}}\n",
                    method.Name, error == null ? "true" : "false", watch.ElapsedMilliseconds, AsideTrayContext.JsonText(error ?? "")));
                if (error != null) failed++;
                if (!done) Environment.Exit(failed);   // its windows and helper are still there and would disturb the rest
                if (error != null && stopAtFirstFailure) break;
            }
            return failed;
        }
    }
}
