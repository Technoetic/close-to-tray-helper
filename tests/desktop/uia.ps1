# Reads the taskbar and menus and takes screenshots for the desktop tests. desktop.py keeps one process of this script
# and talks to it over standard input and output, one line each way:
#   buttons              names of the buttons in the taskbar
#   menu <window>        items of a popup menu: name, enabled, checked, center
#   shot <path>          saves a PNG of the screen
# The taskbar of Windows 11 and Server 2025 is read with UI Automation. The older taskbar of Server 2022 and the menus
# of Windows Forms are read with Active Accessibility (MSAA): UI Automation shows them here only as empty panes.
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = New-Object Text.UTF8Encoding($false)
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes, System.Windows.Forms, System.Drawing
Add-Type -ReferencedAssemblies Accessibility -TypeDefinition @'
using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using System.Text;
using Accessibility;

public sealed class DesktopTestItem
{
    public string name;
    public bool enabled, isChecked;
    public int x, y;
}

public static class DesktopTestNative
{
    private delegate bool EnumProc(IntPtr hwnd, IntPtr lParam);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern IntPtr FindWindow(string cls, string title);
    [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
    [DllImport("user32.dll")] private static extern bool EnumChildWindows(IntPtr parent, EnumProc proc, IntPtr lParam);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] private static extern int GetClassName(IntPtr hwnd, StringBuilder text, int size);
    [DllImport("oleacc.dll")] private static extern int AccessibleObjectFromWindow(IntPtr hwnd, uint id, ref Guid iid,
        [MarshalAs(UnmanagedType.Interface)] out IAccessible found);
    [DllImport("oleacc.dll")] private static extern int AccessibleChildren(IAccessible parent, int start, int count,
        [Out, MarshalAs(UnmanagedType.LPArray, SizeParamIndex = 2)] object[] children, out int obtained);

    public static IntPtr FindChild(IntPtr parent, string cls)
    {
        IntPtr found = IntPtr.Zero;
        EnumChildWindows(parent, (h, l) =>
        {
            var text = new StringBuilder(256);
            GetClassName(h, text, 256);
            if (text.ToString() == cls) found = h;
            return found == IntPtr.Zero;
        }, IntPtr.Zero);
        return found;
    }

    // The visible children of the client area of a window.
    public static List<DesktopTestItem> Items(IntPtr hwnd)
    {
        var items = new List<DesktopTestItem>();
        Guid iid = typeof(IAccessible).GUID;
        IAccessible root;
        Marshal.ThrowExceptionForHR(AccessibleObjectFromWindow(hwnd, 0xFFFFFFFC, ref iid, out root));
        var children = new object[root.accChildCount];
        int count = 0;
        if (children.Length > 0) AccessibleChildren(root, 0, children.Length, children, out count);
        for (int i = 0; i < count; i++)
        {
            var own = children[i] as IAccessible;
            IAccessible target = own ?? root;
            object id = own == null ? children[i] : 0;
            try
            {
                int state = Convert.ToInt32(target.get_accState(id));
                if ((state & 0x8000) != 0) continue;   // STATE_SYSTEM_INVISIBLE
                int left, top, width, height;
                target.accLocation(out left, out top, out width, out height, id);
                items.Add(new DesktopTestItem {
                    name = target.get_accName(id) ?? "", enabled = (state & 1) == 0, isChecked = (state & 0x10) != 0,
                    x = left + width / 2, y = top + height / 2 });
            }
            catch (COMException) { }   // the item went away
        }
        return items;
    }
}
'@
[void][DesktopTestNative]::SetProcessDPIAware()
$buttons = New-Object System.Windows.Automation.PropertyCondition(
    [System.Windows.Automation.AutomationElement]::ControlTypeProperty, [System.Windows.Automation.ControlType]::Button)

[Console]::Out.WriteLine('{"ready":true}')
while ($null -ne ($line = [Console]::In.ReadLine())) {
    $command, $rest = $line -split ' ', 2
    try {
        $result = @{}
        if ($command -eq 'buttons') {
            $tray = [DesktopTestNative]::FindWindow('Shell_TrayWnd', [NullString]::Value)
            if ($tray -eq [IntPtr]::Zero) { throw 'there is no taskbar' }
            $names = @(foreach ($element in [System.Windows.Automation.AutomationElement]::FromHandle($tray).FindAll('Descendants', $buttons)) {
                try { [string]$element.Current.Name } catch { }
            })
            if (!$names) {
                $list = [DesktopTestNative]::FindChild($tray, 'MSTaskListWClass')
                if ($list -ne [IntPtr]::Zero) { $names = @([DesktopTestNative]::Items($list) | ForEach-Object { $_.name }) }
            }
            $result.names = $names
        } elseif ($command -eq 'menu') {
            $result.items = @([DesktopTestNative]::Items([IntPtr][long]$rest))
        } elseif ($command -eq 'shot') {
            $b = [System.Windows.Forms.SystemInformation]::VirtualScreen
            $bitmap = New-Object System.Drawing.Bitmap($b.Width, $b.Height)
            $graphics = [System.Drawing.Graphics]::FromImage($bitmap)
            $graphics.CopyFromScreen($b.X, $b.Y, 0, 0, $bitmap.Size)
            $bitmap.Save($rest, [System.Drawing.Imaging.ImageFormat]::Png)
            $graphics.Dispose()
            $bitmap.Dispose()
        } else {
            throw "unknown command $command"
        }
    } catch {
        $result = @{ error = [string]$_ }
    }
    [Console]::Out.WriteLine(($result | ConvertTo-Json -Depth 4 -Compress))
}
