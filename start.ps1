# 日程管理系统启动脚本
# 检测本机是否已运行本项目，并提供启动 / 关闭两个选择。
#
# 用法：
#   .\start.ps1               交互菜单（默认）
#   .\start.ps1 -Action status   仅查看状态
#   .\start.ps1 -Action start    启动（已在运行则提示）
#   .\start.ps1 -Action stop     关闭（未运行则提示）
#   .\start.ps1 -Port 5050       指定端口（默认 5000 或环境变量 SCHEDULE_PORT）
#
# 也可双击同目录的「启动.bat」。

[CmdletBinding()]
param(
    [ValidateSet('menu', 'status', 'start', 'stop')]
    [string]$Action = 'menu',
    [int]$Port = 0,
    [int]$StartTimeoutSeconds = 40
)

$ErrorActionPreference = 'Stop'

$ProjectRoot = $PSScriptRoot
$AppPath = Join-Path $ProjectRoot 'app.py'
$RunDir = Join-Path $ProjectRoot '.run'
$LogDir = Join-Path $ProjectRoot 'logs'
$StateFile = Join-Path $RunDir 'server.json'

if ($Port -le 0) {
    if ($env:SCHEDULE_PORT -match '^\d+$') { $Port = [int]$env:SCHEDULE_PORT } else { $Port = 5000 }
}
$BaseUrl = "http://127.0.0.1:$Port"
$LockPath = Join-Path $RunDir ("server-" + $Port + ".lock")
$PidPath = Join-Path $RunDir ("server-" + $Port + ".pid")
$PyCachePath = Join-Path $RunDir "pythonw.txt"

$ColorTitle = 'Cyan'
$ColorOk = 'Green'
$ColorWarn = 'Yellow'
$ColorErr = 'Red'
$ColorMuted = 'DarkGray'

# ---------------------------------------------------------------- 工具

function Write-Line {
    param([string]$Text = '', [string]$Color = 'Gray')
    Write-Host $Text -ForegroundColor $Color
}

function Get-ListenerPid {
    param([int]$LocalPort)
    try {
        $conn = Get-NetTCPConnection -LocalPort $LocalPort -State Listen -ErrorAction Stop |
            Select-Object -First 1
        if ($conn) { return [int]$conn.OwningProcess }
    } catch {
        # Get-NetTCPConnection 不可用时回退 netstat
    }
    try {
        $lines = netstat -ano -p TCP | Select-String -Pattern "LISTENING\s+(\d+)\s*$"
        foreach ($line in $lines) {
            $text = $line.ToString()
            if ($text -match "[:\.]$LocalPort\s") {
                return [int]$line.Matches[0].Groups[1].Value
            }
        }
    } catch {
    }
    return $null
}

function Get-ProcessCommandLine {
    param([int]$ProcId)
    try {
        $proc = Get-CimInstance Win32_Process -Filter "ProcessId = $ProcId" -ErrorAction Stop
        if ($proc) { return [string]$proc.CommandLine }
    } catch {
    }
    return $null
}

function Test-Health {
    param([string]$Url, [int]$TimeoutSec = 2)
    try {
        $response = Invoke-WebRequest -Uri "$Url/healthz" -UseBasicParsing -TimeoutSec $TimeoutSec
        return ($response.StatusCode -eq 200 -and $response.Content -match '"status"\s*:\s*"ok"')
    } catch {
        return $false
    }
}

function Test-OwnServer {
    param([int]$ProcId)
    if (-not $ProcId) { return $false }
    $cmd = Get-ProcessCommandLine -ProcId $ProcId
    if (-not $cmd) { return $false }
    $normalizedCmd = $cmd -replace '/', '\'
    $normalizedRoot = $ProjectRoot -replace '/', '\'
    if ($normalizedCmd -like "*$normalizedRoot*") { return $true }
    if ($normalizedCmd -match 'app\.py') {
        return (Test-Health -Url $BaseUrl)
    }
    return $false
}

function Read-State {
    if (-not (Test-Path $StateFile)) { return $null }
    try {
        return Get-Content $StateFile -Raw -Encoding UTF8 | ConvertFrom-Json
    } catch {
        return $null
    }
}

function Save-State {
    param([int]$ProcId, [int]$LocalPort, [string]$LogPath, [string]$PythonExe)
    if (-not (Test-Path $RunDir)) { New-Item -ItemType Directory -Path $RunDir -Force | Out-Null }
    $state = [pscustomobject]@{
        pid       = $ProcId
        port      = $LocalPort
        url       = "http://127.0.0.1:$LocalPort"
        startedAt = (Get-Date).ToString('o')
        log       = $LogPath
        python    = $PythonExe
        root      = $ProjectRoot
    }
    $state | ConvertTo-Json | Set-Content -Path $StateFile -Encoding UTF8
}

function Remove-State {
    if (Test-Path $StateFile) { Remove-Item $StateFile -Force -ErrorAction SilentlyContinue }
}

function Get-PythonEnvironment {
    # 返回可用解释器；同目录存在 pythonw.exe 时优先用它做无窗口后台运行
    $candidates = New-Object System.Collections.Generic.List[string]
    $venvPython = Join-Path $ProjectRoot 'venv\Scripts\python.exe'
    if (Test-Path $venvPython) { $candidates.Add($venvPython) }
    foreach ($name in @('python', 'py')) {
        $cmd = Get-Command $name -ErrorAction SilentlyContinue
        if ($cmd -and $cmd.Source) { $candidates.Add($cmd.Source) }
    }

    # 逐个探测依赖，venv 未装依赖时自动回退到系统 Python
    $previous = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        foreach ($candidate in $candidates) {
            $probe = & $candidate -c "import flask, flask_sqlalchemy, flask_login" 2>&1
            if ($LASTEXITCODE -eq 0) {
                $windowless = $null
                $dir = Split-Path $candidate -Parent
                if ($dir) {
                    $candidateW = Join-Path $dir 'pythonw.exe'
                    if (Test-Path $candidateW) { $windowless = $candidateW }
                }
                return [pscustomobject]@{
                    Python  = $candidate
                    PythonW = $windowless
                }
            }
        }
    } finally {
        $ErrorActionPreference = $previous
    }
    return $null
}


# ---------------------------------------------------------------- 状态

function Get-ServerStatus {
    $state = Read-State
    $listenerPid = Get-ListenerPid -LocalPort $Port
    $healthy = Test-Health -Url $BaseUrl

    $result = [pscustomobject]@{
        Running       = $false
        Pid           = $null
        Port          = $Port
        Url           = $BaseUrl
        Healthy       = $healthy
        PortOccupied  = [bool]$listenerPid
        ForeignPort   = $false
        StartedAt     = $null
        Log           = $null
        Python        = $null
        Source        = $null
    }

    if ($state -and $state.pid -and [int]$state.port -eq $Port) {
        $proc = Get-Process -Id ([int]$state.pid) -ErrorAction SilentlyContinue
        if ($proc -and (Test-OwnServer -ProcId ($proc.Id))) {
            $result.Running = $true
            $result.Pid = $proc.Id
            $result.StartedAt = $state.startedAt
            $result.Log = $state.log
            $result.Python = $state.python
            $result.Source = '记录文件'
            return $result
        }
    }

    if ($listenerPid) {
        if (Test-OwnServer -ProcId $listenerPid) {
            $result.Running = $true
            $result.Pid = $listenerPid
            $result.Source = '端口探测'
            return $result
        }
        if ($healthy) {
            # 端口是别的进程，但 /healthz 是本项目的响应（例如反向代理）
            $result.Running = $true
            $result.Pid = $listenerPid
            $result.Source = '健康检查'
            return $result
        }
        $result.ForeignPort = $true
    }

    if ($healthy) {
        $result.Running = $true
        $result.Source = '健康检查'
    }
    return $result
}

function Show-Status {
    param($Status)
    Write-Line ''
    Write-Line '=== 日程管理系统 ===' $ColorTitle
    Write-Line ("目录  : " + $ProjectRoot) $ColorMuted
    Write-Line ("地址  : " + $Status.Url) $ColorMuted
    Write-Line ("端口  : " + $Status.Port) $ColorMuted

    if ($Status.Running) {
        $pidText = if ($Status.Pid) { [string]$Status.Pid } else { '未知' }
        Write-Line ("状态  : 运行中（PID " + $pidText + "）") $ColorOk
        if ($Status.StartedAt) {
            $started = $null
            try { $started = ([datetime]$Status.StartedAt).ToLocalTime().ToString('yyyy-MM-dd HH:mm:ss') } catch { }
            if ($started) { Write-Line ("启动于: " + $started) $ColorMuted }
        }
        if ($Status.Log) { Write-Line ("日志  : " + $Status.Log) $ColorMuted }
        if ($Status.Python) {
            if ($Status.Python -match 'pythonw\.exe$') {
                Write-Line '窗口  : 后台静默（无控制台）' $ColorMuted
            } else {
                Write-Line '窗口  : 后台运行（控制台已隐藏）' $ColorMuted
            }
        }
        if (-not $Status.Healthy) {
            Write-Line '提示  : 进程存在但健康检查未通过，可尝试关闭后重新启动。' $ColorWarn
        }
    } elseif ($Status.ForeignPort) {
        Write-Line ("状态  : 端口 " + $Status.Port + " 被其他程序占用，本项目未运行") $ColorWarn
    } else {
        Write-Line '状态  : 未运行' $ColorWarn
    }
    Write-Line ''
}

# ---------------------------------------------------------------- 启动 / 关闭

function Start-Server {
    $status = Get-ServerStatus
    if ($status.Running) {
        Write-Line ''
        Write-Line ("项目已在运行（PID " + $status.Pid + "）：" + $status.Url) $ColorWarn
        Write-Line '无需重复启动。需要重启请先选择关闭。' $ColorMuted
        return 0
    }
    if ($status.ForeignPort) {
        Write-Line ''
        Write-Line ("端口 " + $Port + " 已被其他程序占用，无法启动。") $ColorErr
        Write-Line '可改用其他端口：.\start.ps1 -Port 5050' $ColorMuted
        return 1
    }

    $envInfo = Get-PythonEnvironment
    if (-not $envInfo) {
        Write-Line ''
        Write-Line '未找到可用 Python 环境（需要能 import flask）。' $ColorErr
        Write-Line '请先安装依赖：' $ColorMuted
        Write-Line '  pip install -r requirements.txt' $ColorMuted
        Write-Line '或使用虚拟环境：' $ColorMuted
        Write-Line '  python -m venv venv; .\venv\Scripts\pip install -r requirements.txt' $ColorMuted
        return 1
    }

    if (-not (Test-Path $LogDir)) { New-Item -ItemType Directory -Path $LogDir -Force | Out-Null }
    $env:SCHEDULE_PORT = [string]$Port

    # 应用日志（含请求记录）由 app.py 写入，按 5MB 轮转
    $appLogPath = Join-Path $LogDir ("server-" + $Port + ".log")
    $env:SCHEDULE_LOG_FILE = $appLogPath
    # 实例锁与 PID：供批处理用文件锁在几毫秒内判断是否在运行
    $env:SCHEDULE_LOCK_FILE = $LockPath
    $env:SCHEDULE_PID_FILE = $PidPath

    # 预检：先确认 app 模块能被导入，导入错误直接显示在窗口里，便于排查
    Write-Line ''
    Write-Line '正在检查运行环境…' $ColorMuted
    $previous = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    Push-Location $ProjectRoot
    try {
        $probe = & $envInfo.Python -c "import app" 2>&1
        $probeCode = $LASTEXITCODE
    } finally {
        Pop-Location
        $ErrorActionPreference = $previous
    }
    if ($probeCode -ne 0) {
        Write-Line '应用无法导入，启动已取消。' $ColorErr
        $probe | Select-Object -Last 15 | ForEach-Object { Write-Line ([string]$_) $ColorMuted }
        return 1
    }

    # 候选解释器：pythonw 优先（无控制台，彻底静默），失败再退回 python（隐藏窗口）
    $attempts = New-Object System.Collections.Generic.List[object]
    if ($envInfo.PythonW) {
        $attempts.Add([pscustomobject]@{ Exe = $envInfo.PythonW; Silent = $true; Tag = 'w' })
    }
    $attempts.Add([pscustomobject]@{ Exe = $envInfo.Python; Silent = $false; Tag = 'c' })

    $lastError = $null
    foreach ($attempt in $attempts) {
        Write-Line ''
        Write-Line ("解释器： " + $attempt.Exe) $ColorMuted
        Write-Line ("端口 " + $Port + "，日志 " + $appLogPath) $ColorMuted
        if ($attempt.Silent) {
            Write-Line '运行方式：后台静默（无控制台窗口）' $ColorMuted
        } else {
            Write-Line '运行方式：后台运行（控制台窗口已隐藏）' $ColorMuted
        }

        # 用 ShellExecute 启动：不继承调用方的管道/控制台句柄，窗口隐藏，PID 仍可取
        $startInfo = New-Object System.Diagnostics.ProcessStartInfo
        $startInfo.FileName = $attempt.Exe
        $startInfo.Arguments = '-u "' + $AppPath + '"'
        $startInfo.WorkingDirectory = $ProjectRoot
        $startInfo.UseShellExecute = $true
        $startInfo.WindowStyle = [System.Diagnostics.ProcessWindowStyle]::Hidden
        $proc = [System.Diagnostics.Process]::Start($startInfo)

        $deadline = (Get-Date).AddSeconds($StartTimeoutSeconds)
        $ready = $false
        while ((Get-Date) -lt $deadline) {
            Start-Sleep -Milliseconds 700
            if ($proc.HasExited) { break }
            if (Test-Health -Url $BaseUrl) { $ready = $true; break }
        }

        if ($ready) {
            Save-State -ProcId $proc.Id -LocalPort $Port -LogPath $appLogPath -PythonExe $attempt.Exe
            # 记下可用解释器，供「静默启动.bat」下次直接启动，不再探测环境
            if (-not (Test-Path $RunDir)) { New-Item -ItemType Directory -Path $RunDir -Force | Out-Null }
            [IO.File]::WriteAllText($PyCachePath, $attempt.Exe, (New-Object System.Text.UTF8Encoding($false)))
            Write-Line ''
            Write-Line ("启动成功，PID " + $proc.Id + "（后台静默运行）") $ColorOk
            Write-Line ("访问地址： " + $BaseUrl) $ColorOk
            Write-Line ("运行日志： " + $appLogPath) $ColorMuted
            Write-Line '本窗口可直接关闭，服务不会随窗口退出。' $ColorMuted
            Write-Line '关闭服务：在本窗口选择 2，或执行 .\start.ps1 -Action stop' $ColorMuted
            return 0
        }

        $lastError = @{ Exe = $attempt.Exe; Exited = $proc.HasExited }
        if (-not $proc.HasExited) {
            Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue
        }
        Write-Line ''
        Write-Line ("用 " + (Split-Path $attempt.Exe -Leaf) + " 启动未成功，换下一种方式。") $ColorWarn
    }

    Write-Line ''
    Write-Line '启动失败。' $ColorErr
    if (Test-Path $appLogPath) {
        $tail = Get-Content $appLogPath -Tail 12 -ErrorAction SilentlyContinue
        if ($tail) {
            Write-Line '--- 应用日志（末尾 12 行） ---' $ColorWarn
            $tail | ForEach-Object { Write-Line ([string]$_) $ColorMuted }
        }
    }
    Write-Line '仍未找到原因时，可在项目目录运行 python app.py 查看完整错误输出。' $ColorMuted
    Remove-State
    return 1
}

function Stop-Server {
    $status = Get-ServerStatus
    if (-not $status.Running) {
        Write-Line ''
        if ($status.ForeignPort) {
            Write-Line ("端口 " + $Port + " 上是其他程序，不是本项目，已跳过。") $ColorWarn
        } else {
            Write-Line '当前没有运行中的实例。' $ColorWarn
        }
        Remove-State
        return 0
    }

    if (-not $status.Pid) {
        Write-Line ''
        Write-Line '检测到服务在运行，但找不到对应进程，无法关闭。' $ColorErr
        Write-Line '请检查是否有代理或其他方式托管本项目。' $ColorMuted
        return 1
    }

    Write-Line ''
    Write-Line ("正在关闭 PID " + $status.Pid + " ...") $ColorMuted
    try {
        Stop-Process -Id $status.Pid -Force -ErrorAction Stop
    } catch {
        Write-Line ("关闭失败：" + $_.Exception.Message) $ColorErr
        return 1
    }

    $deadline = (Get-Date).AddSeconds(10)
    while ((Get-Date) -lt $deadline) {
        Start-Sleep -Milliseconds 400
        if (-not (Get-ListenerPid -LocalPort $Port)) { break }
    }

    if (Get-ListenerPid -LocalPort $Port) {
        Write-Line ("进程已结束，但端口 " + $Port + " 仍在监听，请稍等后重试。") $ColorWarn
        return 1
    }

    Remove-State
    if (Test-Path $PidPath) { Remove-Item $PidPath -Force -ErrorAction SilentlyContinue }
    Write-Line '已关闭。' $ColorOk
    return 0
}

# ---------------------------------------------------------------- 菜单

function Show-Menu {
    if ([Console]::IsInputRedirected) {
        # 管道/自动化环境无法交互，只输出状态并给出参数用法，避免卡住
        Show-Status -Status (Get-ServerStatus)
        Write-Line '当前为非交互环境，请使用参数：' $ColorMuted
        Write-Line '  .\start.ps1 -Action start   启动' $ColorMuted
        Write-Line '  .\start.ps1 -Action stop    关闭' $ColorMuted
        Write-Line '  .\start.ps1 -Action status  查看状态' $ColorMuted
        return 0
    }

    while ($true) {
        $status = Get-ServerStatus
        Show-Status -Status $status

        if ($status.Running) {
            Write-Line '  1) 启动项目      （已在运行，不可用）' $ColorMuted
            Write-Line '  2) 关闭项目' 'White'
        } else {
            Write-Line '  1) 启动项目' 'White'
            Write-Line '  2) 关闭项目      （当前未运行，不可用）' $ColorMuted
        }
        Write-Line '  Q) 退出' $ColorMuted
        Write-Line ''
        Write-Line '提示：本窗口只用于选择操作，服务在后台静默运行，关闭本窗口不会停止服务。' $ColorMuted

        $choice = Read-Host '请选择'
        if ($null -eq $choice) { return 0 }

        switch ($choice.Trim().ToUpperInvariant()) {
            '1' {
                Start-Server | Out-Null
                Read-Host '按回车返回' | Out-Null
            }
            '2' {
                Stop-Server | Out-Null
                Read-Host '按回车返回' | Out-Null
            }
            'Q' { return 0 }
            '' { }
            default { Write-Line '无效的选择，请输入 1、2 或 Q。' $ColorWarn; Start-Sleep -Milliseconds 700 }
        }
    }
}

# ---------------------------------------------------------------- 入口

switch ($Action) {
    'status' {
        $status = Get-ServerStatus
        Show-Status -Status $status
        if ($status.Running) { exit 0 } else { exit 2 }
    }
    'start' {
        $code = Start-Server
        exit $code
    }
    'stop' {
        $code = Stop-Server
        exit $code
    }
    default {
        $code = Show-Menu
        exit $code
    }
}
