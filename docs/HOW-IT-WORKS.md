# How it works

[README](../README.en.md) · [한국어 도감](VISUAL-GUIDE.md) · [Security](../SECURITY.md)

Everything here describes [`close-to-tray.ps1`](../close-to-tray.ps1) as it is in this version. The tests compare the numbers on this page with the code.

## The click on ×

Windows tells the helper about each left click before the browser gets it (a low-level mouse hook). For every click the helper decides, on that thread, whether the browser may have it.

```mermaid
flowchart TD
    A["Left click"] --> B{"On an Aside window,<br/>near its top right corner?"}
    B -->|"no"| Z["The browser gets the click"]
    B -->|"yes"| C{"Is it the only window<br/>at this moment?"}
    C -->|"no"| Z
    C -->|"yes"| D{"On the button that was<br/>read from this window?"}
    D -->|"yes"| H["Hide the window,<br/>keep the click"]
    D -->|"not sure"| E{"Ask the window:<br/>is this your close button?"}
    E -->|"yes"| H
    E -->|"no"| Z
    E -->|"no answer in 40 ms"| F{"Where an earlier window<br/>had its button?"}
    F -->|"yes"| H
    F -->|"no"| Z
    classDef tray fill:#d9ff6b,color:#181724,stroke:#496900
    class H tray
```

- **Near the corner** means at most 160 pixels from the right edge and 140 from the top at 100 % display scaling, and more in proportion on a screen with larger scaling. Clicks anywhere else are passed on after that one comparison.
- **The only window** is counted at the click, not from an older list. So × still hides the last window when another one closed a moment before.
- **The button is read ahead of time.** Whenever the browser has one open window, the helper asks UI Automation, on another thread, where the window's own close button is (the × of a tab lies further left and does not count). It remembers the place relative to the corner, so moving or resizing the window does not matter, and reads it again every 60 seconds.
- **Asking costs at most 40 ms.** A busy browser cannot hold the mouse longer than that.
- **The release of the button** that belongs to a hidden click is kept too, for up to 2 seconds, so the browser never gets half a click.

Closing the window in any other way (`Alt+F4`, × in the taskbar preview, a menu of the browser) does not pass through this hook and works as always.

### When Windows takes the hook away

Windows removes a mouse hook without telling its owner when the owner answers too slowly a few times, for example after the PC was under heavy load. The helper compares two things every 350 ms: did the mouse pointer move, and did the hook hear about it? After three moves that it did not hear about it sets the hook again. If Windows refuses, the menu, the tooltip and a message say so, and the helper tries again every 5 seconds.

## Hiding and showing

| | **Taskbar button only** (`DeleteTab`, default) | **Completely** (`HideWindow`) |
|---|---|---|
| What happens | The window is minimized and its taskbar button removed. | The window is hidden with `SW_HIDE`. |
| `Alt+Tab` | Still lists it. | Does not list it. |
| After Explorer restarts | The button is removed again at once. | Nothing to do. |
| After the helper was killed | The window stays minimized. `Alt+Tab` reaches it, or start the helper again and click its icon. | The window stays invisible. Start the helper again: it finds the window by a mark, and a click on the icon brings it back. |

The helper looks at the browser's windows every 350 ms. It only *posts* its requests to the browser. A browser that hangs therefore cannot block the tray menu, `-Stop` or your mouse; the window hides or returns when the browser is alive again. A second click on the tray icon within 400 ms is ignored, so that a double click does not undo itself, and a window that you brought back is left alone for the next 1.5 seconds.

On exit, on `-Stop` and when you sign out, the helper removes the hook and gives every hidden window back to the taskbar, minimized.

## Memory restart

Off by default. The tray menu has the switch, the settings have the numbers.

### Why it exists

Aside `1.0.1116.2` opened 128 KB pieces of shared memory in its main process, about 60 a minute, and never closed them ([report](https://github.com/at-inc/docs/issues/18)). Such memory counts toward the commit limit of Windows but toward no process's private memory, so Task Manager does not show who has it. When the limit is reached, *other* programs fail. Only the end of the browser frees it. We measured 0.09 GB with Aside `2.0.2651.161` after 106 hours on one PC, where the older version would have held about 47 GB.

### What it does

| Step | |
|---|---|
| Measure, every 60 seconds | Reads `SharedCommitUsage` of the browser's processes and takes the largest. It never reads the memory itself. 1 GB is 1024³ bytes. |
| Decide | All conditions in the [README](../README.en.md#memory-restart) must hold. Sound is asked for last, on another thread, and only a clear "no sound" counts. If the answer takes 5 seconds or the browser's processes changed meanwhile, the helper waits for the next check. |
| Close | Posts `WM_CLOSE` to the window and waits up to 60 seconds for the browser to end; 60 seconds more if the window is gone but the process is still busy. It never ends a process by force. |
| Open again | Starts the same program file with `--restore-last-session` and the options it was running with, such as another profile folder. It leaves out web addresses, one-time options, and everything after `--single-argument` or `--`: Windows puts the name of an opened file there, and a name must never become an option. It waits up to 90 seconds for a window that stays. |
| Back to the tray | Minimizes the new window and hides it, unless you clicked the icon meanwhile. A message tells you what happened. |

After a restart it pauses for 1 hour, after a failed one for 6 hours. These pauses are forgotten when the helper itself restarts. The helper cannot know which commands ran before it started, so the first automatic restart comes 15 minutes after its own start at the earliest.

### When a page asks "Leave site?"

The helper shows the window, tells you, and waits up to 30 minutes. If the browser ends in that time, it opens again. If you stay on the page, nothing is lost and the helper tries again after 6 hours at the earliest. During the 30 minutes, closing the browser opens it again.

### When it does not restart

The menu line **Automatic restart: …** always shows the present reason. **Restart browser (free memory)** and `-RestartBrowser` skip the waiting conditions, but not these:

| Reason | Why |
|---|---|
| Two or more windows | Chromium would bring back only the last one. |
| A browser window that is not visible | The same. Only ending the browser yourself frees the memory then. |
| The `aside` command line tool is running | Its work would break off. |
| The browser's program file cannot be found | It could not be opened again. Nothing is closed. |
| A start or restart is under way | |

If the browser goes on running without a window (a background setting, for example), the helper opens its window again, says so, and leaves that browser process alone from then on. If the memory reaches twice the limit (8 GB with the defaults) and no restart is about to start, a message suggests one, at most once an hour. This message also comes while automatic restart is off.

### Exit and sign-out in the middle of a restart

While the browser is closed and not open again, **Exit** is grey, and `-Stop` takes effect when the browser is back. That takes at most about three minutes; `install.cmd -Restart` and `uninstall.cmd` wait up to 190 seconds, then stop without changing a file and tell you to try again. If Windows signs out or shuts down in that moment, the browser is not opened again.

## Finding and starting the browser

A process is the browser if its file is `…\Application\Aside.exe` or carries the product name *Aside*, and the command line tool if the product name is *Aside CLI*. When an update renames the program file of a running browser, the helper still knows the process, and a memory restart starts the new file at the old place. A helper that is started after that does not know it: restart the browser once. A window belongs to the browser if it is a top-level window of the class `Chrome_WidgetWin_1` (or `WinUIDesktopWin32WindowClass`) with a minimize button and no owner.

The program file is looked for in this order: `-AsideExe`, the environment variable `ASIDE_EXE`, `asideExe` in the settings, then `Aside\Application\Aside.exe` in `%ProgramFiles%`, `%ProgramFiles(x86)%` and `%LOCALAPPDATA%`. The first two are taken as they are; if the file is not there, the search ends. If the search finds nothing, the helper takes the program file of a browser that it sees running and remembers it in `asideExe`.

After a start the helper waits 30 seconds for a window, or 90 while the process of the browser is running. Until then another click starts no second browser; it only means that the window should open on screen. If no window comes, a message says so.

If a script named `aside-up.ps1` lies next to the helper, or you name one with `-AsideUpScript`, the helper runs it whenever it has to start the browser: from the menu, for a click on the tray icon, for `-Show`, `-Toggle` and `-StartAside`, and for *Start the browser with the helper*. A memory restart never uses it.

## What it costs

Measured on Windows 11 with about 400 windows and 400 processes, helper idle for 25 seconds:

| | Processor time | Share of one core |
|---|---|---|
| v0.4.1 | 1.20 s | 4.8 % |
| v0.5.0 | 0.09 s | 0.4 % |

That is one PC and one run each; yours will differ. The helper looks at a new process once, remembers what it is, and looks again after 60 seconds.

It uses about 45 MB of memory (private working set, the *Memory* column of Task Manager). An idle Windows PowerShell without the helper uses 34 MB of that.

## What was tested

| What | Where | How |
|---|---|---|
| The controller: ×, icon, menu, hiding, restart, refusals, messages, settings | Your PC or GitHub | [`tests/controller`](../tests/controller/Cases.cs) runs the real controller with real windows on a separate, invisible desktop. For the restart, the test sets what the helper would measure: idle time, sound, full screen. Reading these from Windows has tests of its own. |
| Real mouse, taskbar, tray icon, Explorer restart, full-screen programs, a clock that is set back, automatic restart, upgrade and removal | GitHub's Windows machines: Server 2022, Server 2025, Windows 11 on ARM64 | [`tests/desktop`](../tests/desktop/) drives a real desktop. The browser is a stand-in with the same kind of window. |
| Whether these tests notice mistakes | Your PC or GitHub; some only on GitHub's desktop | [`tests/broken_copies.py`](../tests/broken_copies.py) breaks one thing at a time. A copy that no test notices fails the check. |
| Installer, uninstaller, skill runner, release ZIP | Your PC or GitHub | [`tests/`](../tests/), with temporary folders. |

**With the real Aside browser** this version was only checked by reading: on Windows 11 it found the close button of an open Aside `2.0.2651.161` window in 8 of 8 tries, and Windows confirmed the spot. Nothing was clicked. The memory restart was tried by hand with v0.3.0 and Aside `1.0.1116.2` on Windows 11: a new browser started about a second after the request, the same 7 tabs came back, and shared memory went from 0.48 GB to 0.12 GB.

**Only on a PC with a sound device:** whether real sound is noticed. That worked on one Windows 11 PC. GitHub's machines have no such device, so there this test ends early.

**Not tested:** a real Windows 10 PC, Aside's behaviour with every page prompt, more than one monitor with different scaling, remote desktop sessions, and a tap on × with a finger or a pen.
