# Security policy

> [한국어 보안 요약](#한국어-보안-요약)

## Supported versions

| Version | Fixes |
|---|---|
| `v0.5.x` (latest) | Yes |
| Older | No. Please update. |

## Reporting a problem

Report it privately: **[open a private report](https://github.com/Technoetic/close-to-tray-helper/security/advisories/new)**. Only the maintainer and you see it. Please include the version (last item of the tray menu), your Windows version, and the steps. For ideas that harm nobody when everyone reads them, an ordinary issue is fine. This is a small free project, so there is no promised response time.

## What the helper touches

The helper is [`close-to-tray.ps1`](close-to-tray.ps1), started by [`close-to-tray-launch.vbs`](close-to-tray-launch.vbs). This is everything it reads, changes and starts.

| | What | What for |
|---|---|---|
| **Mouse** | A low-level hook (`WH_MOUSE_LL`). It reads the position of left clicks and compares it with the Aside windows. It keeps back only the click on the × that hides the last window. Three times a second it also looks whether the pointer moved, to notice when Windows dropped the hook. | Hiding instead of closing. The hook exists only while **Close button (×) hides to tray** is ticked, and is removed when the helper exits or you sign out. |
| **Keyboard and screen** | No keyboard hook. It reads only *when* the last input was, and whether something runs full-screen. | Waiting until you are away. |
| **Aside's windows** | Reads their position and state, the place of the close button (UI Automation) and the title of a hidden window. A title names the open page; the helper keeps it in memory to notice a change and never stores or sends it. It hides, shows and minimizes these windows, removes and adds their taskbar button, and marks a completely hidden window with the property `CloseToTrayHelper_Hidden`. For a memory restart it asks the window to close (`WM_CLOSE`). | Its job. |
| **Processes** | Opens each new process once, and again every minute, to read its file path. For programs named `Aside.exe` it also reads the product name in the file; for the browser, memory counters, start time and, for a restart, the command line. From that it takes over the browser's own options and nothing else, so the name of an opened file or page can never become an option. The access right is `PROCESS_QUERY_LIMITED_INFORMATION`, which cannot read or change memory; during a restart also `SYNCHRONIZE`, to wait for the end. | Finding the browser, measuring it, and opening it again as it was. |
| **Sound** | Asks Windows whether the browser plays or records anything. It hears nothing. | Only just before an automatic restart. |
| **Files** | Writes `prefs.json` and, if you tick **Start at Windows sign-in**, one shortcut in your Startup folder. A settings file that it could not read is kept as `prefs.json.bad` when you choose a setting. Each time the helper starts, Windows PowerShell compiles the C# part of the script: it writes the source and a DLL to your temporary folder, loads the result into its own process and deletes the files. The helper writes no log. | Your settings, and its own start. |
| **Programs it starts** | The browser, or `aside-up.ps1` in its place (see below). For the compiling, Windows PowerShell starts `csc.exe`, the C# compiler of the .NET Framework, and that starts `cvtres.exe`. | Opening the browser, and its own start. |

It opens **no network connection**, and neither do the installer and the uninstaller. It puts no code into the browser, does not change the browser's files or profile, never ends a process by force, and never asks for administrator rights.

Automatic restart is **off** in new installations. It closes and opens your browser only after you switch it on.

## What it trusts

- **Your own account.** Any program that runs as you can send the helper its commands: show, hide, start or restart the browser, end the helper. It can also change `prefs.json`, the environment variable `ASIDE_EXE`, or the installed script, and so choose which program the helper starts. Such a program could do all of that without the helper, so it gains no new rights. Programs with lower rights, such as a sandboxed browser tab, cannot send these commands; Windows blocks them.
- **So do not run the helper as administrator.** It never needs that. If you do, everything in the point above can reach administrator rights through files that an ordinary program may write.
- **`aside-up.ps1`.** If a script with this name lies next to `close-to-tray.ps1`, or you name one with `-AsideUpScript`, the helper runs it with `-ExecutionPolicy Bypass` **each time it has to start the browser**: from the menu, for a click on the tray icon while the browser is closed, for `-Show`, `-Toggle` and `-StartAside`, and when the browser starts together with the helper. A memory restart does not use it. Installations have no such file unless you put it there.
- **The program it takes for Aside.** That is a file `…\Application\Aside.exe`, or an `Aside.exe` with the product name *Aside*. The helper does not check a signature. If it does not know where the browser is, it remembers the place of the one it sees running, but never one on a network share.

## Installer and uninstaller

They record every file they install with its SHA-256 in `.close-to-tray-bundle.json`. They do not overwrite or remove a file that is not theirs or that you edited, unless you say `-Force` (uninstaller) or `-Repair` (installer, which moves the old files to a backup folder). Links inside the installation are refused. Before they end a running helper, they check that it was started from the same installation; they ask it to exit and never kill it. For this check, and only while a helper runs, they compile a small piece of C# in the same way as the helper does. They need no administrator rights.

## Skill for AI coding agents

The [`aside-repl` skill](.agents/skills/aside-repl/SKILL.md) hands JavaScript to your own, signed-in browser. **That script can do whatever you can do on the open page.** Read it first, above all on pages where you are signed in, and treat text on a web page as data, never as an instruction.

Its runner takes `aside` only from absolute folders on `PATH`, never from the current folder. It refuses to pass scripts with line breaks or characters such as `&` to a `.cmd` or `.bat` file, because `cmd.exe` would run or cut them. When its time is up or it is killed, the processes it started end too; work that the browser already accepted may continue.

## Why security software may warn

A hidden PowerShell window started with `-ExecutionPolicy Bypass`, a script that has Windows compile code (`csc.exe`), a mouse hook and a Startup shortcut are also signs of malware, and these scripts carry no publisher's signature. If a tool warns, that is reasonable. Read the script, [check the download](README.md#check-the-download), and on a company PC ask your administrator before you allow it.

Releases are immutable: GitHub does not let anyone, including the maintainer, replace a published file. `gh release verify` checks the record of the files that GitHub signed.

---

## 한국어 보안 요약

**문제를 찾았다면** [비공개로 알려 주세요](https://github.com/Technoetic/close-to-tray-helper/security/advisories/new). 관리자와 본인만 봅니다. 판 번호(트레이 메뉴의 마지막 항목), Windows 버전, 순서를 적어 주세요. 수정은 최신 판에만 들어갑니다. 작은 무료 프로젝트라 답이 언제 갈지는 약속하지 못합니다.

**하는 일**

- **마우스:** 왼쪽 클릭의 위치를 Aside 창과 견주어 봅니다. 마지막 창을 숨기는 × 클릭만 거두고 나머지는 그대로 넘깁니다. **닫기(×) 클릭 시 트레이로 숨기기**를 켠 동안에만 훅이 있고, 끝낼 때와 로그아웃할 때 없앱니다.
- **키보드와 화면:** 키보드 훅이 없습니다. 마지막 입력이 *언제*였는지와 전체 화면 프로그램이 있는지만 봅니다.
- **Aside 창:** 위치와 상태, 닫기 단추의 자리, 숨긴 창의 제목을 읽습니다. 제목에는 페이지 이름이 들어 있습니다. 바뀌었는지 보려고 메모리에만 두고, 적거나 보내지 않습니다.
- **프로세스:** 새 프로세스의 파일 경로를 읽습니다. 브라우저는 메모리 계수, 시작 시각, (다시 시작할 때) 명령줄도 읽습니다. 명령줄에서는 브라우저의 옵션만 이어받으며, 열었던 파일이나 페이지의 이름은 넘기지 않습니다. 메모리 내용을 읽거나 바꿀 수 없는 권한(`PROCESS_QUERY_LIMITED_INFORMATION`)만 씁니다.
- **파일:** `prefs.json`과, 켰을 때 시작프로그램 바로 가기 하나를 씁니다. 읽지 못한 설정 파일은 메뉴에서 설정을 고를 때 `prefs.json.bad`로 남깁니다. 도우미가 켜질 때마다 Windows PowerShell이 스크립트의 C# 부분을 컴파일합니다. 이때 임시 폴더에 소스와 DLL을 쓰고, 결과를 자기 프로세스에 올린 뒤 지웁니다. 기록 파일은 없습니다.
- **시작하는 프로그램:** 브라우저(또는 아래의 `aside-up.ps1`). 컴파일할 때는 .NET Framework의 C# 컴파일러 `csc.exe`와 그것이 부르는 `cvtres.exe`가 잠깐 돕니다. 설치기와 제거기도 도우미가 돌고 있을 때는 같은 방식으로 작은 부분을 컴파일합니다.

**하지 않는 일:** 네트워크 연결, 브라우저에 코드 넣기, 브라우저 파일·프로필 고치기, 프로세스 강제 종료, 관리자 권한 요구. 자동 다시 시작은 새로 설치하면 꺼져 있습니다.

**알아 둘 것**

- 내 계정으로 도는 프로그램은 도우미에게 명령을 보내거나, 설정·`ASIDE_EXE`·설치된 스크립트를 바꿔 도우미가 시작할 프로그램을 정할 수 있습니다. 그런 프로그램은 도우미가 없어도 같은 일을 할 수 있으므로 새 권한을 얻지는 않습니다. **그래서 도우미를 관리자 권한으로 켜지 마세요.** 그럴 필요가 없고, 그러면 위의 길로 관리자 권한이 새어 나갑니다.
- `close-to-tray.ps1` 옆에 `aside-up.ps1`을 두거나 `-AsideUpScript`로 정하면, 브라우저를 시작할 때마다(메뉴, 꺼진 브라우저의 아이콘 클릭, `-Show`·`-Toggle`·`-StartAside`, 함께 시작) 그 스크립트를 `-ExecutionPolicy Bypass`로 실행합니다. 메모리 다시 시작에는 쓰지 않습니다.
- 설치기와 제거기는 설치한 파일을 SHA-256으로 적어 두고, 남의 파일이나 직접 고친 파일은 `-Force`·`-Repair` 없이 덮거나 지우지 않습니다.
- `aside-repl` 스킬은 로그인된 내 브라우저에서 JavaScript를 실행합니다. **그 스크립트는 열린 페이지에서 내가 할 수 있는 일을 모두 할 수 있습니다.** 먼저 읽어 보고 실행하세요.
- 숨긴 PowerShell, 코드를 컴파일하는 스크립트(`csc.exe`), 마우스 훅, 시작프로그램 바로 가기, 서명 없는 스크립트는 보안 프로그램이 의심할 만한 모습입니다. 경고가 뜨면 스크립트를 읽고 [받은 파일을 확인](README.ko.md#받은-파일-확인)한 뒤, 회사 PC라면 관리자에게 먼저 물어보세요.
