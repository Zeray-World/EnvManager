#Requires -Version 5.1
<#
============================================================
  环境变量管理  env-manager
  · 搜索：输入关键字即时过滤（匹配变量名 / 变量值）
  · 添加：填写 名称 + 值 → 确定 → 应用
  · 修改 / 删除：选中一行即可操作
  · 系统变量与用户变量分列显示，避免误改误删
============================================================
#>

$ErrorActionPreference = 'Stop'

Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing

try {
    Add-Type -Namespace EnvMgr -Name Dpi -MemberDefinition '[System.Runtime.InteropServices.DllImport("user32.dll")] public static extern bool SetProcessDPIAware();'
    [void][EnvMgr.Dpi]::SetProcessDPIAware()
} catch { }

try {
    if (-not ('EnvMgr.Native' -as [type])) {
        Add-Type -Namespace EnvMgr -Name Native -MemberDefinition @'
[System.Runtime.InteropServices.DllImport("user32.dll", SetLastError = true, CharSet = System.Runtime.InteropServices.CharSet.Auto)]
public static extern System.IntPtr SendMessageTimeout(System.IntPtr hWnd, uint Msg, System.UIntPtr wParam, string lParam, uint fuFlags, uint uTimeout, out System.UIntPtr lpdwResult);

[System.Runtime.InteropServices.DllImport("user32.dll", CharSet = System.Runtime.InteropServices.CharSet.Unicode)]
public static extern System.IntPtr SendMessage(System.IntPtr hWnd, int msg, System.IntPtr wParam, string lParam);
'@
    }
} catch { }

[System.Windows.Forms.Application]::EnableVisualStyles()

# ---------------- 常量 ----------------

$Script:RegMachineSub = 'SYSTEM\CurrentControlSet\Control\Session Manager\Environment'
$Script:RegUserSub = 'Environment'

# ---------------- 备份 / 还原 ----------------
# 写环境变量（尤其 Path）出错就是「系统命令全失效」级别的事故，
# 所以每次真正写注册表之前，先把「这个变量原来的值」记成一条可读的 JSON。
# 备份只记单条变量的原值，不导出整个注册表项，避免备份目录爆炸。
$Script:BackupDir = Join-Path $PSScriptRoot 'backup'
$Script:BackupFile = Join-Path $Script:BackupDir 'env-history.json'
$Script:BackupKeep = 200      # 最多留多少条历史

function Get-VarBackupList {
    try {
        if (-not (Test-Path -LiteralPath $Script:BackupFile)) { return @() }
        $txt = Get-Content -LiteralPath $Script:BackupFile -Raw -Encoding UTF8
        if ([string]::IsNullOrWhiteSpace($txt)) { return @() }
        $data = $txt | ConvertFrom-Json
        if ($null -eq $data) { return @() }
        return @($data)
    } catch { return @() }
}

function Save-VarBackup {
    <#  记录一条「修改前」的快照。
        Existed=$false 表示这个变量原本不存在（还原时应删掉）。 #>
    param([string]$Name, [string]$Scope, [string]$Action)

    $old = Get-OneVar -Name $Name -Scope $Scope
    $oldKind = if ($null -ne $old) { Get-VarValueKind -Name $Name -Scope $Scope } else { $null }
    $entry = [pscustomobject]@{
        time    = (Get-Date).ToString('yyyy-MM-dd HH:mm:ss')
        name    = $Name
        scope   = $Scope
        action  = $Action
        existed = [bool]$old
        value   = if ($old) { [string]$old.Value } else { '' }
        type    = $oldKind
    }

    $list = @(Get-VarBackupList)
    $list = @($entry) + $list
    if ($list.Count -gt $Script:BackupKeep) {
        $list = $list[0..($Script:BackupKeep - 1)]
    }
    try {
        if (-not (Test-Path -LiteralPath $Script:BackupDir)) {
            New-Item -ItemType Directory -Force -Path $Script:BackupDir | Out-Null
        }
        ($list | ConvertTo-Json -Depth 4) | Set-Content -LiteralPath $Script:BackupFile -Encoding UTF8
        return $true
    } catch {
        # 备份失败必须阻断后续写入，否则等于没有备份
        throw "备份原始值失败，已中止：$($_.Exception.Message)"
    }
}

function Test-PathValueSane {
    <#  写入前的最后一道闸：Path 被整值覆盖成空、或丢掉系统关键目录，
        就是「所有命令都找不到」级别的事故。返回 $false 表示已拦下。 #>
    param([string]$Name, [string]$Value)

    if ([string]::IsNullOrWhiteSpace($Value)) {
        [System.Windows.Forms.MessageBox]::Show(
            "变量「$Name」的值是空的，已拒绝写入。`n`n把 Path 之类的变量写成空值，" +
            "会让系统命令大范围失效。确实需要空值请改用【删除】。",
            '已拦截', 'OK', 'Warning') | Out-Null
        return $false
    }

    if ($Name -ine 'Path') { return $true }

    $items = @($Value -split ';' | Where-Object { -not [string]::IsNullOrWhiteSpace($_) })
    if ($items.Count -eq 0) {
        [System.Windows.Forms.MessageBox]::Show(
            "Path 里一条非空路径都没有，已拒绝写入。", '已拦截', 'OK', 'Warning') | Out-Null
        return $false
    }

    # 关键目录：正常 Path 必然含至少一个（系统目录或 System32）
    $hasSystem = $false
    foreach ($p in $items) {
        if ($p -match '%(SystemRoot|windir|SystemDrive)%' -or
            $p -match '[\\/]Windows[\\/](System32|System)?$' -or
            $p -match '^[A-Za-z]:[\\/]Windows') {
            $hasSystem = $true
            break
        }
    }
    if (-not $hasSystem) {
        $r = [System.Windows.Forms.MessageBox]::Show(
            "新的 Path 里找不到 Windows 系统目录（如 %SystemRoot%\system32）。`n`n" +
            "这通常意味着你误删了关键条目，写进去之后很多系统命令会直接失效。`n`n" +
            "原值已备份，可以用【还原上次】撤回。`n`n仍要写入吗？",
            'Path 缺少系统目录', 'YesNo', 'Warning')
        return ($r -eq 'Yes')
    }
    return $true
}

function Undo-LastVarChange {
    <#  还原最近一次改动。返回一条说明字符串。 #>
    $list = @(Get-VarBackupList)
    if ($list.Count -eq 0) { return $null }

    $last = $list[0]
    $rest = @()
    if ($list.Count -gt 1) { $rest = $list[1..($list.Count - 1)] }

    if ($last.existed) {
        $vType = $null
        if ($last.PSObject.Properties['type']) { $vType = $last.type }
        Write-EnvVar -Name $last.name -Value $last.value -Scope $last.scope -SkipBackup -ValueType $vType
    } else {
        Remove-EnvVar -Name $last.name -Scope $last.scope -SkipBackup
    }

    # 只有还原成功才把它从历史里去掉
    try {
        ($rest | ConvertTo-Json -Depth 4) | Set-Content -LiteralPath $Script:BackupFile -Encoding UTF8
    } catch { }
    Send-EnvChanged
    $what = if ($last.existed) { "恢复为原来的值" } else { "删掉（原本不存在）" }
    return "[$($last.time)] $($last.scope) 变量 $($last.name) 已$what"
}

# Windows 自带的变量（对它们做修改/删除会额外警告）
$Script:BuiltinNames = @(
    'Path', 'PATHEXT', 'ComSpec', 'OS', 'WinDir', 'SystemRoot', 'SystemDrive', 'TEMP', 'TMP',
    'ProgramData', 'ProgramFiles', 'ProgramFiles(x86)', 'ProgramW6432', 'CommonProgramFiles',
    'CommonProgramFiles(x86)', 'CommonProgramW6432', 'ALLUSERSPROFILE', 'APPDATA', 'LOCALAPPDATA',
    'USERPROFILE', 'USERNAME', 'USERDOMAIN', 'USERDOMAIN_ROAMINGPROFILE', 'COMPUTERNAME',
    'HOMEDRIVE', 'HOMEPATH', 'LOGONSERVER', 'NUMBER_OF_PROCESSORS', 'PROCESSOR_ARCHITECTURE',
    'PROCESSOR_IDENTIFIER', 'PROCESSOR_LEVEL', 'PROCESSOR_REVISION', 'PUBLIC', 'PSModulePath'
)

$Script:BuiltinSet = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::OrdinalIgnoreCase)
foreach ($bn in $Script:BuiltinNames) { [void]$Script:BuiltinSet.Add($bn) }

$Script:ColorText = [System.Drawing.Color]::FromArgb(31, 35, 41)
$Script:ColorSub = [System.Drawing.Color]::FromArgb(107, 114, 128)
$Script:ColorLine = [System.Drawing.Color]::FromArgb(229, 231, 235)
$Script:ColorBg = [System.Drawing.Color]::FromArgb(255, 255, 255)
$Script:ColorSoft = [System.Drawing.Color]::FromArgb(247, 248, 250)
$Script:ColorAccent = [System.Drawing.Color]::FromArgb(37, 99, 235)
$Script:ColorWarn = [System.Drawing.Color]::FromArgb(180, 83, 9)
$Script:ColorDanger = [System.Drawing.Color]::FromArgb(185, 28, 28)
$Script:ColorOk = [System.Drawing.Color]::FromArgb(21, 128, 61)
$Script:ColorMuted = [System.Drawing.Color]::FromArgb(120, 120, 120)

$Script:IsAdmin = $false
$Script:Dirty = $false

# 筛选状态：默认全搜索
$Script:FilterUser = $true
$Script:FilterSystem = $true
$Script:MatchName = $true
$Script:MatchValue = $true
$Script:InFilter = $false

# ---------------- 注册表读写 ----------------

function Test-IsAdmin {
    try {
        $id = [Security.Principal.WindowsIdentity]::GetCurrent()
        (New-Object Security.Principal.WindowsPrincipal $id).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
    } catch { $false }
}

function Get-ScopeRoot {
    param([string]$Scope)
    if ($Scope -eq '系统') { [Microsoft.Win32.Registry]::LocalMachine } else { [Microsoft.Win32.Registry]::CurrentUser }
}

function Get-ScopeSub {
    param([string]$Scope)
    if ($Scope -eq '系统') { $Script:RegMachineSub } else { $Script:RegUserSub }
}

function Get-VarKind {
    param([string]$Name, [string]$Scope)
    $isBuiltin = $Script:BuiltinSet.Contains($Name)
    if ($Scope -eq '系统') {
        if ($isBuiltin) { '系统内置' } else { '程序添加' }
    } else {
        if ($isBuiltin) { '用户覆盖' } else { '用户添加' }
    }
}

function Get-ScopeVars {
    param([string]$Scope)
    $key = (Get-ScopeRoot $Scope).OpenSubKey((Get-ScopeSub $Scope), $false)
    if (-not $key) { return @() }
    $out = New-Object System.Collections.ArrayList
    try {
        foreach ($n in $key.GetValueNames()) {
            if ([string]::IsNullOrWhiteSpace($n)) { continue }
            $raw = ''
            try {
                $raw = [string]$key.GetValue($n, '', [Microsoft.Win32.RegistryValueOptions]::DoNotExpandEnvironmentNames)
            } catch {
                try { $raw = [string]$key.GetValue($n) } catch { $raw = '' }
            }
            [void]$out.Add([pscustomobject]@{
                    Name  = $n
                    Value = $raw
                    Scope = $Scope
                    Kind  = (Get-VarKind -Name $n -Scope $Scope)
                })
        }
    } finally { $key.Close() }
    return $out.ToArray()
}

function Get-AllVars {
    $list = @()
    $list += Get-ScopeVars '系统'
    $list += Get-ScopeVars '用户'
    $list
}

function Get-OneVar {
    param([string]$Name, [string]$Scope)
    Get-AllVars | Where-Object { $_.Name -eq $Name -and $_.Scope -eq $Scope } | Select-Object -First 1
}

function Send-EnvChanged {
    try {
        if (-not ('EnvMgr.Native' -as [type])) { return }
        $res = [UIntPtr]::Zero
        [void][EnvMgr.Native]::SendMessageTimeout([IntPtr]0xffff, 0x1A, [UIntPtr]::Zero, 'Environment', 2, 3000, [ref]$res)
    } catch { }
}

function Set-CueText {
    param($Control, [string]$Text)
    try {
        if (-not ('EnvMgr.Native' -as [type])) { return }
        if (-not $Control.IsHandleCreated) { return }
        [void][EnvMgr.Native]::SendMessage($Control.Handle, 0x1501, [IntPtr]1, $Text)
    } catch { }
}

function Get-VarValueKind {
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
}

function Remove-EnvVar {
    param([string]$Name, [string]$Scope, [switch]$SkipBackup)
    if ($Scope -eq '系统' -and -not $Script:IsAdmin) {
        throw '删除系统变量需要管理员权限，请点右上角“以管理员身份重启”。'
    }
    if (-not $SkipBackup) { Save-VarBackup -Name $Name -Scope $Scope -Action 'delete' }
    $key = (Get-ScopeRoot $Scope).OpenSubKey((Get-ScopeSub $Scope), $true)
    if (-not $key) { throw '无法打开注册表项（可能缺少权限）。' }
    try { $key.DeleteValue($Name, $false) } finally { $key.Close() }
}

# ---------------- 小工具 ----------------

function New-Font {
    param([single]$Size = 9, [string]$Style = 'Regular')
    New-Object System.Drawing.Font('Microsoft YaHei UI', $Size, [System.Drawing.FontStyle]$Style)
}

function Set-FlatButton {
    param($Button, [System.Drawing.Color]$Back, [System.Drawing.Color]$Fore)
    $Button.FlatStyle = 'Flat'
    $Button.FlatAppearance.BorderSize = 1
    $Button.FlatAppearance.BorderColor = if ($Back.ToArgb() -eq $Script:ColorBg.ToArgb()) { $Script:ColorLine } else { $Back }
    $Button.BackColor = $Back
    $Button.ForeColor = $Fore
    $Button.Font = New-Font 9 'Regular'
    $Button.Cursor = [System.Windows.Forms.Cursors]::Hand
    $Button.UseVisualStyleBackColor = $false
}

function Show-Tip {
    param([string]$Text, [System.Drawing.Color]$Color)
    $Script:StatusLabel.Text = $Text
    $Script:StatusLabel.ForeColor = $Color
}

# ---------------- 输入对话框（添加 / 修改共用） ----------------

function Show-VarDialog {
    param(
        [string]$Title,
        [string]$NameValue = '',
        [switch]$NameReadOnly,
        [string]$ValueValue = '',
        [string]$ScopeValue = '用户'
    )

    $dlg = New-Object System.Windows.Forms.Form
    $dlg.Text = $Title
    $dlg.Size = New-Object System.Drawing.Size(460, 500)
    $dlg.StartPosition = 'CenterParent'
    $dlg.FormBorderStyle = 'FixedDialog'
    $dlg.MaximizeBox = $false
    $dlg.MinimizeBox = $false
    $dlg.BackColor = $Script:ColorBg
    $dlg.Font = New-Font 9 'Regular'
    $dlg.TopMost = $true

    $lblName = New-Object System.Windows.Forms.Label
    $lblName.Text = '变量名'
    $lblName.Location = New-Object System.Drawing.Point(24, 22)
    $lblName.AutoSize = $true
    $lblName.ForeColor = $Script:ColorSub
    $dlg.Controls.Add($lblName)

    $txtName = New-Object System.Windows.Forms.TextBox
    $txtName.Location = New-Object System.Drawing.Point(24, 44)
    $txtName.Size = New-Object System.Drawing.Size(396, 26)
    $txtName.Text = $NameValue
    $txtName.ReadOnly = [bool]$NameReadOnly
    if ($NameReadOnly) { $txtName.BackColor = $Script:ColorSoft }
    $dlg.Controls.Add($txtName)

    $lblValue = New-Object System.Windows.Forms.Label
    $lblValue.Text = '值'
    $lblValue.Location = New-Object System.Drawing.Point(24, 84)
    $lblValue.AutoSize = $true
    $lblValue.ForeColor = $Script:ColorSub
    $dlg.Controls.Add($lblValue)

    # 值输入框改成多行：Path 这类值经常上千字符，单行框只能横向滚动看不全。
    # 分号分隔的列表（Path 等）打开时拆成一行一条，保存时再合回去。
    # 只有 Path 路径列表才按分号拆行；普通变量含分号（如 A;;B、带空格）原样显示原样保存
    $Script:DlgIsList = ($NameValue -ieq 'Path') -and ($ValueValue -like '*;*') -and ($ValueValue -notlike "*`n*")
    $txtValue = New-Object System.Windows.Forms.TextBox
    $txtValue.Location = New-Object System.Drawing.Point(24, 106)
    $txtValue.Size = New-Object System.Drawing.Size(396, 150)
    $txtValue.Multiline = $true
    $txtValue.WordWrap = $false
    $txtValue.ScrollBars = 'Both'
    $txtValue.AcceptsReturn = $false
    $txtValue.Font = New-Object System.Drawing.Font('Consolas', 9)
    if ($Script:DlgIsList) {
        $txtValue.Text = (($ValueValue -split ';') -join "`r`n")
    } else {
        $txtValue.Text = $ValueValue
    }
    $dlg.Controls.Add($txtValue)

    if ($Script:DlgIsList) {
        $lblHint = New-Object System.Windows.Forms.Label
        $lblHint.Text = '分号分隔的列表已按行显示，保存时自动恢复成一整行'
        $lblHint.Location = New-Object System.Drawing.Point(24, 262)
        $lblHint.AutoSize = $true
        $lblHint.ForeColor = $Script:ColorMuted
        $dlg.Controls.Add($lblHint)
    }

    $lblScope = New-Object System.Windows.Forms.Label
    $lblScope.Text = '作用域'
    $lblScope.Location = New-Object System.Drawing.Point(24, 300)
    $lblScope.AutoSize = $true
    $lblScope.ForeColor = $Script:ColorSub
    $dlg.Controls.Add($lblScope)

    $rbUser = New-Object System.Windows.Forms.RadioButton
    $rbUser.Text = '用户（推荐，无需权限）'
    $rbUser.Location = New-Object System.Drawing.Point(24, 322)
    $rbUser.AutoSize = $true
    $rbUser.ForeColor = $Script:ColorText
    $rbUser.Checked = ($ScopeValue -ne '系统')

    $rbSys = New-Object System.Windows.Forms.RadioButton
    $rbSys.Text = '系统（所有用户可见）'
    $rbSys.Location = New-Object System.Drawing.Point(24, 346)
    $rbSys.AutoSize = $true
    $rbSys.ForeColor = $Script:ColorText
    $rbSys.Checked = ($ScopeValue -eq '系统')
    if (-not $Script:IsAdmin) {
        $rbSys.Enabled = $false
        $rbSys.Text = '系统（需要管理员权限）'
        $rbSys.ForeColor = $Script:ColorSub
    }
    if ([bool]$NameReadOnly) {
        $rbUser.Enabled = $false
        $rbSys.Enabled = $false
    }

    $dlg.Controls.Add($rbUser)
    $dlg.Controls.Add($rbSys)

    $btnOk = New-Object System.Windows.Forms.Button
    $btnOk.Text = '确定'
    $btnOk.Size = New-Object System.Drawing.Size(96, 34)
    $btnOk.Location = New-Object System.Drawing.Point(216, 410)
    Set-FlatButton $btnOk $Script:ColorAccent ([System.Drawing.Color]::White)

    $btnCancel = New-Object System.Windows.Forms.Button
    $btnCancel.Text = '取消'
    $btnCancel.Size = New-Object System.Drawing.Size(96, 34)
    $btnCancel.Location = New-Object System.Drawing.Point(324, 410)
    Set-FlatButton $btnCancel $Script:ColorBg $Script:ColorText
    $btnCancel.DialogResult = [System.Windows.Forms.DialogResult]::Cancel

    $dlg.Controls.Add($btnOk)
    $dlg.Controls.Add($btnCancel)
    $dlg.AcceptButton = $btnOk
    $dlg.CancelButton = $btnCancel

    $Script:DlgResult = $null

    $btnOk.Add_Click({
            $n = $Script:DlgName.Text.Trim()
            $v = $Script:DlgValue.Text
            # 列表型值显示成一行一条，保存时合回分号；顺手清掉空行，避免出现 ;; 空路径
            if ($Script:DlgIsList) {
                $parts = @($v -split "`r?`n" | ForEach-Object { $_.Trim() } | Where-Object { $_ -ne '' })
                $v = ($parts -join ';')
            }
            if ([string]::IsNullOrWhiteSpace($n)) {
                [System.Windows.Forms.MessageBox]::Show('变量名不能为空。', '提示', 'OK', 'Warning') | Out-Null
                $Script:DlgName.Focus()
                return
            }
            if ($n.Contains('=')) {
                [System.Windows.Forms.MessageBox]::Show('变量名里不能包含等号（=）。', '提示', 'OK', 'Warning') | Out-Null
                $Script:DlgName.Focus()
                return
            }
            $sc = if ($Script:DlgSys.Checked) { '系统' } else { '用户' }
            $Script:DlgResult = @{ Name = $n; Value = $v; Scope = $sc }
            $Script:DlgForm.Close()
        })

    $Script:DlgForm = $dlg
    $Script:DlgName = $txtName
    $Script:DlgValue = $txtValue
    $Script:DlgSys = $rbSys

    $txtValue.SelectAll()
    if (-not $NameReadOnly) { $txtName.Select() }

    [void]$dlg.ShowDialog($Script:Form)
    $dlg.Dispose()

    $Script:DlgResult
}

# ---------------- 主窗口 ----------------

function Update-Grid {
    param([string]$Keyword = '')

    $rows = Get-AllVars | Sort-Object `
        @{ Expression = { if ($_.Scope -eq '系统') { 0 } else { 1 } } }, `
        @{ Expression = { switch ($_.Kind) { '系统内置' { 0 } '程序添加' { 1 } '用户覆盖' { 2 } default { 3 } } } }, `
        @{ Expression = { $_.Name } }

    $dt = New-Object System.Data.DataTable
    [void]$dt.Columns.Add('作用域')
    [void]$dt.Columns.Add('类型')
    [void]$dt.Columns.Add('名称')
    [void]$dt.Columns.Add('值')

    $kw = $Keyword.Trim()
    # 关键字里的 * ? [ ] 必须转义，否则会被 -like 当通配符（搜索结果会错）
    $kwPattern = '*' + [System.Management.Automation.WildcardPattern]::Escape($kw) + '*'
    foreach ($v in $rows) {
        if ($v.Scope -eq '系统' -and -not $Script:FilterSystem) { continue }
        if ($v.Scope -eq '用户' -and -not $Script:FilterUser) { continue }
        if ($kw) {
            $hit = $false
            if ($Script:MatchName -and ($v.Name -like $kwPattern)) { $hit = $true }
            if ((-not $hit) -and $Script:MatchValue -and ($v.Value -like $kwPattern)) { $hit = $true }
            if (-not $hit) { continue }
        }
        $dr = $dt.NewRow()
        $dr['作用域'] = $v.Scope
        $dr['类型'] = $v.Kind
        $dr['名称'] = $v.Name
        $dr['值'] = ($v.Value -replace "`r?`n", ' ')
        [void]$dt.Rows.Add($dr)
    }

    $Script:Grid.DataSource = $dt

    if ($Script:Grid.Columns.Count -eq 4) {
        $Script:Grid.Columns['作用域'].Width = 78
        $Script:Grid.Columns['类型'].Width = 104
        $Script:Grid.Columns['名称'].Width = 220
        $Script:Grid.Columns['值'].AutoSizeMode = 'Fill'
    }

    foreach ($r in $Script:Grid.Rows) {
        $kind = [string]$r.Cells['类型'].Value
        $color = switch ($kind) {
            '系统内置' { $Script:ColorMuted }
            '程序添加' { $Script:ColorWarn }
            '用户覆盖' { $Script:ColorSub }
            default { $Script:ColorAccent }
        }
        $r.Cells['类型'].Style.ForeColor = $color
    }

    $Script:CountLabel.Text = "共 $($dt.Rows.Count) 条"
    $Script:Grid.ClearSelection()
}

function Get-Selection {
    if ($null -eq $Script:Grid) { return $null }
    if ($Script:Grid.SelectedRows.Count -eq 0) { return $null }
    $r = $Script:Grid.SelectedRows[0]
    $name = [string]$r.Cells['名称'].Value
    $scope = [string]$r.Cells['作用域'].Value
    if ([string]::IsNullOrWhiteSpace($name)) { return $null }
    $real = Get-OneVar -Name $name -Scope $scope
    if ($real) { return $real }
    [pscustomobject]@{ Name = $name; Scope = $scope; Kind = [string]$r.Cells['类型'].Value; Value = [string]$r.Cells['值'].Value }
}

function Mark-Dirty {
    param([string]$Message)
    $Script:Dirty = $true
    $Script:BtnApply.BackColor = $Script:ColorAccent
    $Script:BtnApply.ForeColor = [System.Drawing.Color]::White
    $Script:BtnApply.FlatAppearance.BorderColor = $Script:ColorAccent
    $Script:BtnApply.Text = '应用 ●'
    Show-Tip $Message $Script:ColorWarn
}

$Script:LastRegEnvKeys = @{}
try {
    foreach ($s in @('系统', '用户')) {
        foreach ($item in @(Get-ScopeVars $s)) { $Script:LastRegEnvKeys[$item.Name.ToUpperInvariant()] = $true }
    }
} catch { }

function Sync-ProcessEnvironment {
    <#  从注册表刷新当前进程的用户/系统环境变量，避免修改并应用后本窗口展开 %VAR% 仍用启动旧快照。
        同名用户级覆盖系统级（Path 按系统+用户拼接）；删除/撤销的注册表变量同步移除，进程私有变量不删除。 #>
    try {
        $raw = @{}
        foreach ($item in @(Get-ScopeVars '系统')) {
            $raw[$item.Name.ToUpperInvariant()] = [string]$item.Value
        }
        foreach ($item in @(Get-ScopeVars '用户')) {
            $name = $item.Name.ToUpperInvariant()
            $val = [string]$item.Value
            if ($name -eq 'PATH' -and $raw.ContainsKey($name) -and $val -and $raw[$name]) {
                $raw[$name] = $raw[$name].TrimEnd(';') + ';' + $val.TrimStart(';')
            } else {
                $raw[$name] = $val
            }
        }
        if ($raw.Count -eq 0) { return }

        $resolved = @{}
        foreach ($k in [Environment]::GetEnvironmentVariables('Process').Keys) {
            $resolved[$k.ToString().ToUpperInvariant()] = [string][Environment]::GetEnvironmentVariable($k.ToString(), 'Process')
        }
        $removedKeys = @($Script:LastRegEnvKeys.Keys | Where-Object { -not $raw.ContainsKey($_) })
        foreach ($k in $removedKeys) {
            [Environment]::SetEnvironmentVariable($k, $null, 'Process')
            $resolved.Remove($k)
        }
        $Script:LastRegEnvKeys = @{}
        foreach ($k in $raw.Keys) { $Script:LastRegEnvKeys[$k] = $true }
        foreach ($k in $raw.Keys) { $resolved[$k] = $raw[$k] }
        $pattern = [regex]'%([^%]+)%'
        $evaluator = {
            param($m)
            $key = $m.Groups[1].Value.ToUpperInvariant()
            if ($resolved.ContainsKey($key)) { return [string]$resolved[$key] }
            return $m.Value
        }
        for ($pass = 0; $pass -lt 8; $pass++) {
            $changed = $false
            foreach ($k in @($raw.Keys)) {
                $expanded = $pattern.Replace([string]$raw[$k], [System.Text.RegularExpressions.MatchEvaluator]$evaluator)
                if ($expanded -ne $resolved[$k]) {
                    $resolved[$k] = $expanded
                    $changed = $true
                }
            }
            if (-not $changed) { break }
        }
        foreach ($k in $raw.Keys) {
            [Environment]::SetEnvironmentVariable($k, [string]$resolved[$k], 'Process')
        }
    } catch { }
}

function Do-Apply {
    Send-EnvChanged
    Sync-ProcessEnvironment
    $Script:Dirty = $false
    $Script:BtnApply.Text = '应用'
    $Script:BtnApply.BackColor = $Script:ColorBg
    $Script:BtnApply.ForeColor = $Script:ColorText
    $Script:BtnApply.FlatAppearance.BorderColor = $Script:ColorLine
    Update-Grid $Script:SearchBox.Text
    Show-Tip '已应用到系统。新打开的程序 / 终端即可读取（已打开的窗口需要重开）。' $Script:ColorOk
}

function Update-FilterButton {
    if (-not $Script:BtnFilter) { return }
    $all = $Script:FilterUser -and $Script:FilterSystem -and $Script:MatchName -and $Script:MatchValue
    if ($all) {
        $Script:BtnFilter.Text = '筛选'
        $Script:BtnFilter.ForeColor = $Script:ColorText
        $Script:BtnFilter.BackColor = $Script:ColorBg
        $Script:BtnFilter.FlatAppearance.BorderColor = $Script:ColorLine
    } else {
        $Script:BtnFilter.Text = '筛选 ●'
        $Script:BtnFilter.ForeColor = [System.Drawing.Color]::White
        $Script:BtnFilter.BackColor = $Script:ColorAccent
        $Script:BtnFilter.FlatAppearance.BorderColor = $Script:ColorAccent
    }
}

function Apply-FilterChecks {
    if ($Script:InFilter) { return }
    $Script:InFilter = $true
    try {
        # 至少保留一项，避免出现「什么都搜不到」的死状态
        if ((-not $Script:ChkUser.Checked) -and (-not $Script:ChkSys.Checked)) { $Script:ChkUser.Checked = $true }
        if ((-not $Script:ChkName.Checked) -and (-not $Script:ChkValue.Checked)) { $Script:ChkName.Checked = $true }
        $Script:FilterUser = $Script:ChkUser.Checked
        $Script:FilterSystem = $Script:ChkSys.Checked
        $Script:MatchName = $Script:ChkName.Checked
        $Script:MatchValue = $Script:ChkValue.Checked
    } finally { $Script:InFilter = $false }
    Update-FilterButton
    Update-Grid $Script:SearchBox.Text
}

function Show-FilterDialog {
    $dlg = New-Object System.Windows.Forms.Form
    $dlg.Text = '筛选'
    $dlg.Size = New-Object System.Drawing.Size(348, 336)
    $dlg.StartPosition = 'CenterParent'
    $dlg.FormBorderStyle = 'FixedDialog'
    $dlg.MaximizeBox = $false
    $dlg.MinimizeBox = $false
    $dlg.BackColor = $Script:ColorBg
    $dlg.Font = New-Font 9 'Regular'
    $dlg.TopMost = $true

    $l1 = New-Object System.Windows.Forms.Label
    $l1.Text = '作用域'
    $l1.Location = New-Object System.Drawing.Point(24, 18)
    $l1.AutoSize = $true
    $l1.ForeColor = $Script:ColorSub
    $dlg.Controls.Add($l1)

    $chkUser = New-Object System.Windows.Forms.CheckBox
    $chkUser.Text = '用户变量'
    $chkUser.Checked = $Script:FilterUser
    $chkUser.Location = New-Object System.Drawing.Point(24, 42)
    $chkUser.AutoSize = $true
    $chkUser.ForeColor = $Script:ColorText

    $chkSys = New-Object System.Windows.Forms.CheckBox
    $chkSys.Text = '系统变量'
    $chkSys.Checked = $Script:FilterSystem
    $chkSys.Location = New-Object System.Drawing.Point(170, 42)
    $chkSys.AutoSize = $true
    $chkSys.ForeColor = $Script:ColorText

    $l2 = New-Object System.Windows.Forms.Label
    $l2.Text = '关键字匹配范围'
    $l2.Location = New-Object System.Drawing.Point(24, 84)
    $l2.AutoSize = $true
    $l2.ForeColor = $Script:ColorSub
    $dlg.Controls.Add($l2)

    $chkName = New-Object System.Windows.Forms.CheckBox
    $chkName.Text = '变量名（键）'
    $chkName.Checked = $Script:MatchName
    $chkName.Location = New-Object System.Drawing.Point(24, 108)
    $chkName.AutoSize = $true
    $chkName.ForeColor = $Script:ColorText

    $chkValue = New-Object System.Windows.Forms.CheckBox
    $chkValue.Text = '变量值'
    $chkValue.Checked = $Script:MatchValue
    $chkValue.Location = New-Object System.Drawing.Point(170, 108)
    $chkValue.AutoSize = $true
    $chkValue.ForeColor = $Script:ColorText

    $dlg.Controls.AddRange(@($chkUser, $chkSys, $chkName, $chkValue))

    $hint = New-Object System.Windows.Forms.Label
    $hint.Text = '默认全选＝全搜索。取消勾选可只看某一类变量。'
    $hint.Location = New-Object System.Drawing.Point(24, 150)
    $hint.AutoSize = $false
    $hint.Size = New-Object System.Drawing.Size(288, 40)
    $hint.ForeColor = $Script:ColorMuted
    $dlg.Controls.Add($hint)

    $btnReset = New-Object System.Windows.Forms.Button
    $btnReset.Text = '重置'
    $btnReset.Size = New-Object System.Drawing.Size(84, 34)
    $btnReset.Location = New-Object System.Drawing.Point(140, 208)
    Set-FlatButton $btnReset $Script:ColorBg $Script:ColorText

    $btnOk = New-Object System.Windows.Forms.Button
    $btnOk.Text = '确定'
    $btnOk.Size = New-Object System.Drawing.Size(84, 34)
    $btnOk.Location = New-Object System.Drawing.Point(232, 208)
    Set-FlatButton $btnOk $Script:ColorAccent ([System.Drawing.Color]::White)
    $btnOk.DialogResult = [System.Windows.Forms.DialogResult]::OK
    $dlg.AcceptButton = $btnOk

    $dlg.Controls.Add($btnReset)
    $dlg.Controls.Add($btnOk)

    $Script:ChkUser = $chkUser
    $Script:ChkSys = $chkSys
    $Script:ChkName = $chkName
    $Script:ChkValue = $chkValue

    $toggle = { Apply-FilterChecks }

    foreach ($c in @($chkUser, $chkSys, $chkName, $chkValue)) {
        $c.Add_Click($toggle)
        $c.Cursor = [System.Windows.Forms.Cursors]::Hand
    }

    $btnReset.Add_Click({
            $Script:InFilter = $false
            $Script:ChkUser.Checked = $true
            $Script:ChkSys.Checked = $true
            $Script:ChkName.Checked = $true
            $Script:ChkValue.Checked = $true
            Apply-FilterChecks
        })

    [void]$dlg.ShowDialog($Script:Form)
    $dlg.Dispose()
    Apply-FilterChecks
}

# ---------------- 系统级变量的二次确认 ----------------

function Confirm-SystemWrite {
    param([string]$Action, [string]$Name, [string]$Value, [string]$Extra = '')

    $shown = if ($Value.Length -gt 200) { $Value.Substring(0, 200) + '…' } else { $Value }
    if ($Action -eq '删除') {
        $msg = "即将删除【系统级】变量「$Name」`n`n作用域：系统（对本机所有用户生效）`n`n删除系统级变量可能影响其他用户、系统服务或已安装程序的运行。确定要继续吗？"
    } else {
        $msg = "即将$Action【系统级】变量「$Name」`n`n作用域：系统（对本机所有用户生效）`n新值：$shown`n`n系统级变量一旦改错，可能影响其他用户、系统服务或已安装程序的运行。确定要继续吗？"
    }
    if ($Extra) { $msg = $msg + "`n`n" + $Extra }
    ([System.Windows.Forms.MessageBox]::Show($msg, '二次确认 · 系统级变量', 'YesNo', 'Warning') -eq 'Yes')
}

# ---------------- 右键：打开文件所在位置 ----------------

function Open-VarLocation {
    param([string]$Value)

    Sync-ProcessEnvironment
    $raw = [Environment]::ExpandEnvironmentVariables([string]$Value)
    $parts = @()
    if ($raw -match ';') {
        $parts = @($raw -split ';' | ForEach-Object { $_.Trim().Trim('"') } | Where-Object { $_ })
    } else {
        $parts = @($raw.Trim().Trim('"'))
    }

    foreach ($p in $parts) {
        if ([string]::IsNullOrWhiteSpace($p)) { continue }
        if (Test-Path -LiteralPath $p) {
            try {
                $full = (Resolve-Path -LiteralPath $p).Path
                if (Test-Path -LiteralPath $full -PathType Container) {
                    Start-Process -FilePath 'explorer.exe' -ArgumentList ('"{0}"' -f $full)
                } else {
                    Start-Process -FilePath 'explorer.exe' -ArgumentList ('/select,"{0}"' -f $full)
                }
                return
            } catch { }
        }
    }

    # 失败才提示；成功不返回任何内容
    $shown = if ($raw.Length -gt 300) { $raw.Substring(0, 300) + '…' } else { $raw }
    $msg = "打开失败：这个值不是一个有效路径，或者该路径已经不存在。`n`n值：`n$shown`n`n它可能本来就不是路径（例如数字、开关标记、网址），也可能是路径写错了。"
    [System.Windows.Forms.MessageBox]::Show($msg, '路径疑似错误', 'OK', 'Warning') | Out-Null
}

# ---------------- 备用教程：如何手动添加 ----------------

function Get-HelpText {
    @'
如果本工具哪天打不开了，你可以用下面的办法自己添加环境变量，效果完全一样。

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
用户变量：HKEY_CURRENT_USER\Environment
系统变量：HKEY_LOCAL_MACHINE\SYSTEM\CurrentControlSet\Control\Session Manager\Environment

【怎么验证生效了】
新开一个命令行窗口，执行：echo %A%
PowerShell 里执行：$env:A

【常见问题】
· 加完发现程序读不到 → 那个程序是在添加之前打开的，必须关掉重开
· 变量名不能包含等号＝，值里可以有空格，但不要自己加引号
· Path 是「路径列表」，多个路径之间用英文分号 ; 分隔，不要用中文分号
· 改 Path 前建议先全选复制一份存到记事本，改坏了可以粘回去
'@
}

function Show-HelpDialog {
    $dlg = New-Object System.Windows.Forms.Form
    $dlg.Text = '手动添加环境变量（备用方法）'
    $dlg.Size = New-Object System.Drawing.Size(620, 580)
    $dlg.StartPosition = 'CenterParent'
    $dlg.MinimizeBox = $false
    $dlg.BackColor = $Script:ColorBg
    $dlg.Font = New-Font 9 'Regular'
    $dlg.TopMost = $true

    $txt = New-Object System.Windows.Forms.TextBox
    $txt.Multiline = $true
    $txt.ReadOnly = $true
    $txt.ScrollBars = 'Vertical'
    $txt.Dock = 'Fill'
    $txt.BorderStyle = 'FixedSingle'
    $txt.BackColor = [System.Drawing.Color]::White
    $txt.Font = New-Font 9.5 'Regular'
    $txt.Text = (Get-HelpText).Replace("`n", "`r`n")
    $dlg.Controls.Add($txt)

    $bar = New-Object System.Windows.Forms.Panel
    $bar.Dock = 'Bottom'
    $bar.Height = 60
    $bar.BackColor = $Script:ColorBg
    $bar.Padding = New-Object System.Windows.Forms.Padding(16, 12, 16, 12)
    $dlg.Controls.Add($bar)

    $btnOpen = New-Object System.Windows.Forms.Button
    $btnOpen.Text = '直接打开系统环境变量设置'
    $btnOpen.Size = New-Object System.Drawing.Size(196, 34)
    $btnOpen.Location = New-Object System.Drawing.Point(16, 12)
    Set-FlatButton $btnOpen $Script:ColorAccent ([System.Drawing.Color]::White)
    $btnOpen.Add_Click({
            try { Start-Process -FilePath 'rundll32.exe' -ArgumentList 'sysdm.cpl,EditEnvironmentVariables' }
            catch {
                [System.Windows.Forms.MessageBox]::Show('打不开系统设置，请按 Win + R 手动输入：rundll32 sysdm.cpl,EditEnvironmentVariables', '提示', 'OK', 'Information') | Out-Null
            }
        })
    $bar.Controls.Add($btnOpen)

    $btnClose = New-Object System.Windows.Forms.Button
    $btnClose.Text = '关闭'
    $btnClose.Size = New-Object System.Drawing.Size(88, 34)
    $btnClose.Location = New-Object System.Drawing.Point(496, 12)
    $btnClose.Anchor = 'Top,Right'
    Set-FlatButton $btnClose $Script:ColorBg $Script:ColorText
    $btnClose.DialogResult = [System.Windows.Forms.DialogResult]::OK
    $bar.Controls.Add($btnClose)
    $dlg.AcceptButton = $btnClose
    $dlg.CancelButton = $btnClose

    [void]$dlg.ShowDialog($Script:Form)
    $dlg.Dispose()
}

function New-MainForm {
    $form = New-Object System.Windows.Forms.Form
    $form.Text = '环境变量管理'
    $form.Size = New-Object System.Drawing.Size(940, 600)
    $form.MinimumSize = New-Object System.Drawing.Size(760, 460)
    $form.StartPosition = 'CenterScreen'
    $form.BackColor = $Script:ColorBg
    $form.Font = New-Font 9 'Regular'

    # 顶部标题区
    $header = New-Object System.Windows.Forms.Panel
    $header.Dock = 'Top'
    $header.Height = 64
    $header.BackColor = $Script:ColorBg
    $header.Padding = New-Object System.Windows.Forms.Padding(20, 14, 20, 0)
    $form.Controls.Add($header)

    $title = New-Object System.Windows.Forms.Label
    $title.Text = '环境变量'
    $title.Font = New-Font 15 'Bold'
    $title.ForeColor = $Script:ColorText
    $title.AutoSize = $true
    $title.Location = New-Object System.Drawing.Point(20, 16)
    $header.Controls.Add($title)

    $badge = New-Object System.Windows.Forms.Label
    $badge.Text = if ($Script:IsAdmin) { '管理员' } else { '普通用户' }
    $badge.AutoSize = $true
    $badge.ForeColor = if ($Script:IsAdmin) { $Script:ColorOk } else { $Script:ColorSub }
    $badge.Location = New-Object System.Drawing.Point(108, 26)
    $header.Controls.Add($badge)

    if (-not $Script:IsAdmin) {
        $lnkAdmin = New-Object System.Windows.Forms.LinkLabel
        $lnkAdmin.Text = '以管理员身份重启'
        $lnkAdmin.AutoSize = $true
        $lnkAdmin.Location = New-Object System.Drawing.Point(660, 26)
        $lnkAdmin.LinkColor = $Script:ColorAccent
        $lnkAdmin.Anchor = 'Top,Right'
        $lnkAdmin.Add_LinkClicked({
                try {
                    Start-Process -FilePath 'powershell.exe' -Verb RunAs -ArgumentList ('-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "{0}"' -f $PSCommandPath)
                    $Script:Form.Close()
                } catch { }
            })
        $header.Controls.Add($lnkAdmin)
    }

    # 右上角：手动添加教程（程序出问题时的兜底方案）
    $btnHelp = New-Object System.Windows.Forms.Button
    $btnHelp.Text = '手动添加教程'
    $btnHelp.Size = New-Object System.Drawing.Size(132, 32)
    $btnHelp.Location = New-Object System.Drawing.Point(776, 17)
    $btnHelp.Anchor = 'Top,Right'
    Set-FlatButton $btnHelp $Script:ColorBg $Script:ColorText
    $btnHelp.Add_Click({ Show-HelpDialog })
    $header.Controls.Add($btnHelp)

    # 搜索条
    $searchPanel = New-Object System.Windows.Forms.Panel
    $searchPanel.Dock = 'Top'
    $searchPanel.Height = 56
    $searchPanel.Padding = New-Object System.Windows.Forms.Padding(20, 4, 20, 12)
    $searchPanel.BackColor = $Script:ColorBg
    $form.Controls.Add($searchPanel)

    # 带边框的搜索框容器（比裸 TextBox 好看也更易点中）
    $searchWrap = New-Object System.Windows.Forms.Panel
    $searchWrap.Location = New-Object System.Drawing.Point(20, 4)
    $searchWrap.Size = New-Object System.Drawing.Size(460, 34)
    $searchWrap.BackColor = [System.Drawing.Color]::White
    $searchWrap.BorderStyle = 'FixedSingle'
    $searchPanel.Controls.Add($searchWrap)

    $lblIcon = New-Object System.Windows.Forms.Label
    $lblIcon.Text = '⌕'
    $lblIcon.AutoSize = $false
    $lblIcon.Size = New-Object System.Drawing.Size(26, 32)
    $lblIcon.Location = New-Object System.Drawing.Point(4, 0)
    $lblIcon.TextAlign = 'MiddleCenter'
    $lblIcon.Font = New-Font 13 'Regular'
    $lblIcon.ForeColor = $Script:ColorSub
    $lblIcon.BackColor = [System.Drawing.Color]::White
    $lblIcon.Cursor = [System.Windows.Forms.Cursors]::IBeam
    $searchWrap.Controls.Add($lblIcon)

    $txtSearch = New-Object System.Windows.Forms.TextBox
    $txtSearch.Location = New-Object System.Drawing.Point(30, 5)
    $txtSearch.Width = 420
    $txtSearch.Font = New-Font 10.5 'Regular'
    $txtSearch.BorderStyle = 'None'
    $txtSearch.BackColor = [System.Drawing.Color]::White
    $searchWrap.Controls.Add($txtSearch)

    $lblIcon.Add_Click({ $Script:SearchBox.Focus() })
    $searchWrap.Add_Click({ $Script:SearchBox.Focus() })

    $txtSearch.Add_TextChanged({ Update-Grid $Script:SearchBox.Text })
    $txtSearch.Add_KeyDown({
            if ($_.KeyCode -eq 'Escape') { $Script:SearchBox.Clear() }
        })

    # 搜索框旁的小筛选按钮
    $btnFilter = New-Object System.Windows.Forms.Button
    $btnFilter.Text = '筛选'
    $btnFilter.Size = New-Object System.Drawing.Size(78, 34)
    $btnFilter.Location = New-Object System.Drawing.Point(490, 4)
    Set-FlatButton $btnFilter $Script:ColorBg $Script:ColorText
    $btnFilter.Add_Click({ Show-FilterDialog })
    $searchPanel.Controls.Add($btnFilter)
    $Script:BtnFilter = $btnFilter

    # 列表
    $grid = New-Object System.Windows.Forms.DataGridView
    $grid.Dock = 'Fill'
    $grid.ReadOnly = $true
    $grid.AllowUserToAddRows = $false
    $grid.AllowUserToDeleteRows = $false
    $grid.AllowUserToResizeRows = $false
    $grid.RowHeadersVisible = $false
    $grid.SelectionMode = 'FullRowSelect'
    $grid.MultiSelect = $false
    $grid.AutoSizeColumnsMode = 'None'
    $grid.BorderStyle = 'FixedSingle'
    $grid.BackgroundColor = [System.Drawing.Color]::White
    $grid.GridColor = $Script:ColorLine
    $grid.EnableHeadersVisualStyles = $false
    $grid.ColumnHeadersHeight = 34
    $grid.ColumnHeadersDefaultCellStyle.BackColor = $Script:ColorSoft
    $grid.ColumnHeadersDefaultCellStyle.ForeColor = $Script:ColorSub
    $grid.ColumnHeadersDefaultCellStyle.Font = New-Font 9 'Regular'
    $grid.ColumnHeadersDefaultCellStyle.SelectionBackColor = $Script:ColorSoft
    $grid.ColumnHeadersDefaultCellStyle.SelectionForeColor = $Script:ColorSub
    $grid.DefaultCellStyle.Font = New-Font 9 'Regular'
    $grid.DefaultCellStyle.ForeColor = $Script:ColorText
    $grid.DefaultCellStyle.SelectionBackColor = [System.Drawing.Color]::FromArgb(232, 240, 254)
    $grid.DefaultCellStyle.SelectionForeColor = $Script:ColorText
    $grid.DefaultCellStyle.Padding = New-Object System.Windows.Forms.Padding(6, 0, 6, 0)
    $grid.RowTemplate.Height = 30
    $grid.AlternatingRowsDefaultCellStyle.BackColor = [System.Drawing.Color]::FromArgb(252, 252, 253)

    $wrap = New-Object System.Windows.Forms.Panel
    $wrap.Dock = 'Fill'
    $wrap.Padding = New-Object System.Windows.Forms.Padding(20, 0, 20, 8)
    $wrap.BackColor = $Script:ColorBg
    $wrap.Controls.Add($grid)
    $form.Controls.Add($wrap)

    # 底部操作区
    $footer = New-Object System.Windows.Forms.Panel
    $footer.Dock = 'Bottom'
    $footer.Height = 68
    $footer.BackColor = $Script:ColorBg
    $footer.Padding = New-Object System.Windows.Forms.Padding(20, 10, 20, 10)
    $form.Controls.Add($footer)

    # 固定停靠顺序：Fill 必须最先让位，否则会把顶部/底部区域吞掉
    $form.Controls.SetChildIndex($wrap, 0)
    $form.Controls.SetChildIndex($searchPanel, 1)
    $form.Controls.SetChildIndex($header, 2)
    $form.Controls.SetChildIndex($footer, 3)

    $btnAdd = New-Object System.Windows.Forms.Button
    $btnAdd.Text = '＋ 添加'
    $btnAdd.Size = New-Object System.Drawing.Size(112, 38)
    $btnAdd.Location = New-Object System.Drawing.Point(20, 12)
    Set-FlatButton $btnAdd $Script:ColorAccent ([System.Drawing.Color]::White)
    $footer.Controls.Add($btnAdd)

    $btnEdit = New-Object System.Windows.Forms.Button
    $btnEdit.Text = '修改值'
    $btnEdit.Size = New-Object System.Drawing.Size(88, 38)
    $btnEdit.Location = New-Object System.Drawing.Point(140, 12)
    Set-FlatButton $btnEdit $Script:ColorBg $Script:ColorText
    $footer.Controls.Add($btnEdit)

    $btnDel = New-Object System.Windows.Forms.Button
    $btnDel.Text = '删除'
    $btnDel.Size = New-Object System.Drawing.Size(74, 38)
    $btnDel.Location = New-Object System.Drawing.Point(236, 12)
    Set-FlatButton $btnDel $Script:ColorBg $Script:ColorDanger
    $footer.Controls.Add($btnDel)

    # 还原上一次改动：改错 Path 时的唯一退路
    $btnUndo = New-Object System.Windows.Forms.Button
    $btnUndo.Text = '↶ 还原上次'
    $btnUndo.Size = New-Object System.Drawing.Size(104, 38)
    $btnUndo.Location = New-Object System.Drawing.Point(316, 12)
    Set-FlatButton $btnUndo $Script:ColorBg $Script:ColorWarn
    $footer.Controls.Add($btnUndo)

    $btnApply = New-Object System.Windows.Forms.Button
    $btnApply.Text = '应用'
    $btnApply.Size = New-Object System.Drawing.Size(88, 38)
    $btnApply.Location = New-Object System.Drawing.Point(790, 12)
    $btnApply.Anchor = 'Top,Right'
    Set-FlatButton $btnApply $Script:ColorBg $Script:ColorText
    $footer.Controls.Add($btnApply)

    $status = New-Object System.Windows.Forms.Label
    $status.Text = '输入关键字可搜索；选中一行可修改或删除。'
    $status.AutoSize = $false
    $status.Size = New-Object System.Drawing.Size(400, 24)
    $status.Location = New-Object System.Drawing.Point(432, 12)
    $status.Anchor = 'Top,Left'
    $status.ForeColor = $Script:ColorSub
    $status.TextAlign = 'MiddleLeft'
    $footer.Controls.Add($status)

    $count = New-Object System.Windows.Forms.Label
    $count.Text = ''
    $count.AutoSize = $true
    $count.Location = New-Object System.Drawing.Point(432, 38)
    $count.ForeColor = $Script:ColorMuted
    $footer.Controls.Add($count)

    $Script:Form = $form
    $Script:Grid = $grid
    $Script:SearchBox = $txtSearch
    $Script:StatusLabel = $status
    $Script:CountLabel = $count
    $Script:BtnApply = $btnApply
    $Script:BtnEdit = $btnEdit
    $Script:BtnDel = $btnDel

    # 事件 ----
    $btnAdd.Add_Click({
            $r = Show-VarDialog -Title '添加环境变量'
            if ($null -eq $r) { return }
            try {
                if (-not (Test-PathValueSane -Name $r.Name -Value $r.Value)) { return }
                $exist = Get-OneVar -Name $r.Name -Scope $r.Scope
                if ($exist) {
                    $msg = "变量「$($r.Name)」已存在（$($r.Scope)级，当前值：$($exist.Value)）。`n`n要用新值覆盖吗？"
                    if ($r.Name -ieq 'Path') {
                        $msg = "「Path」已存在。直接覆盖会丢失原有的所有路径条目！`n`n确定要覆盖整个 Path 吗？`n`n（覆盖前的原值已自动备份，可用【还原上次】撤回）"
                    }
                    if ([System.Windows.Forms.MessageBox]::Show($msg, '已存在', 'YesNo', 'Warning') -ne 'Yes') { return }
                }
                if ($r.Scope -eq '系统') {
                    if (-not (Confirm-SystemWrite -Action '写入' -Name $r.Name -Value $r.Value)) { return }
                }
                Write-EnvVar -Name $r.Name -Value $r.Value -Scope $r.Scope
                Update-Grid $Script:SearchBox.Text
                Mark-Dirty ("已写入 $($r.Scope)变量 $($r.Name) —— 点【应用】让它生效")
            } catch {
                [System.Windows.Forms.MessageBox]::Show($_.Exception.Message, '写入失败', 'OK', 'Error') | Out-Null
            }
        })

    $btnEdit.Add_Click({
            $sel = Get-Selection
            if (-not $sel) {
                Show-Tip '请先在列表里选中一行。' $Script:ColorWarn
                return
            }
            if ($sel.Scope -eq '系统' -and -not $Script:IsAdmin) {
                Show-Tip '修改系统变量需要管理员权限。' $Script:ColorDanger
                return
            }
            $r = Show-VarDialog -Title '修改变量值' -NameValue $sel.Name -NameReadOnly -ValueValue $sel.Value -ScopeValue $sel.Scope
            if ($null -eq $r) { return }
            if (-not (Test-PathValueSane -Name $r.Name -Value $r.Value)) { return }
            if ($r.Scope -eq '系统') {
                $extra = ''
                if ($sel.Kind -eq '系统内置') { $extra = '注意：这是 Windows 内置变量，改错可能导致系统或程序无法正常运行。' }
                if (-not (Confirm-SystemWrite -Action '覆盖' -Name $r.Name -Value $r.Value -Extra $extra)) { return }
            }
            try {
                Write-EnvVar -Name $r.Name -Value $r.Value -Scope $r.Scope
                Update-Grid $Script:SearchBox.Text
                Mark-Dirty ("已更新 $($r.Name) —— 点【应用】让它生效")
            } catch {
                [System.Windows.Forms.MessageBox]::Show($_.Exception.Message, '修改失败', 'OK', 'Error') | Out-Null
            }
        })

    $btnDel.Add_Click({
            $sel = Get-Selection
            if (-not $sel) {
                Show-Tip '请先在列表里选中一行。' $Script:ColorWarn
                return
            }
            if ($sel.Scope -eq '系统' -and -not $Script:IsAdmin) {
                Show-Tip '删除系统变量需要管理员权限。' $Script:ColorDanger
                return
            }
            if ($sel.Kind -eq '系统内置') {
                $msg = "「$($sel.Name)」是 Windows 内置的系统变量，删除后可能造成系统或程序无法正常运行（例如 Path 被删会导致大部分命令失效）。`n`n如果确定删除，请点击「是」。"
                if ([System.Windows.Forms.MessageBox]::Show($msg, '高风险操作', 'YesNo', 'Warning') -ne 'Yes') { return }
                $again = [System.Windows.Forms.MessageBox]::Show("再确认一次：真的要删除系统内置变量「$($sel.Name)」吗？", '最后确认', 'YesNo', 'Warning')
                if ($again -ne 'Yes') { return }
            } else {
                $msg = "确定删除 $($sel.Scope)变量「$($sel.Name)」吗？`n`n当前值：$($sel.Value)"
                if ([System.Windows.Forms.MessageBox]::Show($msg, '确认删除', 'YesNo', 'Question') -ne 'Yes') { return }
                if ($sel.Scope -eq '系统') {
                    if (-not (Confirm-SystemWrite -Action '删除' -Name $sel.Name -Value '')) { return }
                }
            }
            try {
                Remove-EnvVar -Name $sel.Name -Scope $sel.Scope
                Update-Grid $Script:SearchBox.Text
                Mark-Dirty ("已删除 $($sel.Name) —— 点【应用】让它生效")
            } catch {
                [System.Windows.Forms.MessageBox]::Show($_.Exception.Message, '删除失败', 'OK', 'Error') | Out-Null
            }
        })

    $btnApply.Add_Click({ Do-Apply })

    $grid.Add_CellDoubleClick({
            if ($_.RowIndex -lt 0) { return }
            $Script:BtnEdit.PerformClick()
        })

    # 右键菜单：定位路径 / 改值 / 删除
    $ctx = New-Object System.Windows.Forms.ContextMenuStrip
    $ctx.Font = New-Font 9 'Regular'
    $ctx.ShowImageMargin = $false
    $miOpen = $ctx.Items.Add('打开文件所在位置')
    $miEdit = $ctx.Items.Add('修改值…')
    $miDel = $ctx.Items.Add('删除')
    $grid.ContextMenuStrip = $ctx

    $miOpen.Add_Click({
            $sel = Get-Selection
            if (-not $sel) { Show-Tip '请先在列表里选中一行。' $Script:ColorWarn; return }
            Open-VarLocation $sel.Value
        })
    $miEdit.Add_Click({ $Script:BtnEdit.PerformClick() })
    $miDel.Add_Click({ $Script:BtnDel.PerformClick() })

    $btnUndo.Add_Click({
            $list = @(Get-VarBackupList)
            if ($list.Count -eq 0) {
                Show-Tip '没有可还原的记录（还没改过任何变量）。' $Script:ColorWarn
                return
            }
            $last = $list[0]
            $what = if ($last.existed) {
                "把 $($last.scope) 变量「$($last.name)」恢复成原来的值：`n`n$($last.value)"
            } else {
                "删除 $($last.scope) 变量「$($last.name)」（这次改动前它本来不存在）"
            }
            $msg = "将要还原 [$($last.time)] 的那次改动（$($last.action)）：`n`n$what`n`n继续吗？"
            if ([System.Windows.Forms.MessageBox]::Show($msg, '还原上次改动', 'YesNo', 'Question') -ne 'Yes') { return }
            try {
                $info = Undo-LastVarChange
                Update-Grid $Script:SearchBox.Text
                Mark-Dirty "已还原：$info —— 点【应用】让它生效"
            } catch {
                [System.Windows.Forms.MessageBox]::Show($_.Exception.Message, '还原失败', 'OK', 'Error') | Out-Null
            }
        })

    $grid.Add_CellMouseDown({
            if ($_.Button -ne [System.Windows.Forms.MouseButtons]::Right) { return }
            if ($_.RowIndex -lt 0) { return }
            $Script:Grid.ClearSelection()
            $Script:Grid.Rows[$_.RowIndex].Selected = $true
            $Script:Grid.CurrentCell = $Script:Grid.Rows[$_.RowIndex].Cells[0]
        })

    $form.Add_Shown({
            Update-Grid ''
            Set-CueText -Control $Script:SearchBox -Text '搜索变量名或值…'
            $Script:SearchBox.Focus()
            $Script:Grid.ClearSelection()
        })

    $form
}

# ---------------- 启动 ----------------

$Script:IsAdmin = Test-IsAdmin
$Script:Form = New-MainForm

[void][System.Windows.Forms.Application]::Run($Script:Form)
