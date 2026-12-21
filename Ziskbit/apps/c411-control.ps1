param(
    [ValidateSet('start','stop','pause','resume','restart','config','dashboard','logs')]
    [string]$Action = 'dashboard'
)
$ErrorActionPreference = 'Stop'
$configPath = Join-Path $env:LOCALAPPDATA 'Ziskbit\c411-service.json'
$servicePath = Join-Path $PSScriptRoot 'c411-service.py'
$logPath = Join-Path $env:TEMP 'ziskbit-c411-service.log'

function Get-Python {
    $root = ''
    if (Test-Path -LiteralPath $configPath) {
        $root = [string](Get-Content -LiteralPath $configPath -Raw | ConvertFrom-Json).install_dir
    }
    @(
        (Join-Path $root 'runtime\Python\python.exe'),
        (Join-Path $env:LOCALAPPDATA 'Programs\Python\Python312\python.exe'),
        ((Get-Command python.exe -ErrorAction SilentlyContinue).Source)
    ) | Where-Object { $_ -and (Test-Path -LiteralPath $_) } | Select-Object -First 1
}
function Dechiffrer-Token {
    param([string]$Token)
    if ($Token -notlike 'dpapi:*') { return $Token }
    # Le jeton est stocké chiffré (DPAPI) : on le déchiffre avec securite.py.
    $python = Get-Python
    if (-not $python) { throw 'Python introuvable pour déchiffrer le jeton C411.' }
    $env:ZISKBIT_APPS = $PSScriptRoot
    $code = "import os,sys;sys.path.insert(0,os.environ['ZISKBIT_APPS']);import securite;print(securite.dechiffrer_secret(sys.argv[1]))"
    return (& $python -c $code $Token)
}
function Read-Config {
    if (-not (Test-Path -LiteralPath $configPath)) {
        throw "C411 n'est pas configuré. Lance d'abord Configurer C411."
    }
    $cfg = Get-Content -LiteralPath $configPath -Raw | ConvertFrom-Json
    if (-not $cfg.token -or -not $cfg.port -or -not $cfg.install_dir) {
        throw 'Configuration C411 incomplète.'
    }
    $cfg.token = Dechiffrer-Token $cfg.token
    return $cfg
}
function Get-Status {
    param($Cfg)
    try { return Invoke-RestMethod -Uri "http://127.0.0.1:$($Cfg.port)/status" -TimeoutSec 2 }
    catch { return $null }
}
function Send-Action {
    param($Cfg,[string]$Name)
    $headers = @{ 'X-Ziskbit-Token' = [string]$Cfg.token }
    try {
        Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:$($Cfg.port)/action/$Name" -Headers $headers -TimeoutSec 5 | Out-Null
    } catch {
        throw "Action '$Name' refusée par le service (jeton invalide ou service en panne)."
    }
}
function Stop-Process-Service {
    # Filet de sécurité : tue les processus Python qui exécutent c411-service.py,
    # y compris un « zombie » dont le jeton en mémoire ne correspond plus.
    $proc = @(Get-CimInstance Win32_Process -Filter "Name='python.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -like '*c411-service.py*' })
    foreach ($p in $proc) { Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue }
    return $proc.Count
}
function Arret-Service {
    # Arrêt propre via l'API ; à défaut, arrêt forcé du processus.
    param($Cfg)
    try { Send-Action $Cfg 'arret' } catch { Stop-Process-Service | Out-Null }
    $stopped = $false
    for ($i=0; $i -lt 30; $i++) { Start-Sleep -Milliseconds 500; if (-not (Get-Status $Cfg)) { $stopped=$true; break } }
    if (-not $stopped) {
        Stop-Process-Service | Out-Null
        for ($i=0; $i -lt 20; $i++) { Start-Sleep -Milliseconds 500; if (-not (Get-Status $Cfg)) { $stopped=$true; break } }
    }
    if (-not $stopped) { throw "Le service C411 ne s'est pas arrêté." }
}
function Start-Service {
    param($Cfg)
    $status = Get-Status $Cfg
    if ($status) {
        if ($status.state -notin @('erreur', 'configuration_incomplete')) { return }
        # Le service répond mais le moteur est en panne : on l'arrête (proprement
        # ou de force) puis on le relance.
        Arret-Service $Cfg
    }
    if (-not (Test-Path -LiteralPath $servicePath)) { throw "Service Ziskbit introuvable : $servicePath" }
    $root = [string]$Cfg.install_dir
    if (-not (Test-Path -LiteralPath (Join-Path $root 'c411_autodl.py'))) { throw "Installation c411-autodl introuvable : $root" }
    $python = Get-Python
    if (-not $python) { throw 'Python 3.12 est introuvable.' }
    Start-Process -FilePath $python -ArgumentList ('"{0}"' -f $servicePath) -WorkingDirectory $root -WindowStyle Hidden | Out-Null
    for ($i=0; $i -lt 20; $i++) {
        Start-Sleep -Milliseconds 500
        if (Get-Status $Cfg) { return }
    }
    throw "Le service ne répond pas. Consulte le journal : $logPath"
}
try {
    if ($Action -eq 'config') {
        $configScript = Join-Path $PSScriptRoot 'c411-configurer.ps1'
        if (-not (Test-Path -LiteralPath $configScript)) { throw "Configurateur introuvable : $configScript" }
        Start-Process powershell.exe -ArgumentList ('-NoProfile -ExecutionPolicy Bypass -STA -File "{0}"' -f $configScript)
        exit 0
    }
    if ($Action -eq 'logs') {
        if (Test-Path -LiteralPath $logPath) { Start-Process notepad.exe -ArgumentList ('"{0}"' -f $logPath) }
        else { [System.Windows.Forms.MessageBox]::Show('Aucun journal C411 disponible.','Ziskbit - C411') | Out-Null }
        exit 0
    }
    $cfg = Read-Config
    switch ($Action) {
        'start' { Start-Service $cfg }
        'stop' { Arret-Service $cfg }
        'pause' { Send-Action $cfg 'pause' }
        'resume' { Send-Action $cfg 'reprise' }
        'restart' {
            if (Get-Status $cfg) { Arret-Service $cfg }
            Start-Service $cfg
        }
        'dashboard' { Start-Process "http://127.0.0.1:$($cfg.port)/" }
    }
} catch {
    Add-Type -AssemblyName System.Windows.Forms
    [System.Windows.Forms.MessageBox]::Show($_.Exception.Message,'Ziskbit - C411','OK','Error') | Out-Null
    exit 1
}
