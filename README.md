# Close to Tray Helper

> **[English](README.en.md)** · **[동작 도감](docs/VISUAL-GUIDE.md)** · **[보안 정책](SECURITY.md#한국어-보안-요약)** · **[최신 릴리스](https://github.com/Technoetic/close-to-tray-helper/releases/latest)**

<picture>
  <source media="(prefers-reduced-motion: reduce)" srcset="docs/visuals/hero.png">
  <img src="docs/visuals/hero.gif" alt="마지막 Aside 창의 닫기 단추를 누르면 창이 Windows 트레이로 숨고, 트레이 아이콘을 누르면 다시 열리는 모습">
</picture>

**마지막 Aside 창을 닫아도 `aside` 자동화는 계속 실행됩니다.** Windows 10과 11에서 마지막 창의 ×를 누르면 브라우저가 시스템 트레이로 숨겨집니다. 트레이 아이콘을 클릭하면 작업하던 창이 다시 열립니다.

- **창 닫기와 종료를 구분합니다.** 창이 여러 개면 ×를 누른 창만 닫힙니다. `Alt+F4`는 평소처럼 작동합니다. 도우미를 종료하면 숨겨 둔 창이 모두 작업 표시줄로 돌아옵니다.
- **자동 재시작은 선택 사항입니다.** 새로 설치하면 꺼져 있습니다. v0.4.1까지는 기본으로 켜져 있었고, 업데이트할 때는 기존 설정을 유지합니다. [메모리 다시 시작](#메모리-다시-시작)
- **도우미는 네트워크에 연결하지 않습니다.** 키 입력이나 클릭을 기록하지 않으며 브라우저에 코드를 삽입하지 않습니다. PowerShell 스크립트 하나로 동작하므로 코드를 직접 확인할 수 있습니다.
- **메뉴와 알림은 Windows 언어에 따라 한국어 또는 영어로 표시됩니다.** 설치 프로그램은 영어로 표시됩니다.

**언제 필요한가요?** 직접 또는 AI 도구를 통해 `aside` 명령을 실행하다가 마지막 브라우저 창을 닫으면 작업까지 중단되는 경우에 유용합니다. 이 현상은 Aside 1.0에서 확인했습니다. Aside 2.0에서는 아직 검증하지 않았습니다. 평소 창을 최소화하거나 마지막 창을 닫아도 `aside`가 응답한다면 도우미 없이도 작업을 이어갈 수 있습니다.

Aside를 만든 곳과 관계없는 비공식 도구입니다. 제작사가 만들거나 지원하거나 보증하지 않습니다.

<a name="install"></a>

## 설치

Windows 10 또는 11(64비트)과 Aside 브라우저가 필요합니다. 나머지는 모두 Windows에 들어 있습니다(64비트 Windows PowerShell 5.1, .NET Framework 4, Windows Script Host).

1. [최신 릴리스](https://github.com/Technoetic/close-to-tray-helper/releases/latest)에서 **`close-to-tray-helper-0.5.0-windows.zip`**을 받습니다.
2. ZIP을 오른쪽 단추로 눌러 **압축 풀기**를 고릅니다. ZIP 미리 보기 안에서는 `install.cmd`가 돌지 않습니다.
3. **`install.cmd`**를 두 번 누릅니다. 인터넷에서 받은 파일이라는 경고가 나오면 **실행**을 누르거나, **추가 정보**를 누른 뒤 **실행**을 누릅니다. (먼저 [받은 파일을 확인](#받은-파일-확인)해도 됩니다.)
4. 도우미를 켭니다. `Win+R`을 누르고 아래 줄을 붙여 넣은 뒤 Enter를 누릅니다.

```text
%LOCALAPPDATA%\CloseToTrayHelper\app\close-to-tray-launch.vbs
```

5. 아이콘이 어디에 생겼는지 알림이 뜹니다. Windows 11은 새 아이콘을 시계 옆 **^** 안에 넣어 둡니다. 밖으로 끌어내면 늘 보입니다.

다음 날 저절로 켜지지는 않습니다. 매일 쓰려면 아이콘을 오른쪽 단추로 눌러 **Windows 로그인 시 자동 실행**을 켜세요.

> **처음 해 보기:** Aside 창 하나를 열고 ×를 누른 뒤 트레이 아이콘을 눌러 보세요. 같은 창이 돌아옵니다.

설치기는 이 PC에서 찾은 AI 코딩 도구(Antigravity, Claude Code, Codex)에 [`aside-repl` 스킬](#ai-코딩-도구용-스킬)도 넣어 줍니다. 빼려면 `install.cmd -AppOnly`로 설치하세요.

<a name="update"></a>

### 갱신

새 릴리스를 같은 방법으로 설치하면 됩니다. 설정은 그대로 남습니다. 도우미가 돌고 있으면 **`install.cmd -Restart`**를 쓰세요. 옛 도우미를 끝내고, 설치하고, 새 도우미를 켭니다. 이렇게 옵션을 붙여 실행하려면, 압축을 푼 폴더를 탐색기로 열고 주소 표시줄에 `cmd`를 친 뒤 Enter를 누르세요. 그 창에 명령을 치면 됩니다.

v0.3.0부터 v0.4.1까지는 자동 다시 시작이 처음부터 켜져 있었습니다. 이 가운데 하나에서 올리면 설치기가 켜진 상태를 그대로 지킵니다. 직접 꺼 두었다면 꺼진 채로 남습니다.

<a name="uninstall"></a>

### 제거

`Win+R`을 누르고 **`%LOCALAPPDATA%\CloseToTrayHelper\app\uninstall.cmd`**를 붙여 넣은 뒤 Enter를 누르세요. 도우미를 끝내고, 숨긴 창을 돌려주고, 프로그램·로그인 바로 가기·설정·설치했던 스킬을 지웁니다. 이 가운데 직접 고친 파일이 있으면 아무것도 지우지 않고 멈춘 뒤 어느 파일인지 알려 줍니다. `-Force`를 붙이면 그 파일도 지웁니다. 브라우저는 건드리지 않습니다.

옵션을 붙일 때는 아래 줄을 따옴표까지 그대로 쓰세요. 창이 닫히지 않아서 결과를 읽을 수 있습니다.

```text
cmd /k ""%LOCALAPPDATA%\CloseToTrayHelper\app\uninstall.cmd" -KeepPrefs"
```

<details>
<summary><strong>install.cmd와 uninstall.cmd의 옵션</strong></summary>

| `install.cmd` | |
|---|---|
| `-AppOnly` 또는 `-SkipSkills` | 트레이 도우미만 설치합니다. 이미 있는 스킬은 그대로 둡니다. |
| `-AllHosts` | 폴더가 아직 없어도 세 도구 모두에 스킬을 넣습니다. |
| `-SkillsDir <폴더>` | 스킬을 이 폴더에 넣습니다. 여러 폴더는 따옴표 한 쌍 안에 쉼표로 나눠 적습니다: `-SkillsDir "C:\a,C:\b"`. |
| `-AppDir <폴더>` | `%LOCALAPPDATA%\CloseToTrayHelper\app` 말고 다른 곳에 설치합니다. 설정은 그래도 `%LOCALAPPDATA%\CloseToTrayHelper\prefs.json`에 있고, 이렇게 설치한 것을 지울 때는 그 파일이 남습니다. |
| `-Restart` | 도는 도우미를 끝내고 새 도우미를 켭니다. 돌고 있지 않으면 켭니다. |
| `-Repair` | 설치한 파일 목록이 없어졌거나 망가졌을 때 씁니다. 옛 파일을 옆의 백업 폴더로 옮긴 뒤 모두 다시 설치합니다. 제거해도 그 폴더는 남고, 제거 프로그램이 위치를 알려 줍니다. |

| `uninstall.cmd` | |
|---|---|
| `-KeepPrefs` | `prefs.json`을 남깁니다. |
| `-AppOnly` 또는 `-SkipSkills` | 스킬을 남깁니다. |
| `-Force` | 직접 고친 파일도 지웁니다. |
| `-AppDir <폴더>` | 릴리스 폴더에서 실행하는데 도우미를 다른 곳에 설치했을 때만 필요합니다. |
| `-SkillsDir <폴더>`, `-StartupDir <폴더>` | v0.4.0보다 앞서 설치한 스킬, 다른 폴더에 둔 바로 가기에 씁니다. |

설치한 파일은 SHA-256과 함께 기록합니다. 설치기는 자기 것이 아닌 파일이나 직접 고친 파일을 덮어쓰지 않습니다. 그런 스킬은 빼고 알려 주거나, 아무것도 바꾸기 전에 멈춥니다. 도우미가 다른 폴더에서 돌고 있으면 설치기와 제거기 모두 그것을 건드리지 않고 그렇게 알려 줍니다.

</details>

<a name="check-the-download"></a>

### 받은 파일 확인

릴리스는 한번 공개하면 바꿀 수 없습니다. [GitHub CLI](https://cli.github.com/)가 있으면 이렇게 확인합니다.

```powershell
gh release verify v0.5.0 --repo Technoetic/close-to-tray-helper
gh release verify-asset v0.5.0 .\close-to-tray-helper-0.5.0-windows.zip --repo Technoetic/close-to-tray-helper
```

없으면 `Get-FileHash .\close-to-tray-helper-0.5.0-windows.zip`의 값을 릴리스의 `SHA256SUMS.txt`와 견주어 보세요.

<a name="everyday-use"></a>

## 매일 쓰는 법

| 이렇게 하면 | 이렇게 됩니다 |
|---|---|
| 하나뿐인 창의 ×를 누름 | 트레이로 숨습니다. 브라우저와 명령줄 도구는 계속 돕니다. |
| 여러 창 가운데 하나의 ×를 누름 | 평소처럼 그 창이 닫힙니다. |
| 창을 최소화함 | 이것도 트레이로 숨습니다. |
| 트레이 아이콘을 누름 | 창이 돌아옵니다. 다시 누르면 숨습니다. |
| `Alt+F4` 또는 작업 표시줄 미리보기의 × | 평소처럼 브라우저가 닫힙니다. |
| 메뉴에서 도우미를 끝냄 | 숨긴 창이 최소화된 채로 작업 표시줄에 돌아옵니다. 브라우저는 계속 켜져 있습니다. |

숨은 브라우저는 화면을 덜 자주 그립니다. 움직이는 화면을 확인할 때는 창을 여세요.

<a name="the-tray-menu"></a>

### 트레이 메뉴

아이콘을 오른쪽 단추로 누르면 나옵니다.

<img src="docs/visuals/menu-ko.png" width="324" alt="Windows 11에서 본 한국어 트레이 메뉴">

| 항목 | |
|---|---|
| **브라우저 창 열기** | 숨긴 창을 다시 엽니다. |
| **트레이로 즉시 숨기기** | 열린 창을 숨깁니다. |
| **브라우저 시작 (트레이로)** | 창을 띄우지 않고 Aside를 시작합니다. |
| **브라우저가 붙잡은 메모리: …** | 다시 시작해야만 풀리는 메모리입니다(아래 설명). |
| **자동 다시 시작: …** | 켜져 있는지, 무엇을 기다리는지 보여 줍니다. 다시 시작한 뒤에는 결과가 한 줄 더 나옵니다. |
| **브라우저 다시 시작 (메모리 정리)** | 지금 다시 시작하고 같은 탭을 엽니다. |
| **메모리가 많으면 자리 비운 사이 자동 다시 시작** | 켜기 전까지는 꺼져 있습니다. |
| **숨김 방식: 작업 표시줄만 숨기기 (권장)** | `Alt+Tab` 목록에는 남습니다. |
| **숨김 방식: 완전 숨기기 (Alt+Tab 포함)** | 트레이에만 남습니다. |
| **닫기(×) 클릭 시 트레이로 숨기기** | 끄면 ×가 평소처럼 창을 닫습니다. 마우스 훅도 함께 없어집니다. |
| **Windows 로그인 시 자동 실행** | 시작프로그램 폴더에 바로 가기를 만들거나 지웁니다. |
| **도우미 시작 시 브라우저도 자동 시작** | 도우미와 브라우저를 함께 켭니다. |
| **트레이 도우미 0.5.0 종료 (브라우저 창 복원)** | 도우미를 끝냅니다. 판 번호도 여기서 봅니다. |

어느 방식으로 숨겼든 도우미를 끝낼 때와 로그아웃할 때 창이 모두 작업 표시줄로 돌아옵니다. 도우미가 강제로 꺼졌다면 다시 켜고 아이콘을 누르세요. 창이 돌아옵니다.

<a name="memory-restart"></a>

## 메모리 다시 시작

일부 Aside 판(`1.0.1116.2`에서 확인)은 [브라우저가 끝나야만 풀리는 공유 메모리](https://github.com/at-inc/docs/issues/18)를 하루에 10GB쯤 쌓습니다. 작업 관리자에는 보이지 않지만 PC 전체의 메모리 한도를 차지하고, 브라우저를 며칠씩 켜 두게 하는 이 도우미는 그 문제를 더 키웁니다. 우리가 재어 본 Aside 2.0은 더는 그러지 않았습니다(106시간 뒤 0.09GB). 그러니 켜기 전에 메뉴의 메모리 줄부터 보세요. 브라우저가 8GB 이상 붙잡으면 알림도 뜹니다.

**브라우저 다시 시작 (메모리 정리)**는 바로 다시 시작합니다. **메모리가 많으면 자리 비운 사이 자동 다시 시작**을 켜면 도우미가 대신 하되, 아래가 모두 맞을 때만 합니다.

- 브라우저가 붙잡은 메모리가 4GB 이상입니다.
- 창이 하나뿐이고 그 창이 트레이에 있습니다.
- 10분 동안 키보드와 마우스를 쓰지 않았습니다.
- `aside` 명령줄 도구가 15분 동안 돌지 않았습니다.
- 전체 화면 프로그램이 없고, 브라우저가 소리를 내거나 녹음하지 않습니다.

도우미는 사용자가 닫을 때처럼 창에 닫아 달라고 요청합니다. 프로세스를 강제로 끝내지 않습니다. 그다음 같은 브라우저를 지난 세션과 함께 다시 열고, 창을 트레이로 돌려놓습니다.

> [!WARNING]
> 다시 시작하면 브라우저를 닫을 때 사라지는 것이 똑같이 사라집니다. 적어 놓고 저장하지 않은 글, 시크릿 창, 브라우저 안에서 돌던 AI 작업이 그렇습니다. 도우미는 `aside` 명령줄 도구가 일하는 것은 알 수 있지만, 브라우저 창에서 시킨 작업은 알 수 없습니다.

페이지가 정말 나갈지 물으면 도우미가 창을 보여 주고 답을 기다립니다. 시간 제한과 다시 시작하지 않는 이유는 [동작 도감](docs/VISUAL-GUIDE.md#메모리-다시-시작)에 모두 있습니다.

<a name="if-something-is-not-right"></a>

## 뭔가 이상할 때

| 이런 일이 보이면 | 이렇게 하세요 |
|---|---|
| 시계 옆에 아이콘이 없음 | **^** 안을 보세요. 도우미를 한 번 더 켜 봐도 됩니다. 돌고 있으면 그렇게 알려 줍니다. |
| ×를 눌렀는데 브라우저가 닫힘 | ×는 마지막 창만 숨기고, 작업 표시줄 미리보기가 아니라 창에 있는 ×여야 합니다. **닫기(×) 클릭 시 트레이로 숨기기**가 켜져 있는지 보세요. 브라우저 갱신으로 단추 자리가 바뀐 것 같으면 이슈로 알려 주세요. 최소화는 언제나 됩니다. |
| 메뉴의 × 항목에 "감지 실패"가 보임 | Windows나 보안 프로그램이 마우스 훅을 거절했습니다. 도우미가 5초마다 다시 시도합니다. 그동안은 창을 최소화하세요. |
| 자리를 비운 사이 브라우저가 다시 시작됨 | 자동 다시 시작이 켜져 있습니다. 메뉴에서 끄세요. |
| "브라우저가 붙잡은 메모리: 측정 불가" | 이 숫자는 2023년 9월 업데이트를 받은 Windows 10 22H2와 Windows 11 22H2부터 나옵니다. 더 옛 Windows에서는 `restartAfterHours`에 시간을 적고 메뉴에서 자동 다시 시작을 켜세요. |
| 누를 때 마우스가 머뭇거림 | **닫기(×) 클릭 시 트레이로 숨기기**를 꺼 보세요. 나아지면 이슈로 알려 주세요. |
| 백신이나 회사 보안 프로그램이 경고함 | 숨은 PowerShell 창, 마우스 훅, 시작프로그램 바로 가기는 그런 프로그램에 수상해 보이고, 이 스크립트에는 서명이 없습니다. 허용하기 전에 [보안 정책](SECURITY.md)을 읽고 관리자에게 물어보세요. |
| 옵션을 붙여 다시 켰는데 바뀌지 않음 | 도우미는 하나만 돕니다. 옵션을 쓰지 않았다는 알림이 뜹니다. 명령줄에서 실행했다면 어느 옵션인지도 나오고 종료 코드 3으로 끝납니다. 메뉴에서 바꾸거나 `-Stop`으로 먼저 끄세요. |
| `install.cmd`가 파일 목록이 없거나 망가졌다고 함 | `install.cmd -Repair`를 실행하세요. 안내에 스킬 폴더가 나오면 `install.cmd -AppOnly`로 도우미만 갱신할 수 있습니다. |

<a name="settings-and-commands"></a>

## 설정과 명령

설정은 `%LOCALAPPDATA%\CloseToTrayHelper\prefs.json`에 있고, 도우미가 처음 켜질 때 만듭니다. 대부분 메뉴에서 바꿀 수 있습니다. 메뉴를 쓰면 도우미가 파일을 다시 쓰므로, 파일을 직접 고칠 때는 도우미를 먼저 끄세요. 쓸 수 없는 값은 그 항목만 기본값으로 돌아갑니다. 파일 전체를 읽을 수 없으면 알려 주고, 기본값으로 움직이며, 파일은 그대로 둡니다. 메뉴에서 무언가를 고를 때에야 새 파일을 쓰고 옛 파일은 `prefs.json.bad`로 남깁니다.

| 키 | 기본값 | 뜻 |
|---|---|---|
| `mode` | `"DeleteTab"` | `"DeleteTab"`은 작업 표시줄 단추만 없애고, `"HideWindow"`는 창을 완전히 숨깁니다. |
| `closeToTray` | `true` | 마지막 창의 ×가 창을 숨깁니다. |
| `autoStartAside` | `false` | 도우미와 함께 브라우저를 시작합니다. |
| `autoRestart` | `false` | 자리를 비운 사이 자동으로 다시 시작합니다. |
| `restartAtGB` | `4` | 다시 시작할 메모리 기준. 0.5~1024, `0`이면 메모리를 보지 않습니다. |
| `restartAfterHours` | `0` | 브라우저가 이만큼 돌면 다시 시작합니다. 1~720시간, `0`은 끔. |
| `restartIdleMinutes` | `10` | 키보드와 마우스를 쓰지 않은 시간(분). 1~1440. |
| `restartCliQuietMinutes` | `15` | `aside` 명령줄 도구가 돌지 않은 시간(분). 1~1440. |
| `language` | `"auto"` | `"ko"`, `"en"`, 또는 Windows의 언어를 따르는 `"auto"`. |
| `asideExe` | `""` | 보통 폴더에 있지 않은 Aside의 위치. 브라우저가 도는 것을 보면 도우미가 채웁니다. |
| `welcomeShown` | `false` | 첫 안내를 보여 줬는지 기록합니다. |

```powershell
$helper = "$env:LOCALAPPDATA\CloseToTrayHelper\app\close-to-tray.ps1"
powershell -NoProfile -ExecutionPolicy Bypass -STA -File $helper -Stop
```

`-Stop`이나 `-Show`처럼 도는 도우미에게 시키는 명령은 이렇게 보냅니다. 설정을 바꾸는 옵션은 도우미를 새로 켭니다. 돌던 도우미를 끝낸 뒤, 창 없이 켜지도록 이렇게 하세요.

```powershell
wscript.exe "$env:LOCALAPPDATA\CloseToTrayHelper\app\close-to-tray-launch.vbs" -Language ko
```

<details>
<summary><strong>close-to-tray.ps1의 모든 옵션</strong></summary>

| 옵션 | |
|---|---|
| `-Show`, `-Hide`, `-Toggle` | 도는 도우미에게 창을 열거나 숨기라고 시킵니다. 도우미가 있었는지(`running`)와 전했는지(`sent`)를 알려 줍니다. |
| `-Stop` | 창을 돌려주고 도우미를 끝냅니다. 명령은 바로 돌아옵니다. 브라우저를 다시 시작하는 중이면 브라우저가 열린 뒤에 끝납니다. |
| `-RestartBrowser` | 메뉴 항목처럼 브라우저를 지금 다시 시작합니다. |
| `-StartAside` | 브라우저도 함께 시작합니다. |
| `-InstallStartup`, `-UninstallStartup` | 시작프로그램 폴더의 바로 가기를 만들거나 지웁니다. |
| `-Mode DeleteTab`, `-Mode HideWindow` | 숨기는 방식을 정하고 저장합니다. |
| `-CloseToTray`, `-NoCloseToTray` | × 기능을 켜거나 끄고 저장합니다. |
| `-Language ko`, `en`, `auto` | 언어를 정하고 저장합니다. |
| `-AsideExe <파일>` | Aside의 위치를 알려 주면 도우미가 기억합니다. 찾는 순서는 이 옵션, 환경 변수 `ASIDE_EXE`, 설정의 `asideExe`, 그리고 `%ProgramFiles%`·`%ProgramFiles(x86)%`·`%LOCALAPPDATA%` 아래의 `Aside\Application\Aside.exe`입니다. |
| `-AsideUpScript <파일>` | 브라우저를 시작하는 사용자 스크립트. 없으면 도우미 옆의 `aside-up.ps1`을 쓰고, 그것도 없으면 브라우저를 바로 시작합니다. |
| `-PrefsPath <파일>`, `-StartupDir <폴더>` | 다른 설정 파일이나 시작프로그램 폴더를 씁니다. |
| `-PolicyTest`, `-SelfTest` | 다시 시작 판단을 검사하거나, 작은 시험 창 세 개로 마우스 훅을 검사합니다. |
| `-Json` | 결과를 JSON으로 냅니다. |
| `-Restart` | 여기에는 없는 옵션입니다(`install.cmd`의 옵션). `-RestartBrowser`로 잘못 읽히지 않도록 안내만 하고 종료 코드 2로 끝납니다. |

종료 코드: 0 완료, 1 자체 검사 실패 또는 없는 옵션, 2 `-Restart` 옵션, 3 두 번째 실행이 옵션을 적용하지 못함.

</details>

<a name="skill-for-ai-coding-agents"></a>

## AI 코딩 도구용 스킬

[`aside-repl` 스킬](.agents/skills/aside-repl/SKILL.md)을 쓰면 AI 도구가 지금 켜진 Aside 브라우저에서 페이지를 읽거나 다룹니다. 트레이 도우미가 없어도 됩니다. 새 대화를 열고 이렇게 해 보세요: *"https://github.com/Technoetic/close-to-tray-helper 에서 README의 첫 제목을 읽어 줘."*

| 도구 | 부르는 말 | 폴더 |
|---|---|---|
| Antigravity (`agy`) | `/aside-repl` | `%USERPROFILE%\.gemini\config\skills\aside-repl` |
| Claude Code | `/aside-repl` | `%USERPROFILE%\.claude\skills\aside-repl` 또는 `CLAUDE_CONFIG_DIR` 아래 |
| Codex | `$aside-repl` | `%USERPROFILE%\.agents\skills\aside-repl` 또는 `CODEX_HOME` 아래 |

`PATH`에 있는 `aside` 명령줄 도구와 Python 3.9 이상이 필요합니다. 실행기를 직접 부를 수도 있습니다.

```powershell
$skill = "$env:USERPROFILE\.claude\skills\aside-repl"
python "$skill\scripts\run_repl.py" "$skill\examples\readme-title.js"
```

실행기는 출력을 파일 두 개에 쓰고, 그 위치와 SHA-256을 알려 줍니다. 한 번의 호출은 120초(`--timeout`)가 지나면 그 호출이 시작한 것까지 모두 끝냅니다. 이 PC의 `aside`가 `.cmd` 파일이면 줄바꿈이나 `&` 같은 글자가 든 스크립트는 거절합니다. Windows가 그런 글을 자르거나 명령으로 실행하기 때문입니다. 네이티브 `aside.exe`는 3만 자쯤까지 모두 받습니다.

> [!IMPORTANT]
> 스킬은 사용자가 로그인해 둔 브라우저 안에서 일합니다. 로그인한 페이지에서 돌리게 하기 전에 스크립트를 먼저 읽어 보세요.

<a name="safety"></a>

## 안전

도우미는 마지막 Aside 창의 ×를 눌렀는지 알아보려고 마우스 왼쪽 단추를 살핍니다. 클릭이나 키를 저장하지 않습니다. 브라우저를 찾으려고 실행 중인 프로그램마다 파일 경로를 읽고, 브라우저에서는 메모리 계수, 시작 시각, 명령줄도 읽습니다. 메모리에 든 내용은 읽거나 바꿀 수 없습니다. 무엇에 접근하는지, 같은 계정의 공격자가 무엇을 할 수 있는지, 문제를 비공개로 알리는 방법은 [보안 정책](SECURITY.md)에 있습니다.

<a name="tests"></a>

## 시험

```powershell
python -m unittest discover -s tests -v
python tests/broken_copies.py
```

첫 줄은 진짜 제어 코드를 진짜 창에 대고 돌리되, 화면에 보이지 않는 별도 데스크톱에서 합니다. 그래서 쓰고 있는 도우미나 브라우저를 방해하지 않습니다. 둘째 줄은 도우미, 설치기, 스킬 실행기의 사본을 140가지 넘게 고장 내고, 그때마다 시험이 알아채는지 봅니다. GitHub Actions는 첫 줄을 Windows Server 2022, Windows Server 2025, Windows 11(ARM64)에서, 둘째 줄을 Windows Server 2025에서 돌립니다. 진짜 화면에서 마우스를 움직여 도우미를 조작하는 시험도 합니다(브라우저는 대역).

진짜 Aside 2.0에서는 이 판으로 읽기만 해 봤습니다. Windows 11 PC 한 대에서 닫기 단추를 8번 가운데 8번 찾았고, 눌러 보지는 않았습니다. Windows 10 PC에서 써 봤다는 보고는 아직 없습니다. 작업 표시줄이 같은 Windows Server 2022에서는 통과합니다. [무엇을 어떻게 시험했나](docs/VISUAL-GUIDE.md#무엇을-시험했나)

고치고 싶은 것이 있으면 [CONTRIBUTING.md](CONTRIBUTING.md)(영어)를 보세요. 릴리스를 내는 순서도 거기 있습니다.

<a name="changes"></a>

## 바뀐 점

- **[v0.5.0](https://github.com/Technoetic/close-to-tray-helper/releases/tag/v0.5.0)** · 2026-12-24
  - **새로 설치하면 자동 다시 시작이 꺼져 있습니다.** 이미 쓰던 곳의 설정은 그대로입니다. 메뉴에서 무엇을 기다리는지와 지난번 결과를 볼 수 있습니다.
  - 한국어에 더해 영어 메뉴와 알림이 생겼습니다. 처음 켤 때 아이콘 위치를 알려 줍니다.
  - 브라우저가 바쁠 때, 창을 옮기거나 되돌린 직후, 다른 창이 막 닫힌 직후에도 ×가 창을 숨깁니다. Windows가 알리지 않고 마우스 훅을 없애는 일이 있는데, 이제 도우미가 알아채고 다시 답니다.
  - 도우미가 강제로 꺼져도 다시 켜면 **완전 숨기기**로 숨긴 창을 찾습니다. 최대화한 창은 최대화된 채로 돌아옵니다. 브라우저가 멈춰도 메뉴는 멈추지 않습니다.
  - 다시 시작한 브라우저가 프로필 등 원래 옵션을 지킵니다. 실패하면 말없이 넘어가지 않고 알려 주며, 설치기의 흔한 오류에는 해결 방법도 나옵니다.
  - 가만히 있을 때 쓰는 프로세서 시간이 13분의 1쯤으로 줄었습니다.
  - 없는 옵션을 붙이면 거절합니다. `install.cmd -Restart`와 `uninstall.cmd`가 도는 도우미를 찾습니다. (**v0.4.1에서는 찾지 못합니다.** 옛 제거기를 쓰기 전에 메뉴에서 도우미를 먼저 끝내세요.) `-Repair`가 새로 생겼습니다.
  - 스킬의 실행기는 현재 폴더의 `aside`를 실행하지 않고, `.cmd` 파일이 바꿔 버릴 스크립트를 거절하며, 강제로 꺼질 때 자식 프로세스도 함께 끝냅니다.
- **[v0.4.1](https://github.com/Technoetic/close-to-tray-helper/releases/tag/v0.4.1)** · 2026-12-13: 트레이 아이콘과 시작프로그램 바로 가기가 설치된 `Aside.exe`의 아이콘을 씁니다.
- **[v0.4.0](https://github.com/Technoetic/close-to-tray-helper/releases/tag/v0.4.0)** · 2026-12-12: 소리가 없다고 확인되어야 자동으로 다시 시작하고, 창이 자리를 잡아야 성공으로 칩니다. 마우스 훅이 거절되면 알리고 다시 시도합니다. 제거기는 자기 설치본의 것만 지웁니다.
- **[v0.3.0](https://github.com/Technoetic/close-to-tray-helper/releases/tag/v0.3.0)** · 2026-11-25: 메모리 다시 시작. 더 옛 판은 [모든 릴리스](https://github.com/Technoetic/close-to-tray-helper/releases)에 있습니다.

[MIT 라이선스](LICENSE)
