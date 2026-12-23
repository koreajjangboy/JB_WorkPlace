# JB WorkPlace 서버(백엔드 8000, 프런트엔드 5173)를 창 없이 백그라운드로 실행한다.
#
# Claude 앱의 터미널 탭이나 미리보기에서 띄우면 앱이 새로 고쳐질 때 함께 꺼진다.
# 여기서는 WMI(Win32_Process.Create)로 띄워서 이 스크립트를 실행한 프로그램과 상관없이 계속 돈다.
#
#   powershell -ExecutionPolicy Bypass -File scripts\wp.ps1 start     # 꺼진 서버만 실행
#   powershell -ExecutionPolicy Bypass -File scripts\wp.ps1 stop      # 둘 다 중지
#   powershell -ExecutionPolicy Bypass -File scripts\wp.ps1 restart   # 둘 다 다시 실행
#   powershell -ExecutionPolicy Bypass -File scripts\wp.ps1 status
#   ... restart backend   처럼 서버 이름을 붙이면 그 서버만 다룬다.
#
# 로그: %USERPROFILE%\.jb_workplace\logs\backend.log, frontend.log (실행할 때마다 새로 쓴다)

param(
    [ValidateSet("start", "stop", "restart", "status")]
    [string]$Action = "start",
    [ValidateSet("all", "backend", "frontend")]
    [string]$Server = "all"
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$LogDir = Join-Path $env:USERPROFILE ".jb_workplace\logs"
New-Item -ItemType Directory -Force $LogDir | Out-Null

$Servers = [ordered]@{
    backend  = @{ Port = 8000; Dir = "backend";  Cmd = "set PYTHONIOENCODING=utf-8&& uv run jb-workplace" }
    frontend = @{ Port = 5173; Dir = "frontend"; Cmd = "npm run dev" }
}
$Names = if ($Server -eq "all") { @($Servers.Keys) } else { @($Server) }

function Get-ListenPid([int]$Port) {
    $c = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($c) { return [int]$c.OwningProcess }
    return $null
}

function Get-PidFile([string]$Name) { Join-Path $LogDir "$Name.pid" }

function Start-WpServer([string]$Name) {
    $s = $Servers[$Name]
    if (Get-ListenPid $s.Port) { Write-Output "$Name : 이미 실행 중 (포트 $($s.Port))"; return }
    $dir = Join-Path $Root $s.Dir
    $log = Join-Path $LogDir "$Name.log"
    $cmd = "cmd.exe /d /c `"cd /d `"$dir`" && $($s.Cmd) > `"$log`" 2>&1`""
    $startup = New-CimInstance -ClassName Win32_ProcessStartup -ClientOnly -Property @{ ShowWindow = [uint16]0 }
    $r = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{
        CommandLine = $cmd; CurrentDirectory = $dir; ProcessStartupInformation = $startup
    }
    if ($r.ReturnValue -ne 0) { throw "$Name 실행 실패 (Win32_Process.Create = $($r.ReturnValue))" }
    Set-Content -Path (Get-PidFile $Name) -Value $r.ProcessId -Encoding ascii
    for ($i = 0; $i -lt 60; $i++) {
        if (Get-ListenPid $s.Port) { Write-Output "$Name : 실행함 (포트 $($s.Port), 로그 $log)"; return }
        Start-Sleep -Seconds 1
    }
    Write-Output "$Name : 60초 안에 포트 $($s.Port)이 열리지 않았습니다. 로그를 확인하세요: $log"
}

function Stop-WpServer([string]$Name) {
    $s = $Servers[$Name]
    $pidFile = Get-PidFile $Name
    if (Test-Path $pidFile) {
        $root = [int](Get-Content $pidFile -Raw).Trim()
        if (Get-Process -Id $root -ErrorAction SilentlyContinue) { taskkill /PID $root /T /F | Out-Null }
        Remove-Item $pidFile -Force
    }
    # 다른 방법(터미널 탭, 미리보기)으로 띄운 서버도 끈다: 포트를 쥔 프로세스와 같은 이름의 부모까지
    $listen = Get-ListenPid $s.Port
    if ($listen) {
        $target = $listen
        $parent = (Get-CimInstance Win32_Process -Filter "ProcessId=$listen").ParentProcessId
        $p = Get-CimInstance Win32_Process -Filter "ProcessId=$parent" -ErrorAction SilentlyContinue
        if ($p -and $p.Name -eq (Get-Process -Id $listen).ProcessName + ".exe") { $target = $parent }
        taskkill /PID $target /T /F | Out-Null
    }
    for ($i = 0; $i -lt 10 -and (Get-ListenPid $s.Port); $i++) { Start-Sleep -Seconds 1 }
    if (Get-ListenPid $s.Port) { Write-Output "$Name : 포트 $($s.Port)이 아직 열려 있습니다" }
    else { Write-Output "$Name : 중지함" }
}

foreach ($n in $Names) {
    switch ($Action) {
        "start"   { Start-WpServer $n }
        "stop"    { Stop-WpServer $n }
        "restart" { Stop-WpServer $n; Start-WpServer $n }
        "status"  {
            $p = Get-ListenPid $Servers[$n].Port
            if ($p) { Write-Output "$n : 실행 중 (포트 $($Servers[$n].Port), PID $p)" } else { Write-Output "$n : 꺼져 있음" }
        }
    }
}
