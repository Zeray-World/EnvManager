# -*- coding: utf-8 -*-
"""一键修复并隔离自检 EnvManager 的 4 个问题：

17【高】主历史文件只读（只写进镜像）时，load_backup_history 仍读主文件旧历史导致撤销错操作。
18【高】撤销新增变量时删除抛 PermissionError 被当成“变量不存在”吞掉，提示成功并丢弃记录。
25【高】普通变量含分号（如 A;;B 或带空格）被当成列表拆分、strip、滤空再拼回，原样确认也被改。
26【高】历史未记录 REG_SZ / REG_EXPAND_SZ 类型，撤销（及编辑含 %...% 的 REG_SZ）改成可展开类型。

用法：python 一键修复.py
幂等：已修复的文件自动跳过补丁直接自检。全程使用临时目录、假注册表和内存测试，不读写真实注册表或真实环境变量。
"""

import builtins
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from unittest import mock

BASE = os.path.dirname(os.path.abspath(__file__))
PY_REL = os.path.join("py版", "env_manager.py")
PS_REL = os.path.join("bat版", "env-manager.ps1")

PY_REPLACEMENTS = [
    (
        '''def load_backup_history():
    """读历史（新的在前）。文件坏了就当空历史，不阻塞主流程。"""
    for p in (BACKUP_FILE, BACKUP_MIRROR):
        try:
            with open(p, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, list):
                return data
        except (OSError, ValueError):
            continue
    return []''',
        '''def load_backup_history():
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
    return best[2] if best is not None else []''',
    ),
    (
        '''def save_var_backup(name, scope, action):
    """记录一条修改前快照。existed=False 表示原本不存在（还原时应删掉）。"""
    old = read_raw_value(name, scope)
    entry = {
        "time": time.strftime("%Y-%m-%d %H:%M:%S"),
        "name": name,
        "scope": scope,
        "action": action,
        "existed": old is not None,
        "value": old if old is not None else "",
    }
    rows = load_backup_history()
    rows.insert(0, entry)
    _save_backup_history(rows)
    return entry


def undo_last_change():
    """还原最近一次改动。返回说明文本；没有记录时返回 None。"""
    rows = load_backup_history()
    if not rows:
        return None
    last, rest = rows[0], rows[1:]
    if last.get("existed"):
        write_var(last["name"], last.get("value", ""), last["scope"], skip_backup=True)
    else:
        try:
            delete_var(last["name"], last["scope"], skip_backup=True)
        except OSError:
            pass      # 本来就不存在，删失败无所谓
    _save_backup_history(rest)''',
        '''def read_raw_type(name, scope):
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
    _save_backup_history(rest)''',
    ),
    (
        '''def write_var(name, value, scope, skip_backup=False):
    root = scope_root(scope)
    sub = scope_sub(scope)

    # 先备份原始值；备份失败直接抛，绝不带着「没有备份」继续写
    if not skip_backup:
        save_var_backup(name, scope, "set")

    # 保留原有的可展开类型，避免 Path 里 %SystemRoot% 被写成死路径
    kind = winreg.REG_SZ
    try:
        rk = winreg.OpenKey(root, sub, 0, winreg.KEY_READ)
        try:
            _, old_type = winreg.QueryValueEx(rk, name)
            if old_type == winreg.REG_EXPAND_SZ:
                kind = winreg.REG_EXPAND_SZ
        except OSError:
            pass
        winreg.CloseKey(rk)
    except OSError:
        pass
    if kind != winreg.REG_EXPAND_SZ and re.search(r"%[^%]+%", value):
        kind = winreg.REG_EXPAND_SZ

    key = winreg.OpenKey(root, sub, 0, winreg.KEY_SET_VALUE)''',
        '''def write_var(name, value, scope, skip_backup=False, value_type=None):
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

    key = winreg.OpenKey(root, sub, 0, winreg.KEY_SET_VALUE)''',
    ),
    (
        '''def expand(value):
    return os.path.expandvars(value)''',
        '''def expand(value):
    return os.path.expandvars(value)


def is_semicolon_list(name, value):
    """是否按分号列表拆成多行编辑：仅限 Path 路径列表，普通变量里的分号属于内容本身。"""
    return (name or "").strip().lower() == "path" and ";" in value and "\\n" not in value''',
    ),
    (
        '        is_list_value = (";" in value) and ("\\n" not in value)',
        '        is_list_value = is_semicolon_list(name, value)',
    ),
]

PS_REPLACEMENTS = [
    (
        """    $old = Get-OneVar -Name $Name -Scope $Scope
    $entry = [pscustomobject]@{
        time    = (Get-Date).ToString('yyyy-MM-dd HH:mm:ss')
        name    = $Name
        scope   = $Scope
        action  = $Action
        existed = [bool]$old
        value   = if ($old) { [string]$old.Value } else { '' }
    }""",
        """    $old = Get-OneVar -Name $Name -Scope $Scope
    $oldKind = if ($null -ne $old) { Get-VarValueKind -Name $Name -Scope $Scope } else { $null }
    $entry = [pscustomobject]@{
        time    = (Get-Date).ToString('yyyy-MM-dd HH:mm:ss')
        name    = $Name
        scope   = $Scope
        action  = $Action
        existed = [bool]$old
        value   = if ($old) { [string]$old.Value } else { '' }
        type    = $oldKind
    }""",
    ),
    (
        """    if ($last.existed) {
        Write-EnvVar -Name $last.name -Value $last.value -Scope $last.scope
    } else {
        Remove-EnvVar -Name $last.name -Scope $last.scope
    }""",
        """    if ($last.existed) {
        $vType = $null
        if ($last.PSObject.Properties['type']) { $vType = $last.type }
        Write-EnvVar -Name $last.name -Value $last.value -Scope $last.scope -SkipBackup -ValueType $vType
    } else {
        Remove-EnvVar -Name $last.name -Scope $last.scope -SkipBackup
    }""",
    ),
    (
        """function Write-EnvVar {
    param([string]$Name, [string]$Value, [string]$Scope, [switch]$SkipBackup)

    if ($Scope -eq '系统' -and -not $Script:IsAdmin) {
        throw '修改系统变量需要管理员权限，请点右上角“以管理员身份重启”。'
    }
    # 先备份原始值（失败就抛，绝不带着「没有备份」继续写）
    if (-not $SkipBackup) { Save-VarBackup -Name $Name -Scope $Scope -Action 'set' }

    $key = (Get-ScopeRoot $Scope).OpenSubKey((Get-ScopeSub $Scope), $true)
    if (-not $key) { throw '无法打开注册表项（可能缺少权限）。' }
    try {
        $kind = [Microsoft.Win32.RegistryValueKind]::String
        $oldKind = $null
        try { $oldKind = $key.GetValueKind($Name) } catch { }
        if ($oldKind -eq [Microsoft.Win32.RegistryValueKind]::ExpandString) {
            $kind = [Microsoft.Win32.RegistryValueKind]::ExpandString
        } elseif ($Value -match '%[^%]+%') {
            $kind = [Microsoft.Win32.RegistryValueKind]::ExpandString
        }
        $key.SetValue($Name, $Value, $kind)
    } finally { $key.Close() }
}""",
        """function Get-VarValueKind {
    <#  读变量原有的注册表类型编号（String=1 / ExpandString=2），读不到返回 $null。 #>
    param([string]$Name, [string]$Scope)
    try {
        $key = (Get-ScopeRoot $Scope).OpenSubKey((Get-ScopeSub $Scope), $false)
        if (-not $key) { return $null }
        try { return [int]$key.GetValueKind($Name) } catch { return $null } finally { $key.Close() }
    } catch { return $null }
}

function Write-EnvVar {
    param([string]$Name, [string]$Value, [string]$Scope, [switch]$SkipBackup, $ValueType = $null)

    if ($Scope -eq '系统' -and -not $Script:IsAdmin) {
        throw '修改系统变量需要管理员权限，请点右上角“以管理员身份重启”。'
    }
    # 先备份原始值（失败就抛，绝不带着「没有备份」继续写）
    if (-not $SkipBackup) { Save-VarBackup -Name $Name -Scope $Scope -Action 'set' }

    $key = (Get-ScopeRoot $Scope).OpenSubKey((Get-ScopeSub $Scope), $true)
    if (-not $key) { throw '无法打开注册表项（可能缺少权限）。' }
    try {
        $kind = $null
        if ($null -ne $ValueType -and "$ValueType" -ne '') {
            $vt = 0
            if ([int]::TryParse([string]$ValueType, [ref]$vt) -and ($vt -eq 1 -or $vt -eq 2)) {
                $kind = [Microsoft.Win32.RegistryValueKind]$vt
            }
        }
        if ($null -eq $kind) {
            # 已存在的值保留原有 String / ExpandString 类型；只有新值且含 %...% 才用 ExpandString
            try {
                $oldKind = $key.GetValueKind($Name)
                if ($oldKind -eq [Microsoft.Win32.RegistryValueKind]::String -or
                    $oldKind -eq [Microsoft.Win32.RegistryValueKind]::ExpandString) {
                    $kind = $oldKind
                }
            } catch { }
        }
        if ($null -eq $kind) {
            if ($Value -match '%[^%]+%') { $kind = [Microsoft.Win32.RegistryValueKind]::ExpandString }
            else { $kind = [Microsoft.Win32.RegistryValueKind]::String }
        }
        $key.SetValue($Name, $Value, $kind)
    } finally { $key.Close() }
}""",
    ),
    (
        """    $Script:DlgIsList = ($ValueValue -like '*;*') -and ($ValueValue -notlike "*`n*")""",
        """    # 只有 Path 路径列表才按分号拆行；普通变量含分号（如 A;;B、带空格）原样显示原样保存
    $Script:DlgIsList = ($NameValue -ieq 'Path') -and ($ValueValue -like '*;*') -and ($ValueValue -notlike "*`n*")""",
    ),
]


def _patch_file(rel_path, replacements, markers, keep_bom_crlf=False):
    path = os.path.join(BASE, rel_path)
    raw = open(path, "rb").read()
    has_bom = raw.startswith(b"\xef\xbb\xbf")
    crlf = b"\r\n" in raw
    text = raw.decode("utf-8-sig" if has_bom else "utf-8").replace("\r\n", "\n")
    if all(mk in text for mk in markers):
        print("[跳过] %s 已包含修复" % rel_path)
        return
    for old, new in replacements:
        old_n = old.replace("\r\n", "\n")
        new_n = new.replace("\r\n", "\n")
        if new_n in text and old_n not in text:
            continue
        if text.count(old_n) != 1:
            raise RuntimeError("%s 预期代码片段匹配数不是 1（实际 %d），未写入任何修改：\n%s"
                               % (rel_path, text.count(old_n), old_n[:90]))
        text = text.replace(old_n, new_n)
    out = text.replace("\n", "\r\n") if (crlf or keep_bom_crlf) else text
    data = out.encode("utf-8")
    if has_bom or keep_bom_crlf:
        data = b"\xef\xbb\xbf" + data
    with open(path, "wb") as f:
        f.write(data)
    print("[已修补] %s" % rel_path)


def apply_patches():
    _patch_file(PY_REL, PY_REPLACEMENTS, ["def is_semicolon_list(name, value):"])
    _patch_file(PS_REL, PS_REPLACEMENTS, ["function Get-VarValueKind {"], keep_bom_crlf=True)


class _FakeKey:
    def __init__(self, scope):
        self.scope = scope


class _FakeWinreg:
    HKEY_CURRENT_USER = 1
    HKEY_LOCAL_MACHINE = 2
    KEY_READ = 0x20019
    KEY_SET_VALUE = 0x20006
    REG_SZ = 1
    REG_EXPAND_SZ = 2

    def __init__(self):
        self.data = {}
        self.deny_set = False

    def OpenKey(self, root, sub, res, access):
        scope = "系统" if root == self.HKEY_LOCAL_MACHINE else "用户"
        if access == self.KEY_SET_VALUE and self.deny_set:
            e = PermissionError(13, "Access is denied")
            e.winerror = 5
            raise e
        return _FakeKey(scope)

    def QueryValueEx(self, k, name):
        key = (k.scope, name)
        if key not in self.data:
            e = FileNotFoundError(2, "not found")
            e.winerror = 2
            raise e
        return self.data[key]

    def SetValueEx(self, k, name, r, typ, val):
        self.data[(k.scope, name)] = (val, typ)

    def DeleteValue(self, k, name):
        if self.deny_set:
            e = PermissionError(13, "Access is denied")
            e.winerror = 5
            raise e
        self.data.pop((k.scope, name), None)

    def CloseKey(self, k):
        pass


def _selftest_python():
    path = os.path.join(BASE, PY_REL)
    spec = importlib.util.spec_from_file_location("envmgr_fix_selftest", path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)

    with tempfile.TemporaryDirectory(prefix="envmgr_py_selftest_") as td:
        m.BACKUP_FILE = os.path.join(td, "main.json")
        m.BACKUP_MIRROR = os.path.join(td, "mirror.json")
        fake_w = _FakeWinreg()

        # 17：主文件写失败（只读），镜像写成功，读取必须取最新记录
        old_rec = {"time": "2026-01-01 00:00:01", "name": "X", "scope": "用户",
                   "action": "set", "existed": True, "value": "OLD0", "type": 1}
        with open(m.BACKUP_FILE, "w", encoding="utf-8") as f:
            json.dump([old_rec], f)
        real_open = builtins.open

        def guarded_open(p, mode="r", *a, **kw):
            if os.path.abspath(str(p)) == os.path.abspath(m.BACKUP_FILE) and "w" in mode:
                raise PermissionError(13, "main is read-only")
            return real_open(p, mode, *a, **kw)

        fake_w.data[("用户", "X")] = ("OLD", 1)
        with mock.patch("builtins.open", side_effect=guarded_open), mock.patch.object(m, "winreg", fake_w):
            m.write_var("X", "NEW", "用户")
            hist = m.load_backup_history()
            assert hist[0]["value"] == "OLD" and len(hist) == 2, "17 未读到镜像最新历史: %r" % hist
            m.undo_last_change()
            assert fake_w.data[("用户", "X")][0] == "OLD"
            assert m.load_backup_history()[0]["value"] == "OLD0"
        print("[自检通过] 17 主备份只读时读取镜像最新历史，撤销作用于最新记录")

        # 18：删除权限不足 -> 抛异常且保留记录；值不存在 -> 正常清理记录
        rec = {"time": "t", "name": "NEW", "scope": "系统", "action": "set",
               "existed": False, "value": "", "type": 1}
        with open(m.BACKUP_FILE, "w", encoding="utf-8") as f:
            json.dump([rec], f)
        os.utime(m.BACKUP_FILE, (time.time() + 5, time.time() + 5))
        fake_w.data[("系统", "NEW")] = ("x", 1)
        fake_w.deny_set = True
        with mock.patch.object(m, "winreg", fake_w):
            try:
                m.undo_last_change()
                raise AssertionError("18 权限不足未抛错")
            except PermissionError:
                pass
            assert len(m.load_backup_history()) == 1
            fake_w.deny_set = False
            m.undo_last_change()
            assert ("系统", "NEW") not in fake_w.data and m.load_backup_history() == []
        print("[自检通过] 18 无权限删除时抛错保留记录，不再误报已删掉")

        # 26：REG_SZ 含字面量 %TEMP% 编辑与删除后撤销都保持 REG_SZ
        fake_w.data.clear()
        m.BACKUP_FILE = os.path.join(td, "b26.json")
        m.BACKUP_MIRROR = os.path.join(td, "m26.json")
        fake_w.data[("用户", "LIT")] = ("%TEMP%", 1)
        with mock.patch.object(m, "winreg", fake_w):
            m.write_var("LIT", "%TEMP%", "用户")
            assert fake_w.data[("用户", "LIT")][1] == 1
            m.delete_var("LIT", "用户")
            m.undo_last_change()
            assert fake_w.data[("用户", "LIT")] == ("%TEMP%", 1)
            fake_w.data[("用户", "EXP")] = ("%USERPROFILE%\\t", 2)
            m.write_var("EXP", "plain", "用户")
            m.undo_last_change()
            assert fake_w.data[("用户", "EXP")] == ("%USERPROFILE%\\t", 2)
        print("[自检通过] 26 撤销与编辑均保持原有 REG_SZ / REG_EXPAND_SZ 类型")

        # 25：普通变量含分号不判为列表，Path 仍判为列表
        assert m.is_semicolon_list("MYFMT", "A;;B") is False
        assert m.is_semicolon_list("MYFMT", " A ; B ") is False
        assert m.is_semicolon_list("Path", r"C:\a;C:\b") is True
        print("[自检通过] 25 Python 普通含分号变量不再按列表处理")


PS_SELFTEST = r"""
Add-Type -AssemblyName System.Windows.Forms
$ErrorActionPreference = 'Stop'
$path = $env:ENVPS_TEST_TARGET
$tokens = $null; $errors = $null
$ast = [System.Management.Automation.Language.Parser]::ParseFile($path, [ref]$tokens, [ref]$errors)
if ($errors.Count -gt 0) { throw ("PS parse errors: " + (($errors | ForEach-Object Message) -join '; ')) }

$fnNames = @('Get-VarBackupList', 'Save-VarBackup', 'Undo-LastVarChange', 'Get-VarValueKind', 'Write-EnvVar', 'Remove-EnvVar')
foreach ($fn in $ast.FindAll({ param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] -and ($fnNames -contains $n.Name) }, $false)) {
    Invoke-Expression $fn.Extent.Text
}

$Script:RegMachineSub = 'SYSTEM\CurrentControlSet\Control\Session Manager\Environment'
$Script:RegUserSub = 'Environment'
$Script:BackupKeep = 200
$Script:IsAdmin = $true
$td = Join-Path $env:TEMP ("envmgr_ps_selftest_" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $td | Out-Null
try {
    $Script:BackupDir = Join-Path $td 'backup'
    $Script:BackupFile = Join-Path $Script:BackupDir 'env-history.json'
    $script:Store = @{}
    $script:CurRootScope = ''

    function New-FakeKey($scope) {
        $k = New-Object PSObject
        $k | Add-Member -MemberType NoteProperty -Name _scope -Value $scope
        $k | Add-Member -MemberType ScriptMethod -Name GetValue -Value {
            param($n, $def, $opt)
            $key = "$($this._scope)|$n"
            if ($script:Store.ContainsKey($key)) { return $script:Store[$key].Value }
            return $def
        }
        $k | Add-Member -MemberType ScriptMethod -Name GetValueKind -Value {
            param($n)
            $key = "$($this._scope)|$n"
            if (-not $script:Store.ContainsKey($key)) { throw [System.IO.IOException]::new("not found") }
            return $script:Store[$key].Kind
        }
        $k | Add-Member -MemberType ScriptMethod -Name SetValue -Value {
            param($n, $v, $kind)
            $script:Store["$($this._scope)|$n"] = @{ Value = $v; Kind = $kind }
        }
        $k | Add-Member -MemberType ScriptMethod -Name DeleteValue -Value {
            param($n, $throwOnMissing)
            $script:Store.Remove("$($this._scope)|$n")
        }
        $k | Add-Member -MemberType ScriptMethod -Name Close -Value { }
        return $k
    }
    $script:FakeRoot = New-Object PSObject
    $script:FakeRoot | Add-Member -MemberType ScriptMethod -Name OpenSubKey -Value {
        param($sub, $writable)
        return (New-FakeKey $script:CurRootScope)
    }
    function Get-ScopeRoot { param($Scope) $script:CurRootScope = $Scope; return $script:FakeRoot }
    function Get-ScopeSub { param($Scope) if ($Scope -eq '系统') { return $Script:RegMachineSub } else { return $Script:RegUserSub } }
    function Get-VarKind { param($Name, $Scope) return '用户添加' }
    function Get-OneVar {
        param($Name, $Scope)
        $k = "$Scope|$Name"
        if ($script:Store.ContainsKey($k)) { return [pscustomobject]@{ Value = $script:Store[$k].Value } }
        return $null
    }
    function Send-EnvChanged { }

    $szKind = [Microsoft.Win32.RegistryValueKind]::String
    $exKind = [Microsoft.Win32.RegistryValueKind]::ExpandString
    $script:Store['用户|MYVAR'] = @{ Value = '%TEMP%'; Kind = $szKind }
    Write-EnvVar -Name 'MYVAR' -Value '%TEMP%' -Scope '用户'
    if ($script:Store['用户|MYVAR'].Kind -ne $szKind) { throw "26 PS edit turned REG_SZ into ExpandString" }

    Save-VarBackup -Name 'MYVAR' -Scope '用户' -Action 'delete'
    $script:Store.Remove('用户|MYVAR')
    [void](Undo-LastVarChange)
    if ($script:Store['用户|MYVAR'].Kind -ne $szKind -or $script:Store['用户|MYVAR'].Value -ne '%TEMP%') {
        throw "26 PS undo REG_SZ failed"
    }
    $script:Store['用户|EXP'] = @{ Value = '%TEMP%\sub'; Kind = $exKind }
    Save-VarBackup -Name 'EXP' -Scope '用户' -Action 'delete'
    $script:Store.Remove('用户|EXP')
    [void](Undo-LastVarChange)
    if ($script:Store['用户|EXP'].Kind -ne $exKind) { throw "26 PS ExpandString undo lost type" }

    $dlgAssign = $ast.FindAll({ param($n) $n -is [System.Management.Automation.Language.AssignmentStatementAst] -and $n.Left.Extent.Text -eq '$Script:DlgIsList' }, $true) | Select-Object -First 1
    $dlgText = $dlgAssign.Extent.Text.Replace('$Script:DlgIsList', '$DlgIsList') + '; return $DlgIsList'
    function Get-DlgIsList($NameValue, $ValueValue) { & ([scriptblock]::Create($dlgText)) }
    if ((Get-DlgIsList 'MYFMT' 'A;;B') -ne $false) { throw "25 PS MYFMT still treated as list" }
    if ((Get-DlgIsList 'Path' 'C:\a;C:\b') -ne $true) { throw "25 PS Path not treated as list" }

    $clickAst = $ast.FindAll({ param($n) $n -is [System.Management.Automation.Language.InvokeMemberExpressionAst] -and $n.Member.Extent.Text -eq 'Add_Click' -and $n.Expression.Extent.Text -eq '$btnOk' }, $true) | Select-Object -First 1
    $sb = $clickAst.Arguments[0].ScriptBlock.GetScriptBlock()
    $script:DlgName = New-Object PSObject
    $script:DlgName | Add-Member NoteProperty Text 'MYFMT'
    $script:DlgName | Add-Member ScriptMethod Focus {}
    $script:DlgValue = New-Object PSObject
    $script:DlgValue | Add-Member NoteProperty Text 'A;;B'
    $script:DlgSys = [pscustomobject]@{ Checked = $false }
    $script:DlgForm = New-Object System.Windows.Forms.Form
    $script:DlgResult = $null
    $script:DlgIsList = (Get-DlgIsList 'MYFMT' 'A;;B')
    & $sb
    if ($null -eq $script:DlgResult -or $script:DlgResult.Value -cne 'A;;B') { throw "25 PS click handler changed A;;B" }
    $script:DlgIsList = (Get-DlgIsList 'MYFMT' ' A ; B ')
    $script:DlgValue.Text = ' A ; B '
    & $sb
    if ($script:DlgResult.Value -cne ' A ; B ') { throw "25 PS click handler stripped spaces" }
    $script:DlgForm.Dispose()
    Write-Output 'PS_OK'
}
finally {
    Remove-Item -LiteralPath $td -Recurse -Force -ErrorAction SilentlyContinue
}
"""


def _selftest_ps1():
    ps_exe = shutil.which("powershell") or shutil.which("powershell.exe")
    if not ps_exe:
        raise RuntimeError("找不到 powershell.exe，无法自检 PowerShell 版")
    with tempfile.TemporaryDirectory(prefix="envmgr_ps_runner_") as td:
        runner = os.path.join(td, "selftest.ps1")
        with open(runner, "wb") as f:
            f.write(b"\xef\xbb\xbf" + PS_SELFTEST.replace("\n", "\r\n").encode("utf-8"))
        env = os.environ.copy()
        env["ENVPS_TEST_TARGET"] = os.path.join(BASE, PS_REL)
        r = subprocess.run(
            [ps_exe, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", runner],
            capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, timeout=120,
        )
    if r.returncode != 0 or "PS_OK" not in (r.stdout or ""):
        raise RuntimeError("PS1 隔离自检失败：\n%s\n%s" % (r.stdout, r.stderr))
    print("[自检通过] 26/25 PowerShell 版语法、类型恢复与分号原样保存")


def main():
    apply_patches()
    _selftest_python()
    _selftest_ps1()
    print("\n全部修复与隔离自检已完成（未触碰真实注册表与真实环境变量）。")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:  # noqa: BLE001
        print("\n修复或自检失败: %s" % e)
        sys.exit(1)
