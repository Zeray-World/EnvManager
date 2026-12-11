# Env Manager · 环境变量管理

> **See and edit every Windows environment variable from one window.**
> No registry spelunking, no memorizing `setx` syntax, no hunting for which dialog holds user variables versus system ones.

![Python](https://img.shields.io/badge/Python-3.8%2B-3776ab?logo=python&logoColor=white)
![PowerShell](https://img.shields.io/badge/PowerShell-5.1%2B-5391fe?logo=powershell&logoColor=white)
![Platform](https://img.shields.io/badge/Platform-Windows%2010%20%2F%2011-2563eb?logo=windows&logoColor=white)
![License](https://img.shields.io/badge/License-MIT-green)
![Beginner friendly](https://img.shields.io/badge/beginner-friendly-brightgreen)

[中文](README.md) · **English**

---

## Why it's beginner-friendly

Installing Python, setting up Java, using Node — that one line in every tutorial, *"add XXX to your environment variables"*, is where a lot of people give up. The built-in editor has three barriers:

| Barrier | Built-in editor | This tool |
|---|---|---|
| **Getting there** | Right-click This PC → Properties → Advanced → Environment Variables (or memorize a `rundll32` command) | **Double-click a .bat** |
| **Layout** | Two separate small windows, user and system split apart | **One merged list**, everything at a glance |
| **Finding things** | Scroll by hand; dozens of Path entries eyeballed | **Type to filter instantly**, by name or value |
| **Understanding** | No idea what's safe to delete | **Built-ins are labeled**, risky actions double-confirm |
| **Recovering from a mistake** | No guidance | Every write is **auto-backed up**, and **↶ 还原上次** undoes the last change in one click |
| **When the tool won't launch** | Dead end | Built-in **"manual how-to"** covering three official methods |

**You don't need to know what an environment variable is.** Open it and you get a table: user/system on the left, variable name in the middle, value on the right. To add, click "＋ 添加". To change, select a row and click "修改值". Then click "应用".

> Step-by-step walkthroughs are in [Getting started from zero](#getting-started-from-zero) below.

---

## What problem does this solve

Windows' built-in environment variable editor has three annoyances:

1. **The entry point is buried** — right-click This PC → Properties → Advanced system settings → Environment Variables, or memorize `rundll32 sysdm.cpl,EditEnvironmentVariables`
2. **Two separate dialogs** — user and system variables live in different windows, so comparing them is painful
3. **No search** — after installing a few dozen dev tools your `Path` holds dozens of entries, and finding one means eyeballing the list

This tool merges both scopes into **one list** with **instant search**, **scope labels**, **right-click to reveal a path**, and a one-click broadcast to notify the system after changes.

---

## Two editions, same features

The repo contains two independent implementations — **use whichever you like**:

| | `py版/` | `bat版/` |
|---|---|---|
| Stack | Python 3.8+ / tkinter | PowerShell 5.1 + WinForms |
| Prerequisites | Python installed | **None** (Windows ships PowerShell) |
| UI | Native tkinter | Native WinForms |
| Startup speed | Fast | Slower (PowerShell startup overhead) |
| Best for | Machines that already have Python | Any Windows box, copy and run |

> **No Python? Use `bat版/`.** It runs on the PowerShell that ships with Windows — nothing to install.

---

## Usage

### Launch

- **Python edition**: double-click `py版/启动环境变量管理.bat`
- **PowerShell edition**: double-click `bat版/启动环境变量管理.bat`

Both launchers locate their interpreter themselves and print a clear message if it's missing — no flash-and-vanish.

### The window

![Main window](截图/主界面.png)

Three sections: a title bar (privilege badge plus a "手动添加教程" link), a search bar, and the variable list.

The list has four columns — Scope / Type / Name / Value:

- **作用域 (Scope)** — User or System
- **类型 (Type)** — Built-in or Custom
- **名称 (Name)** — the variable name
- **值 (Value)** — the variable content

The footer holds `＋ 添加` (Add), `修改值` (Edit value), `删除` (Delete), `↶ 还原上次` (Undo last), with `应用` (Apply) on the right.

![Add dialog](截图/添加对话框.png)

The add dialog: enter a name and value, then choose the scope. **"用户（推荐，无需权限）" — User (recommended, no privileges needed) is selected by default**; the system-level option requires administrator rights and is disabled when not elevated.

### Reading long values (like Path)

A `Path` is easily hundreds or thousands of characters — one long semicolon-separated string that's unreadable as-is.

When you open 修改值 (Edit value), the tool **automatically splits semicolon-separated lists into one entry per line**:

```
C:\Users\...\ffmpeg\bin
C:\Users\...\Python312\Scripts
C:\Users\...\Python312
```

- One path per line, so **you edit the line you care about** instead of hunting inside a wall of text
- Saved back as a single line automatically — **no semicolons are lost**
- A stray blank line you add by accident is cleaned up before saving, so you never get an empty `;;` entry
- Plain values (no semicolons, e.g. `JAVA_HOME`) display unchanged

The UI itself is in Chinese. Control reference: 作用域=Scope, 类型=Type, 名称=Name, 值=Value,
＋添加=Add, 修改值=Edit value, 删除=Delete, 还原上次=Undo last, 应用=Apply, 筛选=Filter,
以管理员身份重启=Restart as administrator, 手动添加教程=Manual how-to.

### Common tasks

| Goal | How |
|---|---|
| **Find a variable** | Type a keyword in the search box — it filters as you type. Click 筛选 (Filter) to narrow by user/system scope or match name/value only |
| **Add** | Click ＋ 添加 → enter name and value → pick scope → OK |
| **Edit** | Select a row → 修改值 (Edit value) → change it → OK |
| **Delete** | Select a row → 删除 (Delete) → confirm |
| **Undo the last change** | Click ↶ 还原上次 (Undo last) → confirm → click 应用 (Apply). Restores the previous value of that variable — or deletes it if it didn't exist before |
| **Reveal a path** | Right-click the row → "打开文件所在位置" (open file location); invalid paths are reported |
| **Change a system variable** | Requires admin — click "以管理员身份重启" (restart as administrator) in the top-right |
| **Read the manual tutorial** | Click "手动添加教程" in the top-right |

> **You must click 应用 (Apply)** — the button shows a ● while there are unapplied changes. Otherwise you've only changed the on-screen list, nothing is written to the registry.

### Safety design

Several guards around dangerous operations:

- **Every write is backed up first** — before anything touches the registry, the variable's old value is snapshotted into a readable JSON history (up to 200 entries), so any mistake is one click away from being undone. See [Backup & undo](#backup--undo) below
- **Sanity checks before writing** — an empty value is rejected outright; a `Path` that no longer contains any Windows system directory triggers a strong warning (usually means you deleted a critical entry), and you must explicitly insist to proceed
- **System-level variables require a second confirmation** — editing or deleting a system variable shows a dialog naming exactly what changes
- **Built-in variables get an extra warning** — `Path`, `SystemRoot`, and friends are tagged "内置" (built-in); deleting them requires two consecutive confirmations
- **Non-admin cannot write system variables** — blocked in the UI rather than failing after the fact
- **The system is notified** — calls `SendMessageTimeout` to broadcast `WM_SETTINGCHANGE`, the same thing `setx` does

### Backup & undo

Editing `Path` wrongly is a *"every system command stops working"*-level accident, so both editions keep an automatic rollback path:

1. **Before each write**, the variable's previous value is recorded as one readable JSON entry:
   ```json
   {
     "time": "2026-12-11 10:00:00",
     "name": "Path",
     "scope": "system",
     "action": "set",
     "existed": true,
     "value": "C:\\Windows\\system32;..."
   }
   ```
   `existed: false` means the variable didn't exist before — undoing deletes it instead of restoring garbage
2. The history is capped at **200 entries** (oldest drop off automatically)
3. Click **↶ 还原上次** (Undo last) to revert the most recent change, then click 应用 (Apply) to make the revert take effect
4. In the Python edition the backup file lives in `py版\backup\` **plus a mirror copy in `%LOCALAPPDATA%\EnvManagerPy\`** — deleting the script folder doesn't take your backups down with it

> Backups record single-variable snapshots, not whole registry hives — the file stays small forever.
> If the backup file can't be written, **the registry write is aborted** — the tool refuses to modify anything it can't roll back.

---

## Getting started from zero

Never touched an environment variable before? Follow one of these once and you've got it.

### Scenario 1: add a program to Path (the most common case)

Say Python is installed at `D:\Python312` and you want `python` to work in any terminal.

1. Double-click the launcher to open the tool
2. Type `path` into the search box — the list narrows to the Path rows (pick the System one)
3. Select it and click **修改值** (Edit value)
4. In the dialog, **append to the end** of the existing content:
   ```
   ;D:\Python312
   ```
   > **Mind the semicolon** — the ASCII `;` is the separator, not the full-width `；`
   > **Don't delete the existing text** — append only, leave the long string in front untouched
5. Click OK, then click **应用** (Apply) at the bottom right
6. **Close every open terminal window**, open a new one, and run `python --version`

> ⚠️ **Back up Path before editing**: select the row → `Ctrl+C` → paste into Notepad and save it.
> If you break something, paste the original back.

### Scenario 2: add a brand-new variable

Say some software wants a `JAVA_HOME` variable:

1. Click **＋ 添加** (Add) at the bottom left
2. **变量名 (Name)**: `JAVA_HOME`
3. **值 (Value)**: `C:\Program Files\Java\jdk-21` (your actual path)
4. Leave **作用域 (Scope)** on the default **"用户（推荐，无需权限）"** — User (recommended, no privileges)
5. OK → click **应用** (Apply)
6. Restart the program that needs it

> **Choosing a scope**: "User" if only your account needs it; "System" only if every account does (requires admin).
> When unsure, pick User — it works the same and needs no elevation.

### Scenario 3: just looking, not changing

To see what a program configured:

1. Type a keyword into the search box — `java`, `node`, `proxy`
2. Read the **值 (Value)** column
3. **If you're only looking, don't click anything — just close the window.** Nothing is modified.

### The three traps that catch people

| Trap | Consequence | How to avoid it |
|---|---|---|
| **Using a full-width `；` in Path** | Every entry after it stops working | Use the ASCII `;` |
| **Not clicking 应用** | Nothing is saved, not even after a reboot | A ● on the button means unsaved changes |
| **Not restarting programs** | The new variable isn't visible | Restart that program — you don't need to reboot |

---

## ⚠️ Why some programs still don't see the change

**Environment variables only apply to newly created processes.** Programs already running — including your open CMD, PowerShell, VS Code, and IDE — keep their copy of the old environment.

To verify:

```bat
:: in a NEW cmd window
echo %MY_VAR%
```

```powershell
# in a NEW PowerShell window
$env:MY_VAR
```

If a new window sees it and the old one doesn't, the change worked — just restart those programs.

> Signing out and back in is the most reliable way to propagate everything.

---

## Tutorial: editing variables by hand when the tool won't launch

The same content is behind the "?" button in the app; here it is for reference.

### Method 1 · GUI (simplest)

1. Press `Win + R`, enter this and hit Enter:
   ```
   rundll32 sysdm.cpl,EditEnvironmentVariables
   ```
2. The top half is **user variables**, the bottom half is **system variables**
3. Select the user section → click **New**
4. Enter the name and value
5. OK → OK on the outer window
6. Reopen your terminal

### Method 2 · Command line (one-liner)

```bat
setx MY_VAR "C:\my\path"
```

| Form | Meaning |
|---|---|
| `setx NAME VALUE` | Writes a **user** variable |
| `setx NAME VALUE /M` | Writes a **system** variable (needs admin) |
| `setx NAME /?` | Show help |

> ⚠️ **`setx` silently truncates values longer than 1024 characters.**
> Never use `setx` for `Path` — your `Path` is likely already past 1024 characters, and one edit will chop off the tail. Use the GUI or this tool instead.

### Method 3 · Registry (advanced — back up first)

| Scope | Registry location |
|---|---|
| User variables | `HKEY_CURRENT_USER\Environment` |
| System variables | `HKEY_LOCAL_MACHINE\SYSTEM\CurrentControlSet\Control\Session Manager\Environment` |

After editing, trigger a broadcast from an elevated CMD, or just sign out and back in.

### Pitfalls

- **Variable names cannot contain `=`**
- **Don't add your own quotes around values containing spaces** — both the GUI and this tool handle that
- **`Path` is a list**; separate entries with a **semicolon `;`** (ASCII, not the full-width `；`)
- **Copy your whole `Path` into Notepad before editing** so you can paste it back if something breaks
- **A program can't see a new variable** → it was started before the change; restart it

---

## Project layout

```
EnvManager/
├── README.md                       Documentation (English)
├── LICENSE                         MIT
├── 截图/
│   ├── 主界面.png                   Result: main window
│   └── 添加对话框.png               Result: add dialog
├── py版/
│   ├── env_manager.py              Main program (Python 3.8+ / tkinter)
│   ├── 启动环境变量管理.bat          Launcher (finds py / pythonw)
│   └── backup/                     ← created at runtime; your write history (not in the repo)
└── bat版/
    ├── env-manager.ps1             Main program (PowerShell 5.1 + WinForms)
    └── 启动环境变量管理.bat          Launcher
```

> `desktop.ini` files only give folders a custom icon in Explorer; they carry machine-specific
> paths, so they are not committed. **The program runs fine without them.**

---

## Technical notes

### How it reads and writes

Both editions talk to the registry directly instead of shelling out to `setx`:

| | Python edition | PowerShell edition |
|---|---|---|
| Registry API | `winreg` | `Microsoft.Win32.Registry` |
| UI | `tkinter` + `ttk.Treeview` | `System.Windows.Forms.DataGridView` |
| Elevation check | `shell32.IsUserAnAdmin` | `WindowsPrincipal.IsInRole` |
| Broadcast | `user32.SendMessageTimeoutW` | Same P/Invoke |

Writing the registry directly means **you escape `setx`'s 1024-character limit** — `Path` can be as long as it needs to be.

### Why built-in variables are flagged

`Path`, `SystemRoot`, `TEMP` and others are used by Windows itself; deleting them breaks things. The program keeps a list of built-in names and, on a match:

- Labels the row "内置" (built-in)
- Requires two consecutive confirmations before deletion

---

## Known limitations

- **Windows only.** Built on `winreg`, WinForms, and Win32 APIs; cross-platform support isn't planned
- **Process-level variables aren't shown.** Only user and system variables persisted in the registry are read and written
- **Programs must be restarted after a change.** That's Windows behavior, not a flaw in the tool
- **The PowerShell edition starts a bit slowly.** PowerShell itself takes 1–2 seconds to boot — interpreter overhead

---

## License

[MIT License](LICENSE)

Free to use, modify, and distribute.
