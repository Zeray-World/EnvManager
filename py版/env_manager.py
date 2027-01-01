# -*- coding: utf-8 -*-
"""
============================================================
  环境变量管理  env-manager (Python 版)
  · 功能与 bat 版完全一致
  · 搜索：输入关键字即时过滤；旁边「筛选」可限定 用户/系统、键/值
  · 添加：填写 名称 + 值 → 确定 → 应用
  · 修改 / 删除：选中一行；系统级变量会二次弹窗确认
  · 右键：打开文件所在位置（路径错误会提示）
  · 右上角：手动添加教程（程序出问题时的兜底方案）
============================================================
"""

import ctypes
import json
import os
import re
import subprocess
import sys
import time
import winreg

import tkinter as tk
from tkinter import ttk, messagebox

# ---------------- 常量 ----------------

REG_MACHINE_SUB = r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"
REG_USER_SUB = "Environment"

# 备份文件跟着脚本走，不写死绝对路径；删掉脚本目录等于备份一起丢，
# 所以这里额外往 %LOCALAPPDATA% 也留一份。
_APP_DIR = os.path.dirname(os.path.abspath(__file__))
BACKUP_DIR = os.path.join(_APP_DIR, "backup")
BACKUP_FILE = os.path.join(BACKUP_DIR, "env-history.json")
BACKUP_MIRROR = os.path.join(
    os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"),
    "EnvManagerPy", "env-history.json")
BACKUP_KEEP = 200

BUILTIN_NAMES = {
    "path", "pathext", "comspec", "os", "windir", "systemroot", "systemdrive",
    "temp", "tmp", "programdata", "programfiles", "programfiles(x86)", "programw6432",
    "commonprogramfiles", "commonprogramfiles(x86)", "commonprogramw6432",
    "allusersprofile", "appdata", "localappdata", "userprofile", "username",
    "userdomain", "userdomain_roamingprofile", "computername", "homedrive",
    "homedir", "homeshare", "logonserver", "number_of_processors",
    "processor_architecture", "processor_identifier", "processor_level",
    "processor_revision", "public", "psmodulepath",
}

BG = "#FFFFFF"
TEXT = "#1F2329"
SUB = "#6B7280"
MUTED = "#787878"
LINE = "#E5E7EB"
SOFT = "#F7F8FA"
ACCENT = "#2563EB"
ACCENT_LIGHT = "#E8F0FE"
WARN = "#B45309"
DANGER = "#B91C1C"
OK_GREEN = "#15803D"

FONT_FAMILY = "Microsoft YaHei UI"

HELP_TEXT = """如果本工具哪天打不开了，你可以用下面的办法自己添加环境变量，效果完全一样。

【方法一 · 图形界面（最简单）】
1. 按 Win + R，输入下面的命令后回车：
   rundll32 sysdm.cpl,EditEnvironmentVariables
2. 在弹出的窗口里，上半部分是「用户变量」，下半部分是「系统变量」
3. 选中「用户变量」，点【新建】
4. 变量名填：A
   变量值填：111
5. 点【确定】，再点外层窗口的【确定】
6. 关掉本工具和已打开的命令行窗口，重新打开一个新的命令行窗口

【方法二 · 命令行（一行搞定）】
setx A 111
· 不加参数＝写进用户变量，随时可用
· 加 /M ＝写进系统变量，需要管理员权限：setx A 111 /M
· 注意：setx 的值最长 1024 字符，超长会截断（改 Path 慎用）

【方法三 · 注册表（进阶，改前先备份）】
用户变量：HKEY_CURRENT_USER\\Environment
系统变量：HKEY_LOCAL_MACHINE\\SYSTEM\\CurrentControlSet\\Control\\Session Manager\\Environment

【怎么验证生效了】
新开一个命令行窗口，执行：echo %A%
PowerShell 里执行：$env:A

【常见问题】
· 加完发现程序读不到 → 那个程序是在添加之前打开的，必须关掉重开
· 变量名不能包含等号＝，值里可以有空格，但不要自己加引号
· Path 是「路径列表」，多个路径之间用英文分号 ; 分隔，不要用中文分号
· 改 Path 前建议先全选复制一份存到记事本，改坏了可以粘回去
"""

# ---------------- 系统能力 ----------------


def is_admin():
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def broadcast_change():
    """通知系统环境变量已变更（等价于 setx 的广播）。"""
    try:
        fn = ctypes.windll.user32.SendMessageTimeoutW
        fn.argtypes = [
            ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_wchar_p,
            ctypes.c_uint, ctypes.c_uint, ctypes.POINTER(ctypes.c_ulong),
        ]
        fn.restype = ctypes.c_void_p
        res = ctypes.c_ulong(0)
        fn(ctypes.c_void_p(0xFFFF), 0x001A, ctypes.c_void_p(0), "Environment",
           0x0002, 3000, ctypes.byref(res))
    except Exception:
        pass


def relaunch_as_admin():
    try:
        exe = sys.executable
        if exe.lower().endswith("python.exe"):
            cand = exe[: -len("python.exe")] + "pythonw.exe"
            if os.path.exists(cand):
                exe = cand
        script = os.path.abspath(sys.argv[0])
        ctypes.windll.shell32.ShellExecuteW(
            None, "runas", exe, '"%s"' % script, None, 1)
    except Exception:
        pass


def scope_root(scope):
    return winreg.HKEY_LOCAL_MACHINE if scope == "系统" else winreg.HKEY_CURRENT_USER


def scope_sub(scope):
    return REG_MACHINE_SUB if scope == "系统" else REG_USER_SUB


def kind_of(name, scope):
    builtin = name.lower() in BUILTIN_NAMES
    if scope == "系统":
        return "系统内置" if builtin else "程序添加"
    return "用户覆盖" if builtin else "用户添加"


def read_scope(scope):
    items = []
    try:
        key = winreg.OpenKey(scope_root(scope), scope_sub(scope), 0, winreg.KEY_READ)
    except OSError:
        return items
    try:
        idx = 0
        while True:
            try:
                name, data, typ = winreg.EnumValue(key, idx)
            except OSError:
                break
            idx += 1
            if not name:
                continue
            if isinstance(data, bytes):
                try:
                    data = data.decode("mbcs", "replace")
                except Exception:
                    data = repr(data)
            items.append({
                "name": name,
                "value": str(data),
                "scope": scope,
                "kind": kind_of(name, scope),
                "type": typ,
            })
    finally:
        winreg.CloseKey(key)
    return items


KIND_ORDER = {"系统内置": 0, "程序添加": 1, "用户覆盖": 2, "用户添加": 3}


def read_all():
    rows = read_scope("系统") + read_scope("用户")
    rows.sort(key=lambda r: (0 if r["scope"] == "系统" else 1,
                             KIND_ORDER.get(r["kind"], 9), r["name"].lower()))
    return rows


def find_one(name, scope):
    for r in read_all():
        if r["name"].lower() == name.lower() and r["scope"] == scope:
            return r
    return None


# ---------------- 备份 / 还原 ----------------
# 写环境变量（尤其 Path）出错就是「系统命令全失效」级别的事故。
# 每次真正写注册表之前，先把「这个变量原来的值」记一条可读的 JSON。

def load_backup_history():
    """读历史（新的在前）。主副本只读时改动可能只写进镜像，比较两份修改时间取最新可读记录。"""
    best = None
    for idx, p in enumerate((BACKUP_FILE, BACKUP_MIRROR)):
        try:
            with open(p, "r", encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            continue
        if isinstance(data, list):
            try:
                mtime = os.path.getmtime(p)
            except OSError:
                mtime = 0.0
            if best is None or (mtime, idx) > (best[0], best[1]):
                best = (mtime, idx, data)
    return best[2] if best is not None else []


def _save_backup_history(rows):
    rows = rows[:BACKUP_KEEP]
    text = json.dumps(rows, ensure_ascii=False, indent=2)
    ok = False
    for p in (BACKUP_FILE, BACKUP_MIRROR):
        try:
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w", encoding="utf-8") as f:
                f.write(text)
            ok = True
        except OSError:
            continue
    if not ok:
        raise OSError("备份文件写入失败（程序和镜像目录都写不进去），已中止写入")


def read_raw_value(name, scope):
    """直接读单个值（不枚举整张表）。备份用，比 read_all() 快几个数量级。"""
    try:
        key = winreg.OpenKey(scope_root(scope), scope_sub(scope), 0, winreg.KEY_READ)
    except OSError:
        return None
    try:
        data, _typ = winreg.QueryValueEx(key, name)
    except OSError:
        return None
    finally:
        winreg.CloseKey(key)
    if isinstance(data, bytes):
        try:
            data = data.decode("mbcs", "replace")
        except Exception:
            data = repr(data)
    return str(data)


def read_raw_type(name, scope):
    """读变量原有的注册表值类型（REG_SZ / REG_EXPAND_SZ），读不到返回 None。"""
    try:
        key = winreg.OpenKey(scope_root(scope), scope_sub(scope), 0, winreg.KEY_READ)
    except OSError:
        return None
    try:
        _, typ = winreg.QueryValueEx(key, name)
        return typ
    except OSError:
        return None
    finally:
        winreg.CloseKey(key)


def save_var_backup(name, scope, action):
    """记录一条修改前快照。existed=False 表示原本不存在（还原时应删掉）。"""
    old = read_raw_value(name, scope)
    old_type = read_raw_type(name, scope) if old is not None else None
    entry = {
        "time": time.strftime("%Y-%m-%d %H:%M:%S"),
        "name": name,
        "scope": scope,
        "action": action,
        "existed": old is not None,
        "value": old if old is not None else "",
        "type": old_type,
    }
    rows = load_backup_history()
    rows.insert(0, entry)
    _save_backup_history(rows)
    return entry


def _is_value_missing_error(exc):
    """区分「值本来就不存在」（winerror 2）与权限不足等真实失败。"""
    if isinstance(exc, FileNotFoundError):
        return True
    winerror = getattr(exc, "winerror", None)
    if winerror is not None:
        return winerror == 2
    return getattr(exc, "errno", None) == 2


def undo_last_change():
    """还原最近一次改动。返回说明文本；没有记录时返回 None。失败抛异常并保留记录。"""
    rows = load_backup_history()
    if not rows:
        return None
    last, rest = rows[0], rows[1:]
    if last.get("existed"):
        write_var(last["name"], last.get("value", ""), last["scope"], skip_backup=True,
                  value_type=last.get("type"))
    else:
        try:
            delete_var(last["name"], last["scope"], skip_backup=True)
        except OSError as exc:
            if not _is_value_missing_error(exc):
                raise
            if read_raw_value(last["name"], last["scope"]) is not None:
                raise
    _save_backup_history(rest)
    return "[%s] %s 变量 %s 已%s" % (
        last.get("time", ""), last.get("scope", ""), last.get("name", ""),
        "恢复为原来的值" if last.get("existed") else "删掉（原本不存在）")


def check_path_value_sane(name, value):
    """写入前最后一道闸：Path 被写成空、或丢掉系统目录 = 命令全失效。
    返回 (ok, 提示文本)；ok=False 表示应拦截。"""
    if not (value or "").strip():
        return False, f"变量「{name}」的值是空的，已拒绝写入。\n\n把 Path 之类写成空值会让系统命令大范围失效；确实要空值请改用【删除】。"

    if name.lower() != "path":
        return True, ""

    items = [x for x in value.split(";") if x.strip()]
    if not items:
        return False, "Path 里一条非空路径都没有，已拒绝写入。"

    has_system = False
    for p in items:
        low = p.strip().lower()
        if "%systemroot%" in low or "%windir%" in low or "%systemdrive%" in low:
            has_system = True
            break
        if re.search(r"[\\/]windows[\\/](system32|system)?$", low):
            has_system = True
            break
        if re.match(r"^[a-z]:[\\/]windows", low):
            has_system = True
            break
    if not has_system:
        return True, ("新的 Path 里找不到 Windows 系统目录（如 %SystemRoot%\\system32）。\n\n"
                      "这通常意味着你误删了关键条目，写进去之后很多系统命令会直接失效。\n\n"
                      "原值已自动备份，可以用【还原上次】撤回。")
    return True, ""


def write_var(name, value, scope, skip_backup=False, value_type=None):
    root = scope_root(scope)
    sub = scope_sub(scope)

    # 先备份原始值；备份失败直接抛，绝不带着「没有备份」继续写
    if not skip_backup:
        save_var_backup(name, scope, "set")

    # 类型优先级：撤销记录的原类型 > 注册表现有类型 > 新变量按 %...% 推断。
    # 保留 REG_SZ 原类型，避免字面量 %TEMP% 被改成 REG_EXPAND_SZ 后在新进程里被展开。
    kind = None
    if value_type is not None:
        try:
            vt = int(value_type)
            if vt in (winreg.REG_SZ, winreg.REG_EXPAND_SZ):
                kind = vt
        except (TypeError, ValueError):
            kind = None
    if kind is None:
        try:
            rk = winreg.OpenKey(root, sub, 0, winreg.KEY_READ)
            try:
                _, old_type = winreg.QueryValueEx(rk, name)
                if old_type in (winreg.REG_SZ, winreg.REG_EXPAND_SZ):
                    kind = old_type
            except OSError:
                pass
            finally:
                winreg.CloseKey(rk)
        except OSError:
            pass
    if kind is None:
        kind = winreg.REG_EXPAND_SZ if re.search(r"%[^%]+%", value) else winreg.REG_SZ

    key = winreg.OpenKey(root, sub, 0, winreg.KEY_SET_VALUE)
    try:
        winreg.SetValueEx(key, name, 0, kind, value)
    finally:
        winreg.CloseKey(key)


def delete_var(name, scope, skip_backup=False):
    if not skip_backup:
        save_var_backup(name, scope, "delete")
    key = winreg.OpenKey(scope_root(scope), scope_sub(scope), 0, winreg.KEY_SET_VALUE)
    try:
        winreg.DeleteValue(key, name)
    finally:
        winreg.CloseKey(key)


def _read_reg_key_names():
    names = set()
    try:
        for scope in ("系统", "用户"):
            for item in read_scope(scope):
                names.add(str(item["name"]).upper())
    except Exception:
        pass
    return names


# 记录启动时及上次同步时注册表管理的键名集合（仅注册表键名，不含进程私有变量）
_LAST_REG_ENV_KEYS = _read_reg_key_names()


def sync_process_env():
    """从注册表刷新当前进程的用户/系统环境变量，避免修改后本窗口展开仍用启动旧快照。
    同名用户级覆盖系统级（Path 按系统+用户拼接）；删除或撤销新建的注册表变量同步移除，
    从未进入注册表集合的进程私有变量不删除。"""
    global _LAST_REG_ENV_KEYS
    raw = {}
    try:
        for scope in ("系统", "用户"):
            for item in read_scope(scope):
                key = item["name"].upper()
                value = item["value"]
                if scope == "用户" and key == "PATH" and key in raw and value and raw[key]:
                    value = raw[key].rstrip(";") + ";" + value.lstrip(";")
                raw[key] = value
    except Exception:
        return False
    if not raw:
        return False

    current_keys = set(raw.keys())
    removed_keys = _LAST_REG_ENV_KEYS - current_keys
    for k in removed_keys:
        try:
            os.environ.pop(k, None)
        except (OSError, ValueError):
            pass

    resolved = {k.upper(): str(v) for k, v in os.environ.items()}
    for k in removed_keys:
        resolved.pop(k, None)
    resolved.update(raw)
    _LAST_REG_ENV_KEYS = current_keys
    pattern = re.compile(r"%([^%]+)%")

    def repl(match):
        return resolved.get(match.group(1).upper(), match.group(0))

    for _ in range(8):
        changed = False
        for key, value in raw.items():
            expanded = pattern.sub(repl, value)
            if expanded != resolved.get(key):
                resolved[key] = expanded
                changed = True
        if not changed:
            break

    for key in raw:
        try:
            os.environ[key] = resolved[key]
        except (OSError, ValueError):
            pass
    return True


def expand(value):
    sync_process_env()
    return os.path.expandvars(value)


def is_semicolon_list(name, value):
    """是否按分号列表拆成多行编辑：仅限 Path 路径列表，普通变量里的分号属于内容本身。"""
    return (name or "").strip().lower() == "path" and ";" in value and "\n" not in value


def open_location(value):
    """尝试打开该值对应的位置；成功不提示，失败才提示。"""
    raw = expand(value)
    parts = [p.strip().strip('"') for p in raw.split(";")] if ";" in raw else [raw.strip().strip('"')]
    for p in parts:
        if not p:
            continue
        try:
            if os.path.isdir(p):
                subprocess.Popen(['explorer.exe', os.path.normpath(p)])
                return True
            if os.path.isfile(p):
                subprocess.Popen(['explorer.exe', '/select,' + os.path.normpath(p)])
                return True
        except Exception:
            continue

    shown = raw if len(raw) <= 300 else raw[:300] + "…"
    messagebox.showwarning(
        "路径疑似错误",
        "打开失败：这个值不是一个有效路径，或者该路径已经不存在。\n\n"
        "值：\n%s\n\n"
        "它可能本来就不是路径（例如数字、开关标记、网址），也可能是路径写错了。" % shown,
    )
    return False


# ---------------- 界面 ----------------


class App(object):
    PLACEHOLDER = "搜索变量名或值…"

    def __init__(self, root):
        self.root = root
        self.is_admin = is_admin()

        self.filter_user = True
        self.filter_system = True
        self.match_name = True
        self.match_value = True

        self.dirty = False
        self.keyword = tk.StringVar()
        self.status_var = tk.StringVar(value="输入关键字可搜索；选中一行可修改或删除。")
        self.count_var = tk.StringVar(value="")

        self._build()
        self._reload()
        self._update_filter_btn()
        self.root.after(120, lambda: self.search_entry.focus_set())

    # ---------- 布局 ----------

    def _build(self):
        root = self.root
        root.title("环境变量管理")
        root.geometry("940x600")
        root.minsize(760, 460)
        root.configure(bg=BG)

        style = ttk.Style()
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure("Treeview", background=BG, fieldbackground=BG, foreground=TEXT,
                        rowheight=28, borderwidth=0, font=(FONT_FAMILY, 9))
        style.configure("Treeview.Heading", background=SOFT, foreground=SUB,
                        font=(FONT_FAMILY, 9), relief="flat", padding=(6, 6))
        style.map("Treeview.Heading", background=[("active", SOFT)])
        style.map("Treeview", background=[("selected", ACCENT_LIGHT)],
                  foreground=[("selected", TEXT)])

        # 顶部
        header = tk.Frame(root, bg=BG, height=64)
        header.pack(side="top", fill="x")
        header.pack_propagate(False)

        tk.Label(header, text="环境变量", bg=BG, fg=TEXT,
                 font=(FONT_FAMILY, 15, "bold")).place(x=20, y=14)
        tk.Label(header, text="管理员" if self.is_admin else "普通用户", bg=BG,
                 fg=OK_GREEN if self.is_admin else SUB,
                 font=(FONT_FAMILY, 9)).place(x=108, y=24)

        self.help_btn = self._button(header, "手动添加教程", self.show_help,
                                     w=132, h=32, bg=BG, fg=TEXT)
        self.help_btn.place(relx=1.0, x=-36, y=17, anchor="ne", width=132, height=32)

        if not self.is_admin:
            link = tk.Label(header, text="以管理员身份重启", bg=BG, fg=ACCENT,
                            font=(FONT_FAMILY, 9, "underline"), cursor="hand2")
            link.place(relx=1.0, x=-184, y=24, anchor="ne")
            link.bind("<Button-1>", lambda e: (relaunch_as_admin(), root.destroy()))

        # 搜索行
        search_row = tk.Frame(root, bg=BG, height=56)
        search_row.pack(side="top", fill="x")
        search_row.pack_propagate(False)

        box = tk.Frame(search_row, bg=LINE, bd=0)
        box.place(x=20, y=4, width=460, height=34)
        inner = tk.Frame(box, bg=BG)
        inner.place(x=1, y=1, width=458, height=32)

        tk.Label(inner, text="⌕", bg=BG, fg=SUB,
                 font=(FONT_FAMILY, 13)).place(x=6, y=-2)
        self.search_entry = tk.Entry(inner, bd=0, relief="flat", bg=BG, fg=MUTED,
                                     font=(FONT_FAMILY, 10), insertbackground=TEXT)
        self.search_entry.place(x=28, y=6, width=420)
        self.search_entry.insert(0, self.PLACEHOLDER)
        self.search_entry.bind("<FocusIn>", self._search_focus_in)
        self.search_entry.bind("<FocusOut>", self._search_focus_out)
        self.search_entry.bind("<KeyRelease>", lambda e: self._reload())
        self.search_entry.bind("<Escape>", lambda e: self._clear_search())

        self.filter_btn = self._button(search_row, "筛选", self.show_filter,
                                       w=78, h=34, bg=BG, fg=TEXT)
        self.filter_btn.place(x=490, y=4, width=78, height=34)

        # 表格
        table = tk.Frame(root, bg=BG)
        table.pack(side="top", fill="both", expand=True, padx=20, pady=(0, 8))

        self.tree = ttk.Treeview(table, columns=("scope", "kind", "name", "value"),
                                 show="headings", selectmode="browse")
        self.tree.heading("scope", text="作用域", anchor="w")
        self.tree.heading("kind", text="类型", anchor="w")
        self.tree.heading("name", text="名称", anchor="w")
        self.tree.heading("value", text="值", anchor="w")
        self.tree.column("scope", width=78, minwidth=70, stretch=False, anchor="w")
        self.tree.column("kind", width=104, minwidth=90, stretch=False, anchor="w")
        self.tree.column("name", width=220, minwidth=140, stretch=False, anchor="w")
        self.tree.column("value", width=420, minwidth=160, stretch=True, anchor="w")

        self.tree.tag_configure("系统内置", background="#FFFFFF")
        self.tree.tag_configure("程序添加", background="#FFFCF5")
        self.tree.tag_configure("用户覆盖", background="#FBFBFD")
        self.tree.tag_configure("用户添加", background="#F6F9FF")

        vsb = ttk.Scrollbar(table, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vsb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")

        self.tree.bind("<Double-1>", lambda e: self.edit_value())
        self.tree.bind("<Button-3>", self._on_right_click)

        # 右键菜单
        self.menu = tk.Menu(root, tearoff=0, font=(FONT_FAMILY, 9))
        self.menu.add_command(label="打开文件所在位置", command=self._open_selected_location)
        self.menu.add_command(label="修改值…", command=self.edit_value)
        self.menu.add_command(label="删除", command=self.delete_value)
        self.menu.add_separator()
        self.menu.add_command(label="↶ 还原上次改动", command=self.undo_last)

        # 底部
        footer = tk.Frame(root, bg=BG, height=68)
        footer.pack(side="bottom", fill="x")
        footer.pack_propagate(False)

        self._button(footer, "＋ 添加", self.add_var, w=112, h=38,
                     bg=ACCENT, fg="#FFFFFF").place(x=20, y=12, width=112, height=38)
        self._button(footer, "修改值", self.edit_value, w=88, h=38,
                     bg=BG, fg=TEXT).place(x=140, y=12, width=88, height=38)
        self._button(footer, "删除", self.delete_value, w=74, h=38,
                     bg=BG, fg=DANGER).place(x=236, y=12, width=74, height=38)
        # 还原上一次改动：改错 Path 时的唯一退路
        self.undo_btn = self._button(footer, "↶ 还原上次", self.undo_last, w=104, h=38,
                                     bg=BG, fg=WARN)
        self.undo_btn.place(x=316, y=12, width=104, height=38)

        self.apply_btn = self._button(footer, "应用", self.do_apply, w=88, h=38,
                                      bg=BG, fg=TEXT)
        self.apply_btn.place(relx=1.0, x=-20, y=12, anchor="ne", width=88, height=38)

        tk.Label(footer, textvariable=self.status_var, bg=BG, fg=SUB,
                 font=(FONT_FAMILY, 9), anchor="w").place(x=432, y=12, width=400, height=24)
        tk.Label(footer, textvariable=self.count_var, bg=BG, fg=MUTED,
                 font=(FONT_FAMILY, 9), anchor="w").place(x=432, y=38)

    def _button(self, parent, text, command, w=88, h=34, bg=BG, fg=TEXT):
        btn = tk.Button(parent, text=text, command=command, bg=bg, fg=fg,
                        activebackground=bg, activeforeground=fg,
                        relief="solid", bd=1, highlightthickness=0,
                        font=(FONT_FAMILY, 9), cursor="hand2")
        btn._size = (w, h)
        return btn

    # ---------- 搜索 ----------

    def _search_focus_in(self, _e):
        if self.search_entry.get() == self.PLACEHOLDER:
            self.search_entry.delete(0, "end")
            self.search_entry.configure(fg=TEXT)

    def _search_focus_out(self, _e):
        if not self.search_entry.get():
            self.search_entry.insert(0, self.PLACEHOLDER)
            self.search_entry.configure(fg=MUTED)

    def _clear_search(self):
        self.search_entry.delete(0, "end")
        self._search_focus_out(None)
        self._reload()

    def keyword_now(self):
        kw = self.search_entry.get().strip()
        return "" if kw == self.PLACEHOLDER else kw

    # ---------- 列表 ----------

    def _reload(self):
        kw = self.keyword_now().lower()
        for iid in self.tree.get_children():
            self.tree.delete(iid)

        count = 0
        for v in read_all():
            if v["scope"] == "系统" and not self.filter_system:
                continue
            if v["scope"] == "用户" and not self.filter_user:
                continue
            if kw:
                hit = False
                if self.match_name and kw in v["name"].lower():
                    hit = True
                if not hit and self.match_value and kw in v["value"].lower():
                    hit = True
                if not hit:
                    continue
            shown = v["value"].replace("\r", " ").replace("\n", " ")
            self.tree.insert("", "end", iid="%s|%s" % (v["scope"], v["name"]),
                             values=(v["scope"], v["kind"], v["name"], shown),
                             tags=(v["kind"],))
            count += 1
        self.count_var.set("共 %d 条" % count)

    def selected(self):
        sel = self.tree.selection()
        if not sel:
            return None
        vals = self.tree.item(sel[0], "values")
        if not vals:
            return None
        scope, _kind, name = vals[0], vals[1], vals[2]
        real = find_one(name, scope)
        if real:
            return real
        return {"name": name, "scope": scope, "kind": vals[1], "value": vals[3]}

    def _on_right_click(self, event):
        iid = self.tree.identify_row(event.y)
        if not iid:
            return
        self.tree.selection_set(iid)
        self.tree.focus(iid)
        try:
            self.menu.tk_popup(event.x_root, event.y_root)
        finally:
            self.menu.grab_release()

    # ---------- 状态 ----------

    def tip(self, text, color=SUB):
        self.status_var.set(text)

    def _mark_dirty(self, message):
        self.dirty = True
        self.apply_btn.configure(text="应用 ●", bg=ACCENT, fg="#FFFFFF",
                                 activebackground=ACCENT)
        self.tip(message)

    def do_apply(self, silent=False):
        broadcast_change()
        sync_process_env()
        self.dirty = False
        self.apply_btn.configure(text="应用", bg=BG, fg=TEXT, activebackground=BG)
        self._reload()
        self.tip("已应用到系统。新打开的程序 / 终端即可读取（已打开的窗口需要重开）。")

    def _update_filter_btn(self):
        if self.filter_user and self.filter_system and self.match_name and self.match_value:
            self.filter_btn.configure(text="筛选", bg=BG, fg=TEXT)
        else:
            self.filter_btn.configure(text="筛选 ●", bg=ACCENT, fg="#FFFFFF")

    # ---------- 筛选弹窗 ----------

    def show_filter(self):
        dlg = tk.Toplevel(self.root)
        dlg.title("筛选")
        dlg.geometry("348x336")
        dlg.resizable(False, False)
        dlg.configure(bg=BG)
        dlg.transient(self.root)
        dlg.grab_set()

        v_user = tk.BooleanVar(value=self.filter_user)
        v_sys = tk.BooleanVar(value=self.filter_system)
        v_name = tk.BooleanVar(value=self.match_name)
        v_value = tk.BooleanVar(value=self.match_value)

        tk.Label(dlg, text="作用域", bg=BG, fg=SUB,
                 font=(FONT_FAMILY, 9)).place(x=24, y=18)
        tk.Label(dlg, text="关键字匹配范围", bg=BG, fg=SUB,
                 font=(FONT_FAMILY, 9)).place(x=24, y=84)
        tk.Label(dlg, text="默认全选＝全搜索。取消勾选可只看某一类变量。", bg=BG, fg=MUTED,
                 font=(FONT_FAMILY, 9)).place(x=24, y=150)

        pairs = [(v_user, "用户变量", 24, 42), (v_sys, "系统变量", 170, 42),
                 (v_name, "变量名（键）", 24, 108), (v_value, "变量值", 170, 108)]
        for var, label, x, y in pairs:
            tk.Checkbutton(dlg, text=label, variable=var, bg=BG, fg=TEXT,
                           activebackground=BG, font=(FONT_FAMILY, 9),
                           cursor="hand2", command=self._apply_filter_state,
                           ).place(x=x, y=y)

        def reset():
            v_user.set(True)
            v_sys.set(True)
            v_name.set(True)
            v_value.set(True)
            self._apply_filter_state()

        self._filter_vars = (v_user, v_sys, v_name, v_value)
        self._apply_filter_state()

        self._button(dlg, "重置", reset, w=84, h=34, bg=BG, fg=TEXT).place(
            x=140, y=208, width=84, height=34)
        ok = self._button(dlg, "确定", dlg.destroy, w=84, h=34, bg=ACCENT, fg="#FFFFFF")
        ok.place(x=232, y=208, width=84, height=34)
        dlg.wait_window()

    def _apply_filter_state(self):
        v_user, v_sys, v_name, v_value = self._filter_vars
        # 至少保留一项，避免「什么都搜不到」的死状态
        if not v_user.get() and not v_sys.get():
            v_user.set(True)
        if not v_name.get() and not v_value.get():
            v_name.set(True)
        self.filter_user = v_user.get()
        self.filter_system = v_sys.get()
        self.match_name = v_name.get()
        self.match_value = v_value.get()
        self._update_filter_btn()
        self._reload()

    # ---------- 添加 / 修改对话框 ----------

    def show_var_dialog(self, title, name="", value="", scope="用户", name_readonly=False):
        dlg = tk.Toplevel(self.root)
        dlg.title(title)
        dlg.geometry("460x500")
        dlg.resizable(False, False)
        dlg.configure(bg=BG)
        dlg.transient(self.root)
        dlg.grab_set()

        result = {"ok": False}

        tk.Label(dlg, text="变量名", bg=BG, fg=SUB,
                 font=(FONT_FAMILY, 9)).place(x=24, y=22)
        name_entry = tk.Entry(dlg, font=(FONT_FAMILY, 10), relief="solid", bd=1,
                              bg=SOFT if name_readonly else BG, fg=TEXT,
                              insertbackground=TEXT)
        name_entry.place(x=24, y=44, width=396, height=26)
        if name_readonly:
            name_entry.insert(0, name)
            name_entry.configure(state="readonly", readonlybackground=SOFT)

        tk.Label(dlg, text="值", bg=BG, fg=SUB,
                 font=(FONT_FAMILY, 9)).place(x=24, y=84)
        # 用多行 Text 而不是单行 Entry：
        # Path 这类值经常几百上千字符，单行框只能横向滚动，根本看不全
        value_wrap = tk.Frame(dlg, bg=LINE, bd=0, highlightthickness=0)
        value_wrap.place(x=24, y=106, width=396, height=150)
        value_entry = tk.Text(
            value_wrap, font=(FONT_FAMILY, 10), relief="flat", bd=0,
            bg=BG, fg=TEXT, insertbackground=TEXT,
            wrap="none", height=8,
            padx=6, pady=4,
        )
        value_sb = tk.Scrollbar(value_wrap, orient="vertical", command=value_entry.yview,
                                width=14, relief="flat", bd=0)
        x_sb = tk.Scrollbar(dlg, orient="horizontal", command=value_entry.xview,
                            width=14, relief="flat", bd=0)
        value_entry.configure(yscrollcommand=value_sb.set, xscrollcommand=x_sb.set)
        value_sb.pack(side="right", fill="y")
        value_entry.pack(side="left", fill="both", expand=True)
        x_sb.place(x=24, y=256, width=396, height=14)

        # Path 这类「分号分隔的列表」，打开时拆成一行一条，读起来清楚得多；
        # 保存时再合回分号。普通值（没有分号）原样显示，不受影响。
        is_list_value = is_semicolon_list(name, value)
        if is_list_value:
            for part in value.split(";"):
                value_entry.insert("end", part + "\n")
            # 去掉最后多出的那个换行
            value_entry.delete("end-2c", "end-1c")
        else:
            value_entry.insert("1.0", value)

        tk.Label(dlg, text="分号分隔的列表会自动换行显示，保存时恢复成一整行" if is_list_value
                 else "", bg=BG, fg=MUTED, font=(FONT_FAMILY, 8)).place(x=24, y=272)

        # 值输入框改成多行后变高了，下面的控件整体下移，避免重叠
        tk.Label(dlg, text="作用域", bg=BG, fg=SUB,
                 font=(FONT_FAMILY, 9)).place(x=24, y=296)

        v_scope = tk.StringVar(value="系统" if scope == "系统" else "用户")
        rb_user = tk.Radiobutton(dlg, text="用户（推荐，无需权限）", variable=v_scope,
                                 value="用户", bg=BG, fg=TEXT, activebackground=BG,
                                 font=(FONT_FAMILY, 9), cursor="hand2")
        rb_user.place(x=24, y=318)
        rb_sys = tk.Radiobutton(dlg, text="系统（所有用户可见）", variable=v_scope,
                                value="系统", bg=BG, fg=TEXT, activebackground=BG,
                                font=(FONT_FAMILY, 9), cursor="hand2")
        rb_sys.place(x=24, y=342)
        if not self.is_admin:
            rb_sys.configure(text="系统（需要管理员权限）", state="disabled", fg=SUB)
        if name_readonly:
            rb_user.configure(state="disabled")
            rb_sys.configure(state="disabled")

        def on_ok():
            n = name_entry.get().strip()
            # Text 控件取值要 1.0 到末尾，并去掉末尾 Tk 自动补的那个换行
            v = value_entry.get("1.0", "end-1c")
            # 列表型值（Path 等）显示时是一行一条，保存时合回分号。
            # 用户如果自己在框里加了空行，这里会一并清掉，避免产生 `;;` 这种空路径。
            if is_list_value:
                parts = [p.strip() for p in v.split("\n")]
                parts = [p for p in parts if p]
                v = ";".join(parts)
            if not n:
                messagebox.showwarning("提示", "变量名不能为空。", parent=dlg)
                name_entry.focus_set()
                return
            if "=" in n:
                messagebox.showwarning("提示", "变量名里不能包含等号（=）。", parent=dlg)
                name_entry.focus_set()
                return
            result.update(ok=True, name=n, value=v, scope=v_scope.get())
            dlg.destroy()

        self._button(dlg, "确定", on_ok, w=96, h=34, bg=ACCENT, fg="#FFFFFF").place(
            x=216, y=410, width=96, height=34)
        self._button(dlg, "取消", dlg.destroy, w=96, h=34, bg=BG, fg=TEXT).place(
            x=324, y=410, width=96, height=34)
        dlg.bind("<Return>", lambda e: on_ok())
        dlg.bind("<Escape>", lambda e: dlg.destroy())

        value_entry.focus_set()
        dlg.wait_window()
        return result if result["ok"] else None

    # ---------- 二次确认（系统级） ----------

    def confirm_system_write(self, action, name, value="", extra=""):
        if action == "删除":
            msg = ("即将删除【系统级】变量「%s」\n\n"
                   "作用域：系统（对本机所有用户生效）\n\n"
                   "删除系统级变量可能影响其他用户、系统服务或已安装程序的运行。确定要继续吗？" % name)
        else:
            shown = value if len(value) <= 200 else value[:200] + "…"
            msg = ("即将%s【系统级】变量「%s」\n\n"
                   "作用域：系统（对本机所有用户生效）\n新值：%s\n\n"
                   "系统级变量一旦改错，可能影响其他用户、系统服务或已安装程序的运行。确定要继续吗？"
                   % (action, name, shown))
        if extra:
            msg += "\n\n" + extra
        return messagebox.askyesno("二次确认 · 系统级变量", msg, icon="warning",
                                   parent=self.root)

    # ---------- 增删改 ----------

    def _check_value_sane(self, name, value):
        """写入前最后一道闸。返回 False 表示已拦下、不要继续写。"""
        ok, hint = check_path_value_sane(name, value)
        if not ok:
            messagebox.showwarning("已拦截", hint, parent=self.root)
            return False
        if hint:
            # Path 缺系统目录：默认拦下，用户坚持才放行
            return messagebox.askyesno(
                "Path 缺少系统目录", hint + "\n\n仍要写入吗？",
                icon="warning", parent=self.root)
        return True

    def undo_last(self):
        rows = load_backup_history()
        if not rows:
            self.tip("没有可还原的记录（还没改过任何变量）。")
            return
        last = rows[0]
        if last.get("existed"):
            what = "把 %s 变量「%s」恢复成原来的值：\n\n%s" % (
                last.get("scope", ""), last.get("name", ""), last.get("value", ""))
        else:
            what = "删除 %s 变量「%s」（这次改动前它本来不存在）" % (
                last.get("scope", ""), last.get("name", ""))
        msg = ("将要还原 [%s] 的那次改动（%s）：\n\n%s\n\n继续吗？"
               % (last.get("time", ""), last.get("action", ""), what))
        if not messagebox.askyesno("还原上次改动", msg, icon="question", parent=self.root):
            return
        try:
            info = undo_last_change()
        except Exception as exc:
            messagebox.showerror("还原失败", str(exc), parent=self.root)
            return
        self._reload()
        self._mark_dirty("已还原：%s —— 点【应用】让它生效" % info)

    def add_var(self):
        r = self.show_var_dialog("添加环境变量")
        if not r:
            return
        if not self._check_value_sane(r["name"], r["value"]):
            return
        exist = find_one(r["name"], r["scope"])
        if exist:
            if r["name"].lower() == "path":
                msg = ("「Path」已存在。直接覆盖会丢失原有的所有路径条目！\n\n"
                       "确定要覆盖整个 Path 吗？\n\n"
                       "（覆盖前的原值已自动备份，可用【还原上次】撤回）")
            else:
                msg = ("变量「%s」已存在（%s级，当前值：%s）。\n\n要用新值覆盖吗？"
                       % (r["name"], r["scope"], exist["value"]))
            if not messagebox.askyesno("已存在", msg, icon="warning", parent=self.root):
                return
        if r["scope"] == "系统":
            if not self.confirm_system_write("写入", r["name"], r["value"]):
                return
        try:
            write_var(r["name"], r["value"], r["scope"])
        except Exception as exc:
            messagebox.showerror("写入失败", str(exc), parent=self.root)
            return
        self._reload()
        self._mark_dirty("已写入 %s变量 %s —— 点【应用】让它生效" % (r["scope"], r["name"]))

    def edit_value(self):
        sel = self.selected()
        if not sel:
            self.tip("请先在列表里选中一行。")
            return
        if sel["scope"] == "系统" and not self.is_admin:
            messagebox.showinfo("需要权限", "修改系统变量需要管理员权限。\n请点右上角「以管理员身份重启」。",
                                parent=self.root)
            return
        r = self.show_var_dialog("修改变量值", name=sel["name"], value=sel["value"],
                                 scope=sel["scope"], name_readonly=True)
        if not r:
            return
        if not self._check_value_sane(r["name"], r["value"]):
            return
        if r["scope"] == "系统":
            extra = ""
            if sel["kind"] == "系统内置":
                extra = "注意：这是 Windows 内置变量，改错可能导致系统或程序无法正常运行。"
            if not self.confirm_system_write("覆盖", r["name"], r["value"], extra):
                return
        try:
            write_var(r["name"], r["value"], r["scope"])
        except Exception as exc:
            messagebox.showerror("修改失败", str(exc), parent=self.root)
            return
        self._reload()
        self._mark_dirty("已更新 %s —— 点【应用】让它生效" % r["name"])

    def delete_value(self):
        sel = self.selected()
        if not sel:
            self.tip("请先在列表里选中一行。")
            return
        if sel["scope"] == "系统" and not self.is_admin:
            messagebox.showinfo("需要权限", "删除系统变量需要管理员权限。\n请点右上角「以管理员身份重启」。",
                                parent=self.root)
            return

        if sel["kind"] == "系统内置":
            msg = ("「%s」是 Windows 内置的系统变量，删除后可能造成系统或程序无法正常运行"
                   "（例如 Path 被删会导致大部分命令失效）。\n\n确定要删除吗？" % sel["name"])
            if not messagebox.askyesno("高风险操作", msg, icon="warning", parent=self.root):
                return
            again = messagebox.askyesno(
                "最后确认", "再确认一次：真的要删除系统内置变量「%s」吗？" % sel["name"],
                icon="warning", parent=self.root)
            if not again:
                return
        else:
            msg = "确定删除 %s变量「%s」吗？\n\n当前值：%s" % (sel["scope"], sel["name"], sel["value"])
            if not messagebox.askyesno("确认删除", msg, parent=self.root):
                return
            if sel["scope"] == "系统":
                if not self.confirm_system_write("删除", sel["name"]):
                    return

        try:
            delete_var(sel["name"], sel["scope"])
        except Exception as exc:
            messagebox.showerror("删除失败", str(exc), parent=self.root)
            return
        self._reload()
        self._mark_dirty("已删除 %s —— 点【应用】让它生效" % sel["name"])

    def _open_selected_location(self):
        sel = self.selected()
        if not sel:
            self.tip("请先在列表里选中一行。")
            return
        open_location(sel["value"])

    # ---------- 教程 ----------

    def show_help(self):
        dlg = tk.Toplevel(self.root)
        dlg.title("手动添加环境变量（备用方法）")
        dlg.geometry("620x580")
        dlg.configure(bg=BG)
        dlg.transient(self.root)
        dlg.grab_set()

        txt = tk.Text(dlg, wrap="word", bd=1, relief="solid", bg=BG, fg=TEXT,
                      font=(FONT_FAMILY, 9), padx=10, pady=8)
        txt.pack(side="top", fill="both", expand=True, padx=12, pady=(12, 6))
        txt.insert("1.0", HELP_TEXT)
        txt.configure(state="disabled")

        bar = tk.Frame(dlg, bg=BG, height=60)
        bar.pack(side="bottom", fill="x")
        bar.pack_propagate(False)

        def open_settings():
            try:
                subprocess.Popen(["rundll32.exe", "sysdm.cpl,EditEnvironmentVariables"])
            except Exception:
                messagebox.showinfo(
                    "提示",
                    "打不开系统设置，请按 Win + R 手动输入：\nrundll32 sysdm.cpl,EditEnvironmentVariables",
                    parent=dlg)

        self._button(bar, "直接打开系统环境变量设置", open_settings,
                     w=196, h=34, bg=ACCENT, fg="#FFFFFF").place(x=16, y=12, width=196, height=34)
        self._button(bar, "关闭", dlg.destroy, w=88, h=34, bg=BG, fg=TEXT).place(
            relx=1.0, x=-24, y=12, anchor="ne", width=88, height=34)
        dlg.wait_window()


def main():
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass

    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
