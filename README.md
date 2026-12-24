# Close to Tray Helper

> **[한국어](README.ko.md)** · **[How it works](docs/HOW-IT-WORKS.md)** · **[Security](SECURITY.md)** · **[Latest release](https://github.com/Technoetic/close-to-tray-helper/releases/latest)**

<picture>
  <source media="(prefers-reduced-motion: reduce)" srcset="docs/visuals/hero-en.png">
  <img src="docs/visuals/hero-en.gif" alt="A click on the close button of the last Aside window hides it in the Windows system tray; a click on the tray icon brings it back.">
</picture>

**Keeps the Aside browser running in the Windows system tray, so `aside` automation goes on after you close the window.** The × of the last browser window hides it. A click on the tray icon brings the same window back. For Windows 10 and 11.

- **You decide when the browser ends.** `Alt+F4` closes it as always. With two or more windows, × closes only the one you clicked. When the helper exits, every hidden window is back on the taskbar.
- **It does not restart your browser** unless you switch that on. (Until v0.4.1 this was on by default; see [Memory restart](#memory-restart).)
- **Nothing leaves your PC.** No network access, no keyboard hook, no record of clicks, nothing added to the browser. The helper is one PowerShell script that you can read.
- **Menu and messages in English and Korean**, following the language of Windows. The installer speaks English.

**Do you need it?** Yes, if you use the `aside` command line tool, or let an AI agent use it, and tend to close the browser window: in our tests with Aside 1.0 the browser ended with its last window, and with it everything `aside` was doing. We have not tried that with Aside 2.0. No, if you only minimize the window, or if `aside` still answers after you have closed the last one.

This is an unofficial project. It is not made, supported or endorsed by the makers of Aside.

## Install

You need Windows 10 or 11 (64-bit) and the Aside browser. The parts it uses belong to Windows: 64-bit Windows PowerShell 5.1, .NET Framework 4 and Windows Script Host.

1. Download **`close-to-tray-helper-0.5.0-windows.zip`** from the [latest release](https://github.com/Technoetic/close-to-tray-helper/releases/latest).
2. Right-click the ZIP and choose **Extract All**. `install.cmd` does not work inside the ZIP preview.
3. Double-click **`install.cmd`**. Windows may warn about a file from the Internet: choose **Run**, or **More info** and **Run anyway**. ([Check the download](#check-the-download) first if you like.)
4. Start the helper: press `Win+R`, paste this line and press Enter.

```text
%LOCALAPPDATA%\CloseToTrayHelper\app\close-to-tray-launch.vbs
```

5. A message tells you where the icon is. Windows 11 puts new icons behind the **^** next to the clock; drag the icon out to keep it in view.

The helper does not start by itself the next day. If you want that, right-click the icon and tick **Start at Windows sign-in**.

> **Try it:** open one Aside window, click its ×, then click the tray icon. The same window returns.

The installer also gives an [`aside-repl` skill](#skill-for-ai-coding-agents) to the AI coding agents it finds on your PC (Antigravity, Claude Code, Codex). `install.cmd -AppOnly` leaves that out.

### Update

Install the new release in the same way. Your settings stay. If the helper is running, use **`install.cmd -Restart`**: it ends the old helper, installs, and starts the new one. To type a command with an option, open the extracted folder in File Explorer, click into the address bar, type `cmd` and press Enter.

From v0.3.0 to v0.4.1 automatic restart was on by default. If you update from one of these, the installer keeps it on for you; if you had switched it off, it stays off.

### Uninstall

Press `Win+R`, paste **`%LOCALAPPDATA%\CloseToTrayHelper\app\uninstall.cmd`** and press Enter. It ends the helper, gives hidden windows back, and removes the program, its sign-in shortcut, its settings and the skills it installed. If you edited one of these files, it names the file and stops before it removes anything; `-Force` removes it too. The browser is not touched.

With an option, use this line instead, with all its quotation marks. It leaves the window open, so that you can read the answer:

```text
cmd /k ""%LOCALAPPDATA%\CloseToTrayHelper\app\uninstall.cmd" -KeepPrefs"
```

<details>
<summary><strong>Options of install.cmd and uninstall.cmd</strong></summary>

| `install.cmd` | |
|---|---|
| `-AppOnly` or `-SkipSkills` | Install only the tray helper. Skills that are already there stay as they are. |
| `-AllHosts` | Install the skill for all three agents, even if their folders do not exist yet. |
| `-SkillsDir <folder>` | Install the skill into this folder instead. Several folders go into one pair of quotation marks: `-SkillsDir "C:\a,C:\b"`. |
| `-AppDir <folder>` | Install the helper somewhere else than `%LOCALAPPDATA%\CloseToTrayHelper\app`. The settings are still in `%LOCALAPPDATA%\CloseToTrayHelper\prefs.json`, and the uninstaller of such a copy leaves that file. |
| `-Restart` | End the running helper and start the new one. If none is running, start it. |
| `-Repair` | For an installation whose list of files is missing or damaged. The old files move to a backup folder next to it, then everything is installed again. The uninstaller leaves that folder and tells you where it is. |

| `uninstall.cmd` | |
|---|---|
| `-KeepPrefs` | Keep `prefs.json`. |
| `-AppOnly` or `-SkipSkills` | Leave the skills. |
| `-Force` | Also remove files that you changed. |
| `-AppDir <folder>` | Needed only when you run it from a release folder and the helper was installed somewhere else than usual. |
| `-SkillsDir <folder>`, `-StartupDir <folder>` | For skills of installations made before v0.4.0, and for a shortcut in another folder. |

Installed files are recorded with their SHA-256. The installer never overwrites a file that is not its own or that you edited: it leaves that skill out and says so, or it stops before it changes anything. If the helper runs from another folder, both leave it alone and say so.

</details>

### Check the download

Releases cannot be changed after they are published. With the [GitHub CLI](https://cli.github.com/):

```powershell
gh release verify v0.5.0 --repo Technoetic/close-to-tray-helper
gh release verify-asset v0.5.0 .\close-to-tray-helper-0.5.0-windows.zip --repo Technoetic/close-to-tray-helper
```

Without it, compare `Get-FileHash .\close-to-tray-helper-0.5.0-windows.zip` with `SHA256SUMS.txt` of the release.

## Everyday use

| You do this | This happens |
|---|---|
| Click × on the only window | It goes to the tray. The browser and its command line tool keep working. |
| Click × on one of several windows | That window closes, as always. |
| Minimize a window | It goes to the tray too. |
| Click the tray icon | The window comes back. Another click hides it again. |
| `Alt+F4`, or × in the taskbar preview | The browser closes, as always. |
| Exit the helper from its menu | Hidden windows are back on the taskbar, minimized. The browser stays open. |

A hidden browser draws less often. Open the window when you want to watch an animation.

### The tray menu

Right-click the icon.

<img src="docs/visuals/menu-en.png" width="365" alt="The tray menu in English, on Windows 11">

| Item | |
|---|---|
| **Open browser window** | Bring the window back. |
| **Hide to tray now** | Hide an open window. |
| **Start browser (to tray)** | Start Aside without its window in the way. |
| **Memory held by the browser: …** | Memory that only a restart frees (see below). |
| **Automatic restart: …** | Whether it is on, and what it waits for. After a restart, a second line says how it went. |
| **Restart browser (free memory)** | Restart now and open the same tabs. |
| **Restart automatically while away when memory is high** | Off until you tick it. |
| **Hiding: taskbar button only (recommended)** | Windows still lists the browser under `Alt+Tab`. |
| **Hiding: completely (also from Alt+Tab)** | The window is nowhere but in the tray. |
| **Close button (×) hides to tray** | Untick it to give × back its usual meaning. This also removes the mouse hook. |
| **Start at Windows sign-in** | Adds or removes a shortcut in your Startup folder. |
| **Start the browser with the helper** | Both start together. |
| **Exit tray helper 0.5.0 (restore windows)** | Ends the helper and shows its version. |

Both ways of hiding give every window back to the taskbar when the helper exits and when you sign out. If the helper was killed, start it again and click its icon: the window comes back.

## Memory restart

Some versions of Aside (seen on `1.0.1116.2`) keep [shared memory that is freed only when the browser ends](https://github.com/at-inc/docs/issues/18), about 10 GB a day. Task Manager does not show it, yet it counts toward the memory limit of the whole PC, and a helper that keeps the browser open for days makes it worse. In our own measurement Aside 2.0 no longer did this (0.09 GB after 106 hours), so look at the memory line in the menu before you switch anything on. A message also tells you when the browser holds 8 GB or more.

**Restart browser (free memory)** in the menu restarts at once. **Restart automatically while away when memory is high** does it for you, and only when all of this is true:

- the browser holds 4 GB or more of that memory;
- it has exactly one window, and that window is in the tray;
- nobody has used the keyboard or mouse for 10 minutes;
- the `aside` command line tool has not run for 15 minutes;
- nothing is full-screen, and the browser plays and records no sound.

The helper asks the window to close, as if you had closed it. It never kills a process. Then it starts the same browser again with its last session, and the window goes back to the tray.

> [!WARNING]
> A restart loses what closing the browser loses: text you typed but did not save, incognito windows, and AI tasks that run inside the browser. The helper can see the `aside` command line tool at work, but not a task you started in the browser window.

If a page asks whether you really want to leave, the helper shows the window and waits for your answer. The details, all time limits and the reasons for not restarting are in [How it works](docs/HOW-IT-WORKS.md#memory-restart).

## If something is not right

| What you see | What to do |
|---|---|
| No icon next to the clock | Look behind **^**. Or start the helper again: if it is running, it says so. |
| × closes the browser | It hides only the last window, and only × in the window itself, not in the taskbar preview. Check that **Close button (×) hides to tray** is ticked. If a browser update moved the button, please open an issue; minimizing always works. |
| The menu says "not working" next to the × item | Windows refused the mouse hook, or security software did. The helper tries again every 5 seconds. Minimize the window meanwhile. |
| The browser restarted while you were away | Automatic restart is on. Untick it in the menu. |
| "Memory held by the browser: cannot be measured" | Windows gives this number since Windows 10 22H2 and Windows 11 22H2 with the September 2023 update. On older versions, restart by hours instead: set `restartAfterHours`, and tick automatic restart in the menu. |
| The mouse hesitates when you click | Untick **Close button (×) hides to tray**. If that helps, please open an issue. |
| Antivirus software or your company's security tool warns | A hidden PowerShell window, a mouse hook and a Startup shortcut look suspicious to such tools, and the script is not signed. Read [SECURITY.md](SECURITY.md) and ask your administrator before you allow it. |
| A second start with options changes nothing | One helper runs at a time. A message says that the options were not used; on a command line you also see which ones, and exit code 3. Use the menu, or `-Stop` first. |
| `install.cmd` reports a missing or damaged list of files | Run `install.cmd -Repair`. If the message names a skill folder, `install.cmd -AppOnly` updates the helper without it. |

## Settings and commands

Settings are in `%LOCALAPPDATA%\CloseToTrayHelper\prefs.json`, which the helper writes on its first start. The menu changes most of them. Exit the helper before you edit the file, because it writes the file again when you use the menu. A value it cannot use falls back to the default; the others stay in force. If the file as a whole cannot be read, a message says so, the defaults apply, and the file stays as it is. Only when you choose something in the menu does the helper write a new one; it keeps the old one as `prefs.json.bad`.

| Key | Default | Meaning |
|---|---|---|
| `mode` | `"DeleteTab"` | `"DeleteTab"` removes the taskbar button, `"HideWindow"` hides the window completely. |
| `closeToTray` | `true` | × of the last window hides it. |
| `autoStartAside` | `false` | Start the browser with the helper. |
| `autoRestart` | `false` | Restart automatically while you are away. |
| `restartAtGB` | `4` | Memory that triggers it: 0.5 to 1024, or `0` to ignore memory. |
| `restartAfterHours` | `0` | Also restart when the browser has run this long: 1 to 720 hours, `0` = off. |
| `restartIdleMinutes` | `10` | Minutes without keyboard and mouse: 1 to 1440. |
| `restartCliQuietMinutes` | `15` | Minutes without the `aside` command line tool: 1 to 1440. |
| `language` | `"auto"` | `"en"`, `"ko"`, or `"auto"` for the language of Windows. |
| `asideExe` | `""` | Where Aside is, if it is not in its usual folder. The helper fills this in when it sees the browser running. |
| `welcomeShown` | `false` | The first message has been shown. |

```powershell
$helper = "$env:LOCALAPPDATA\CloseToTrayHelper\app\close-to-tray.ps1"
powershell -NoProfile -ExecutionPolicy Bypass -STA -File $helper -Stop
```

This is how you send a command such as `-Stop` or `-Show` to the running helper. An option that changes a setting starts a helper instead. Start that one in the background, after the old one has ended:

```powershell
wscript.exe "$env:LOCALAPPDATA\CloseToTrayHelper\app\close-to-tray-launch.vbs" -Language en
```

<details>
<summary><strong>All options of close-to-tray.ps1</strong></summary>

| Option | |
|---|---|
| `-Show`, `-Hide`, `-Toggle` | Tell the running helper what to do. The answer says whether a helper was `running` and whether the message was `sent`. |
| `-Stop` | Give the windows back and end the helper. The command returns at once; during a browser restart the helper ends when the browser is open again. |
| `-RestartBrowser` | Restart the browser now, like the menu item. |
| `-StartAside` | Start the browser too. |
| `-InstallStartup`, `-UninstallStartup` | Add or remove the shortcut in your Startup folder. |
| `-Mode DeleteTab`, `-Mode HideWindow` | Choose how to hide, and keep that. |
| `-CloseToTray`, `-NoCloseToTray` | Switch the × function on or off, and keep that. |
| `-Language en`, `ko` or `auto` | Choose the language, and keep that. |
| `-AsideExe <file>` | Where Aside is; the helper remembers it. The order is: this option, the environment variable `ASIDE_EXE`, `asideExe` in the settings, then `Aside\Application\Aside.exe` in `%ProgramFiles%`, `%ProgramFiles(x86)%` and `%LOCALAPPDATA%`. |
| `-AsideUpScript <file>` | A script of your own that starts the browser. Without this option the helper uses `aside-up.ps1` next to itself, if there is one. |
| `-PrefsPath <file>`, `-StartupDir <folder>` | Use another settings file or Startup folder. |
| `-PolicyTest`, `-SelfTest` | Check the decisions, or the mouse hook with three small test windows. |
| `-Json` | Print the result as JSON. |
| `-Restart` | Not an option here (it belongs to `install.cmd`). It prints a hint and ends with exit code 2, so that it is never taken for `-RestartBrowser`. |

Exit codes: 0 done, 1 a self-test failed or an option does not exist, 2 the option `-Restart`, 3 a second start could not apply its options.

</details>

## Skill for AI coding agents

The [`aside-repl` skill](.agents/skills/aside-repl/SKILL.md) lets an agent read or operate a page in your running Aside browser. It works with and without the tray helper. Open a new conversation and try: *"Read the first heading of the README at https://github.com/Technoetic/close-to-tray-helper."*

| Agent | Call it with | Folder |
|---|---|---|
| Antigravity (`agy`) | `/aside-repl` | `%USERPROFILE%\.gemini\config\skills\aside-repl` |
| Claude Code | `/aside-repl` | `%USERPROFILE%\.claude\skills\aside-repl`, or below `CLAUDE_CONFIG_DIR` |
| Codex | `$aside-repl` | `%USERPROFILE%\.agents\skills\aside-repl`, or below `CODEX_HOME` |

It needs the `aside` command line tool on `PATH` and Python 3.9 or newer. You can also call its runner yourself:

```powershell
$skill = "$env:USERPROFILE\.claude\skills\aside-repl"
python "$skill\scripts\run_repl.py" "$skill\examples\readme-title.js"
```

The runner writes the output to two files and prints where they are, with their SHA-256. A call ends after 120 seconds (`--timeout`) together with everything it started. If `aside` is a `.cmd` file on your PC, scripts with line breaks or characters such as `&` are refused, because Windows would cut or run them; the native `aside.exe` takes them all, up to about 30,000 characters.

> [!IMPORTANT]
> The skill works inside your own signed-in browser. Read a script before you let an agent run it on a page where you are signed in.

## Safety

The helper watches the left mouse button to recognise a click on the × of the last Aside window; it stores no clicks and no keys. To find the browser it reads the file path of each running program. From the browser it also reads memory counters, start time and command line. It cannot read or change what is in their memory. The [security policy](SECURITY.md) lists every access, what an attacker with your account could do with it, and how to report a problem privately.

## Tests

```powershell
python -m unittest discover -s tests -v
python tests/broken_copies.py
```

The first line runs the real controller against real windows on a separate, invisible desktop, so it does not disturb a helper or browser you are using. The second breaks a copy of the helper, its installer and the skill's runner in more than 140 ways and checks that the tests notice each one. GitHub Actions runs the first on Windows Server 2022, Windows Server 2025 and Windows 11 (ARM64), and the second on Windows Server 2025. It also drives the helper with real mouse clicks on a real desktop, with a stand-in for the browser.

With the real Aside 2.0 this version was only checked by reading: on one Windows 11 PC it found the close button in 8 of 8 tries, and nothing was clicked. Nobody has reported a test on a Windows 10 PC yet; Windows Server 2022, which has the same taskbar, passes. [What was tested and how](docs/HOW-IT-WORKS.md#what-was-tested)

Would you like to change something? [CONTRIBUTING.md](CONTRIBUTING.md) says how, and how a release is made.

## Changes

- **[v0.5.0](https://github.com/Technoetic/close-to-tray-helper/releases/tag/v0.5.0)** · 2026-12-24
  - **Automatic restart is off for new installations.** Existing ones keep their setting. The menu now shows what a restart waits for and how the last one went.
  - English menu and messages next to Korean. A first message says where the icon is.
  - × hides the window even when the browser is busy, right after it was moved or restored, and right after another window closed. Windows can drop the mouse hook without notice; the helper now sees that and sets it again.
  - If the helper was killed, a new one finds the windows hidden with **Hiding: completely** again, and a maximized window comes back maximized. A browser that hangs no longer blocks the menu.
  - A restarted browser keeps its profile and other switches. Failures are reported instead of ignored, and common errors of the installer say what to do.
  - An idle helper uses about a thirteenth of the processor time it used before.
  - Options that do not exist are refused. `install.cmd -Restart` and `uninstall.cmd` find the running helper. (**In v0.4.1 they do not:** exit the helper from its menu before you run the old uninstaller.) New: `-Repair`.
  - The skill's runner never starts an `aside` from the current folder, refuses scripts that a `.cmd` file would change, and ends its child processes when it is killed.
- **[v0.4.1](https://github.com/Technoetic/close-to-tray-helper/releases/tag/v0.4.1)** · 2026-12-13: The tray icon and the Startup shortcut use the icon of the installed `Aside.exe`.
- **[v0.4.0](https://github.com/Technoetic/close-to-tray-helper/releases/tag/v0.4.0)** · 2026-12-12: A restart needs confirmed silence and a window that stays. A refused mouse hook is shown and tried again. The uninstaller removes only what belongs to its own installation.
- **[v0.3.0](https://github.com/Technoetic/close-to-tray-helper/releases/tag/v0.3.0)** · 2026-11-25: Memory restart. Older versions: [all releases](https://github.com/Technoetic/close-to-tray-helper/releases).

[MIT License](LICENSE)
