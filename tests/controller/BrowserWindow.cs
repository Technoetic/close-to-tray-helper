// A window that looks like the browser's main window to the helper: class Chrome_WidgetWin_1 with an ordinary frame, so
// its X is a real caption button. Every window has its own thread. The tests talk to it only with window messages, so a
// window of this process and one of another process are used in the same way.
using System;
using System.Collections.Generic;
using System.IO.MemoryMappedFiles;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;

namespace CloseToTrayHelper.Tests
{
    public static class BrowserWindow
    {
        public const int BLOCK = 0x8001;           // wParam: ms during which the window's thread does nothing
        public const int DESTROY = 0x8002;
        public const int ASK_BEFORE_CLOSE = 0x8003;   // wParam 1: stay open on WM_CLOSE, like a page that asks "Leave site?"
        public const int CLOSE_COUNT = 0x8004;     // answers how often WM_CLOSE came, plus one (0 = no answer)
        public const int DELAY_HIT_TESTS = 0x8005;   // wParam: ms before every answer to WM_NCHITTEST
        public const int WHERE_THE_X_IS = 0x8006;   // wParam 1: say "Close button" about every point of the window, 2: about none

        private delegate IntPtr WndProc(IntPtr hwnd, uint msg, IntPtr wParam, IntPtr lParam);

        [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
        private struct WNDCLASS
        {
            public uint style;
            public WndProc proc;
            public int classExtra;
            public int windowExtra;
            public IntPtr instance;
            public IntPtr icon;
            public IntPtr cursor;
            public IntPtr background;
            public string menuName;
            public string className;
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
        private static extern ushort RegisterClassW(ref WNDCLASS wc);
        [DllImport("user32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        private static extern IntPtr CreateWindowExW(int exStyle, string className, string title, int style, int x, int y,
            int width, int height, IntPtr parent, IntPtr menu, IntPtr instance, IntPtr param);
        [DllImport("user32.dll", CharSet = CharSet.Unicode)]
        private static extern IntPtr DefWindowProcW(IntPtr hwnd, uint msg, IntPtr wParam, IntPtr lParam);
        [DllImport("user32.dll", CharSet = CharSet.Unicode)]
        private static extern int GetMessageW(out MSG msg, IntPtr hwnd, uint min, uint max);
        [DllImport("user32.dll")]
        private static extern bool TranslateMessage(ref MSG msg);
        [DllImport("user32.dll", CharSet = CharSet.Unicode)]
        private static extern IntPtr DispatchMessageW(ref MSG msg);
        [DllImport("user32.dll")]
        private static extern bool DestroyWindow(IntPtr hwnd);
        [DllImport("user32.dll")]
        private static extern void PostQuitMessage(int code);
        [DllImport("user32.dll")]
        private static extern bool ShowWindow(IntPtr hwnd, int cmd);
        [DllImport("kernel32.dll", CharSet = CharSet.Unicode)]
        private static extern IntPtr GetModuleHandleW(string name);

        private sealed class State
        {
            public int Closes;
            public int HitDelay;
            public bool Asks;
            public int WhereX;
        }

        [StructLayout(LayoutKind.Sequential)]
        private struct COPYDATASTRUCT
        {
            public IntPtr kind;
            public int size;
            public IntPtr data;
        }

        private const string CLASS_NAME = "Chrome_WidgetWin_1";
        private static readonly WndProc s_proc = Proc;
        private static readonly object s_gate = new object();
        private static readonly Dictionary<IntPtr, State> s_states = new Dictionary<IntPtr, State>();
        private static readonly HashSet<string> s_registered = new HashSet<string>();
        private static readonly List<string> s_taskbar = new List<string>();

        // What a window of the class Shell_TrayWnd was told about tray icons: "add", "change" or "remove" and the texts.
        public static bool TaskbarWasTold(string what, string text)
        {
            lock (s_gate) return s_taskbar.Exists(told => told.StartsWith(what + ":", StringComparison.Ordinal) && told.Contains(text));
        }

        public static void ForgetTaskbar() { lock (s_gate) s_taskbar.Clear(); }

        // Shell_NotifyIcon sends the taskbar a number (what to do) and the fixed-size texts of the icon.
        private static void NoteTaskbar(IntPtr lParam)
        {
            var copy = (COPYDATASTRUCT)Marshal.PtrToStructure(lParam, typeof(COPYDATASTRUCT));
            if (copy.kind.ToInt64() != 1 || copy.size < 40) return;
            int what = Marshal.ReadInt32(copy.data, 4);
            var told = new StringBuilder(what == 0 ? "add:" : what == 1 ? "change:" : what == 2 ? "remove:" : "other:");
            for (int at = 32; at + 1 < copy.size; at += 2)
            {
                char c = (char)Marshal.ReadInt16(copy.data, at);
                told.Append(c < ' ' ? ' ' : c);
            }
            lock (s_gate) s_taskbar.Add(told.ToString());
        }

        // Opens a window on a new thread and returns its handle. The thread ends when the window is destroyed.
        public static IntPtr Open(string title, int x, int y, int width, int height, bool asks, bool minimized, out Thread thread,
            string className = CLASS_NAME)
        {
            IntPtr handle = IntPtr.Zero;
            int error = 0;
            var ready = new ManualResetEvent(false);
            thread = new Thread(() =>
            {
                lock (s_gate)
                {
                    if (!s_registered.Contains(className))
                    {
                        var wc = new WNDCLASS();
                        wc.proc = s_proc;
                        wc.instance = GetModuleHandleW(null);
                        wc.background = new IntPtr(6);
                        wc.className = className;
                        if (RegisterClassW(ref wc) != 0) s_registered.Add(className);
                        error = Marshal.GetLastWin32Error();
                    }
                }
                const int WS_OVERLAPPEDWINDOW = 0x00CF0000;
                handle = CreateWindowExW(0, className, title, WS_OVERLAPPEDWINDOW, x, y, width, height,
                    IntPtr.Zero, IntPtr.Zero, GetModuleHandleW(null), IntPtr.Zero);
                if (handle == IntPtr.Zero)
                {
                    error = Marshal.GetLastWin32Error();
                    ready.Set();
                    return;
                }
                lock (s_gate) s_states[handle].Asks = asks;
                ShowWindow(handle, minimized ? 7 : 5);
                ready.Set();
                MSG msg;
                while (GetMessageW(out msg, IntPtr.Zero, 0, 0) > 0)
                {
                    TranslateMessage(ref msg);
                    DispatchMessageW(ref msg);
                }
            });
            thread.IsBackground = true;
            thread.SetApartmentState(ApartmentState.STA);
            thread.Start();
            ready.WaitOne(15000);
            if (handle == IntPtr.Zero) throw new InvalidOperationException("The test window could not be opened, error " + error);
            return handle;
        }

        private static State StateOf(IntPtr hwnd)
        {
            lock (s_gate)
            {
                State state;
                if (!s_states.TryGetValue(hwnd, out state)) s_states[hwnd] = state = new State();
                return state;
            }
        }

        private static IntPtr Proc(IntPtr hwnd, uint msg, IntPtr wParam, IntPtr lParam)
        {
            var state = StateOf(hwnd);
            switch (msg)
            {
                case 0x0010:   // WM_CLOSE
                    state.Closes++;
                    if (!state.Asks) DestroyWindow(hwnd);
                    return IntPtr.Zero;
                case 0x0002:   // WM_DESTROY
                    lock (s_gate) s_states.Remove(hwnd);
                    PostQuitMessage(0);
                    return IntPtr.Zero;
                case 0x0084:   // WM_NCHITTEST
                    if (state.HitDelay > 0) Thread.Sleep(state.HitDelay);
                    if (state.WhereX != 0) return new IntPtr(state.WhereX == 1 ? 20 : 1);   // HTCLOSE, HTCLIENT
                    break;
                case 0x004A:   // WM_COPYDATA
                    NoteTaskbar(lParam);
                    return new IntPtr(1);
                case BLOCK:
                    Thread.Sleep(wParam.ToInt32());
                    return IntPtr.Zero;
                case DESTROY:
                    DestroyWindow(hwnd);
                    return IntPtr.Zero;
                case ASK_BEFORE_CLOSE:
                    state.Asks = wParam != IntPtr.Zero;
                    return new IntPtr(1);
                case CLOSE_COUNT:
                    return new IntPtr(state.Closes + 1);
                case DELAY_HIT_TESTS:
                    state.HitDelay = wParam.ToInt32();
                    return new IntPtr(1);
                case WHERE_THE_X_IS:
                    state.WhereX = wParam.ToInt32();
                    return new IntPtr(1);
            }
            return DefWindowProcW(hwnd, msg, wParam, lParam);
        }

        // The whole life of a separate browser process: hold memory the way the browser does, open one window after a
        // delay, end when it is gone (or stay without a window, like a browser that keeps running in the background).
        public static void RunProcess(int sharedMB, int delayMs, bool asks, bool staysWithoutWindow, bool minimized)
        {
            MemoryMappedFile held = null;
            MemoryMappedViewAccessor view = null;
            if (sharedMB > 0)
            {
                long bytes = (long)sharedMB << 20;
                held = MemoryMappedFile.CreateNew(null, bytes);
                view = held.CreateViewAccessor();
                for (long at = 0; at < bytes; at += 4096) view.Write(at, (byte)1);
            }
            if (delayMs > 0) Thread.Sleep(delayMs);
            Thread window;
            Open("Page - Test browser", 90, 70, 620, 420, asks, minimized, out window);
            window.Join();
            if (staysWithoutWindow) Thread.Sleep(120000);
            GC.KeepAlive(view);
            GC.KeepAlive(held);
        }
    }
}
