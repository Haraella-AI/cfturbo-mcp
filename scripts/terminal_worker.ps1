#requires -Version 7.2
<#
Interactive Windows Terminal worker for CFturbo.

The worker must be the script executing in the top-level PowerShell process of
a visible Windows Terminal tab. CFturbo is then launched directly by that
PowerShell process. Python -> CFturbo and Python -> pwsh -> CFturbo were both
rejected by the installed CFturbo license with "Fatal license error (#3/-101)".

Use `-Once -ExitHost` for on-demand operation: it handles one pending request,
then closes the interactive PowerShell/Windows Terminal window. The MCP
server reports this command and never launches a terminal by itself because
programmatically created terminals were rejected by the CFturbo license.
For candidate-evaluation batches, non-final requests carry `drain_grace_s`;
the one-shot worker waits that long for the next queued request before closing.

This is a narrow file-spool executor, not a generic shell: only two typed
requests are accepted and all paths must be inside <StateDir>\jobs.
#>
param(
    [Parameter(Mandatory = $true)][string]$StateDir,
    [string]$CFTurboExe = 'C:\Program Files\CFturbo 2026.2.2\CFturbo.exe',
    [int]$PollMilliseconds = 150,
    # On-demand mode: process exactly this request id and let PowerShell exit
    # (Windows Terminal then closes the one-shot window).
    [switch]$Once,
    [string]$RequestId = '',
    [int]$WaitForRequestSeconds = 20,
    [int]$StartupDelayMilliseconds = 0,
    # Only used by the Windows Terminal launcher (-NoExit interactive host).
    [switch]$ExitHost
)

$ErrorActionPreference = 'Stop'
$utf8 = [System.Text.UTF8Encoding]::new($false)
$protocol = 1
$StateDir = [IO.Path]::GetFullPath($StateDir)
$CFTurboExe = [IO.Path]::GetFullPath($CFTurboExe)
$terminalRoot = Join-Path $StateDir 'runtime\terminal'
$requestsDir = Join-Path $terminalRoot 'requests'
$responsesDir = Join-Path $terminalRoot 'responses'
$processingDir = Join-Path $terminalRoot 'processing'
$workerFile = Join-Path $terminalRoot 'worker.json'
$jobsRoot = [IO.Path]::GetFullPath((Join-Path $StateDir 'jobs'))
foreach ($dir in @($terminalRoot, $requestsDir, $responsesDir, $processingDir)) {
    [void][IO.Directory]::CreateDirectory($dir)
}

# One OS mutex per state directory guarantees there can never be two live
# workers, even if two Windows Terminal prompts start at the same instant.
$mutexHash = [Convert]::ToHexString(
    [Security.Cryptography.SHA256]::HashData($utf8.GetBytes($StateDir.ToLowerInvariant()))
).Substring(0, 32)
$script:instanceMutex = $null
$createdNew = $false
$script:instanceMutex = [Threading.Mutex]::new($false, "CFturboTerminalWorker_$mutexHash", [ref]$createdNew)
if (-not $createdNew) {
    Write-Host '[terminal-worker] another live worker already owns this state directory; refusing duplicate'
    $script:instanceMutex.Dispose()
    $script:instanceMutex = $null
    exit 3
}

$script:workerId = "twp_${PID}_$([Convert]::ToHexString([Security.Cryptography.RandomNumberGenerator]::GetBytes(3)).ToLowerInvariant())"
$script:startedAt = [DateTime]::UtcNow.ToString('o')
$script:workerState = 'idle'
$script:busyRequest = $null
$script:lastBeat = [DateTime]::MinValue
$allowed = @('cfturbo.batch_update', 'cfturbo.export')

function Write-JsonAtomic([string]$Path, $Value) {
    $tmp = "$Path.$([Guid]::NewGuid().ToString('N')).tmp"
    try {
        [IO.File]::WriteAllText($tmp, ($Value | ConvertTo-Json -Depth 8 -Compress), $utf8)
        [IO.File]::Move($tmp, $Path, $true)
    } catch {
        Remove-Item -LiteralPath $tmp -Force -ErrorAction SilentlyContinue
        throw
    }
}

function Read-JsonOrNull([string]$Path) {
    try {
        if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) { return $null }
        return (Get-Content -LiteralPath $Path -Raw -Encoding utf8 | ConvertFrom-Json -AsHashtable)
    } catch { return $null }
}

function Write-Heartbeat([switch]$Force) {
    $now = [DateTime]::UtcNow
    if (-not $Force -and (($now - $script:lastBeat).TotalMilliseconds -lt 200)) { return }
    $beat = [ordered]@{
        schema_version = $protocol
        worker_id = $script:workerId
        pid = $PID
        started_at = $script:startedAt
        updated_at = $now.ToString('o')
        state = $script:workerState
        busy_request = $script:busyRequest
        capabilities = $allowed
        cfturbo_exe = $CFTurboExe
        state_dir = $StateDir
        host = 'powershell-windows-terminal'
    }
    try {
        Write-JsonAtomic $workerFile $beat
        $script:lastBeat = $now
    } catch {
        # A heartbeat reader can briefly hold worker.json without delete
        # sharing. The next 100ms poll retries; never terminate the worker.
        $script:lastBeat = [DateTime]::MinValue
    }
}

function Get-SafeName($Payload, [string]$Key, [string[]]$Suffixes) {
    $value = [string]$Payload[$Key]
    $reserved = @('CON','PRN','AUX','NUL','COM1','COM2','COM3','COM4','COM5','COM6','COM7','COM8','COM9',
                  'LPT1','LPT2','LPT3','LPT4','LPT5','LPT6','LPT7','LPT8','LPT9')
    $stem = [IO.Path]::GetFileNameWithoutExtension($value).ToUpperInvariant()
    if ([string]::IsNullOrWhiteSpace($value) -or [IO.Path]::GetFileName($value) -ne $value -or
        $value.Contains(':') -or $value.EndsWith('.') -or $value.EndsWith(' ') -or
        $value.IndexOfAny([char[]]'<>"|?*') -ge 0 -or $stem -in $reserved) {
        throw "$Key must be a plain filename"
    }
    $ok = $false
    foreach ($suffix in $Suffixes) { if ($value.EndsWith($suffix, [StringComparison]::OrdinalIgnoreCase)) { $ok = $true } }
    if (-not $ok) { throw "$Key has an unexpected suffix" }
    return $value
}

function New-ErrorReceipt($Request, [string]$Message) {
    return [ordered]@{
        schema_version = $protocol
        request_id = [string]$Request.request_id
        kind = [string]$Request.kind
        worker_id = $script:workerId
        started_at = [DateTime]::UtcNow.ToString('o')
        status = 'error'
        error = $Message
    }
}

function Invoke-CFturboRequest($Request) {
    $requestId = [string]$Request.request_id
    $kind = [string]$Request.kind
    $p = $Request.payload
    $base = [ordered]@{
        schema_version = $protocol
        request_id = $requestId
        kind = $kind
        worker_id = $script:workerId
        started_at = [DateTime]::UtcNow.ToString('o')
    }
    if ($kind -notin $allowed) { return (New-ErrorReceipt $Request "request kind is not allowed: $kind") }
    try {
        if (-not (Test-Path -LiteralPath $CFTurboExe -PathType Leaf)) { throw "CFturbo executable is missing: $CFTurboExe" }
        $workdir = [IO.Path]::GetFullPath([string]$p.working_dir)
        if (-not $workdir.StartsWith($jobsRoot + [IO.Path]::DirectorySeparatorChar, [StringComparison]::OrdinalIgnoreCase)) {
            throw 'working_dir is outside the MCP job directories'
        }
        if (-not [IO.Directory]::Exists($workdir)) { throw "working_dir does not exist: $workdir" }
        # Reject junctions/symlinks below the job root so lexical containment
        # cannot be redirected to a directory outside $jobsRoot.
        $cursor = [IO.DirectoryInfo]::new($workdir)
        while ($null -ne $cursor -and $cursor.FullName.StartsWith($jobsRoot, [StringComparison]::OrdinalIgnoreCase)) {
            if (($cursor.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) {
                throw 'working_dir must not traverse a junction or symlink'
            }
            if ($cursor.FullName.Equals($jobsRoot, [StringComparison]::OrdinalIgnoreCase)) { break }
            $cursor = $cursor.Parent
        }
        $logFile = Get-SafeName $p 'log_file' @('.log')
        $args = [Collections.Generic.List[string]]::new()
        [void]$args.Add('-batch')
        if ($kind -eq 'cfturbo.batch_update') {
            $batchFile = Get-SafeName $p 'batch_file' @('.cft-batch')
            [void]$args.Add($batchFile)
        } elseif ($kind -eq 'cfturbo.export') {
            $projectFile = Get-SafeName $p 'project_file' @('.cft')
            [void]$args.Add($projectFile)
            [void]$args.Add('-export')
            [void]$args.Add('Simerics')
        }
        [void]$args.Add('-verbose')
        [void]$args.Add('-log')
        [void]$args.Add($logFile)
        $timeoutSeconds = [double]$p.timeout_s
        if ($timeoutSeconds -lt 1 -or $timeoutSeconds -gt 900) { throw 'timeout_s must be between 1 and 900' }
        $cancelPath = $null
        if ($p.ContainsKey('cancel_file') -and -not [string]::IsNullOrWhiteSpace([string]$p['cancel_file'])) {
            $cancelFile = Get-SafeName $p 'cancel_file' @('.cancel')
            $cancelPath = Join-Path $workdir $cancelFile
        }
    } catch {
        return (New-ErrorReceipt $Request $_.Exception.Message)
    }

    if ($null -ne $cancelPath -and (Test-Path -LiteralPath $cancelPath -PathType Leaf)) {
        $base.status = 'cancelled'
        $base.finished_at = [DateTime]::UtcNow.ToString('o')
        $base.error = 'CFturbo request was cancelled before process launch'
        $base.duration_ms = 0
        return $base
    }

    $watch = [Diagnostics.Stopwatch]::StartNew()
    $proc = $null
    try {
        # Direct child of this top-level interactive PowerShell process. Inherit
        # console handles: NO ShellExecute, NO stdout/stderr redirection.
        $psi = [Diagnostics.ProcessStartInfo]::new()
        $psi.FileName = $CFTurboExe
        $psi.WorkingDirectory = $workdir
        $psi.UseShellExecute = $false
        foreach ($arg in $args) { [void]$psi.ArgumentList.Add($arg) }
        $proc = [Diagnostics.Process]::Start($psi)
        if ($null -eq $proc) { throw 'Process.Start returned null' }
        $deadline = [DateTime]::UtcNow.AddSeconds($timeoutSeconds)
        while (-not $proc.HasExited) {
            Write-Heartbeat
            if ($null -ne $cancelPath -and (Test-Path -LiteralPath $cancelPath -PathType Leaf)) {
                try { $proc.Kill($true) } catch { try { $proc.Kill() } catch {} }
                $exited = $proc.WaitForExit(5000)
                $base.status = if ($exited) { 'cancelled' } else { 'error' }
                $base.finished_at = [DateTime]::UtcNow.ToString('o')
                $base.duration_ms = [int]$watch.Elapsed.TotalMilliseconds
                if ($exited) { $base.returncode = $proc.ExitCode }
                $base.error = if ($exited) { 'CFturbo process cancelled' } else { 'cancelled but process exit was not confirmed' }
                return $base
            }
            if ([DateTime]::UtcNow -ge $deadline) {
                try { $proc.Kill($true) } catch { try { $proc.Kill() } catch {} }
                $exited = $proc.WaitForExit(5000)
                $base.status = 'timeout'
                $base.finished_at = [DateTime]::UtcNow.ToString('o')
                $base.duration_ms = [int]$watch.Elapsed.TotalMilliseconds
                $base.timed_out = $true
                $base.log_file = $logFile
                if ($exited) {
                    $base.returncode = $proc.ExitCode
                    $base.error = "CFturbo process exceeded $timeoutSeconds seconds and was killed"
                } else {
                    $base.status = 'error'
                    $base.error = "CFturbo exceeded $timeoutSeconds seconds and process exit was not confirmed"
                }
                return $base
            }
            Start-Sleep -Milliseconds 100
        }
        $proc.WaitForExit()
        $base.status = 'process_returned'
        $base.finished_at = [DateTime]::UtcNow.ToString('o')
        $base.duration_ms = [int]$watch.Elapsed.TotalMilliseconds
        $base.returncode = $proc.ExitCode
        $base.timed_out = $false
        $base.log_file = $logFile
        return $base
    } catch {
        $base.status = 'error'
        $base.error = $_.Exception.Message
        return $base
    }
}

if ($Once -and $StartupDelayMilliseconds -gt 0) {
    # Give the newly created Windows Terminal window time to become visible
    # and receive foreground/console activation before CFturbo is launched.
    Start-Sleep -Milliseconds $StartupDelayMilliseconds
}
Write-Heartbeat -Force
Write-Host "CFTURBO_TERMINAL_WORKER READY worker_id=$($script:workerId) pid=$PID state_dir=$StateDir"
$waitStarted = [DateTime]::UtcNow
# Keep the optional explicit target separate from the per-request id assigned
# inside the loop. PowerShell variable names are case-insensitive, so reusing
# $requestId here would overwrite the $RequestId parameter.
$targetRequestId = $RequestId
try {
    while ($true) {
        Write-Heartbeat
        if ($Once -and -not [string]::IsNullOrWhiteSpace($targetRequestId)) {
            $targetPath = Join-Path $requestsDir "$targetRequestId.json"
            $files = @()
            if (Test-Path -LiteralPath $targetPath -PathType Leaf) { $files = @(Get-Item -LiteralPath $targetPath) }
        } else {
            $files = @(Get-ChildItem -LiteralPath $requestsDir -Filter 'req_*.json' -File -ErrorAction SilentlyContinue | Sort-Object Name)
        }
        if ($files.Count -eq 0) {
            if ($Once -and ([DateTime]::UtcNow - $waitStarted).TotalSeconds -ge $WaitForRequestSeconds) {
                Write-Host "[terminal-worker] target request did not appear within $WaitForRequestSeconds seconds; exiting"
                break
            }
            Start-Sleep -Milliseconds $PollMilliseconds
            continue
        }
        $claimSource = $files[0]
        $claimPath = Join-Path $processingDir "$($script:workerId)_$([Guid]::NewGuid().ToString('N'))_$($claimSource.Name)"
        try {
            [IO.File]::Move($claimSource.FullName, $claimPath)
        } catch {
            # Another worker claimed this request first; scan again.
            continue
        }
        $requestPath = $claimPath
        $request = Read-JsonOrNull $requestPath
        if ($null -eq $request -or [string]::IsNullOrWhiteSpace([string]$request.request_id)) {
            Remove-Item -LiteralPath $requestPath -Force -ErrorAction SilentlyContinue
            continue
        }
        $claimedRequestId = [string]$request.request_id
        if ($claimedRequestId -notmatch '^req_[0-9]+_[0-9a-fA-F]+$') {
            Remove-Item -LiteralPath $requestPath -Force -ErrorAction SilentlyContinue
            continue
        }
        $responsePath = Join-Path $responsesDir "$claimedRequestId.json"
        if (Test-Path -LiteralPath $responsePath) {
            Remove-Item -LiteralPath $requestPath -Force -ErrorAction SilentlyContinue
            continue
        }
        $freshRequest = $true
        try {
            $createdAt = [DateTimeOffset]::Parse([string]$request.created_at).UtcDateTime
            $requestTimeout = [double]$request.payload.timeout_s
            $ageSeconds = ([DateTime]::UtcNow - $createdAt).TotalSeconds
            if ($requestTimeout -le 0 -or $ageSeconds -gt ($requestTimeout + 180)) {
                $freshRequest = $false
            }
        } catch {
            $freshRequest = $false
        }
        if (-not $freshRequest) {
            try {
                Write-JsonAtomic $responsePath (New-ErrorReceipt $request 'stale request expired before execution')
            } catch {}
            Remove-Item -LiteralPath $requestPath -Force -ErrorAction SilentlyContinue
            continue
        }
        $script:workerState = 'busy'
        $script:busyRequest = $claimedRequestId
        Write-Heartbeat -Force
        try {
            $receipt = Invoke-CFturboRequest $request
            Write-JsonAtomic $responsePath $receipt
        } catch {
            Write-JsonAtomic $responsePath (New-ErrorReceipt $request $_.Exception.Message)
        } finally {
            $script:workerState = 'idle'
            $script:busyRequest = $null
            Write-Heartbeat -Force
            Remove-Item -LiteralPath $requestPath -Force -ErrorAction SilentlyContinue
        }
        if ($Once) {
            # A candidate-evaluation job submits several sequential requests.
            # Its non-final requests carry drain_grace_s so this one-shot
            # interactive worker stays alive for the immediately following
            # point instead of requiring another manually opened terminal.
            $drainSeconds = 0.0
            if ($null -ne $request.payload -and $request.payload.ContainsKey('drain_grace_s')) {
                try { $drainSeconds = [double]$request.payload['drain_grace_s'] } catch { $drainSeconds = 0.0 }
            }
            if ([string]::IsNullOrWhiteSpace($targetRequestId) -and $drainSeconds -gt 0) {
                $drainDeadline = [DateTime]::UtcNow.AddSeconds([Math]::Min($drainSeconds, 300.0))
                $nextRequestSeen = $false
                while ([DateTime]::UtcNow -lt $drainDeadline) {
                    Write-Heartbeat
                    $pending = @(Get-ChildItem -LiteralPath $requestsDir -Filter 'req_*.json' -File -ErrorAction SilentlyContinue)
                    if ($pending.Count -gt 0) { $nextRequestSeen = $true; break }
                    Start-Sleep -Milliseconds $PollMilliseconds
                }
                if (-not $nextRequestSeen) { break }
            } else {
                break
            }
        }
    }
} finally {
    $current = Read-JsonOrNull $workerFile
    if ($null -ne $current -and $current.worker_id -eq $script:workerId) {
        Remove-Item -LiteralPath $workerFile -Force -ErrorAction SilentlyContinue
    }
    if ($null -ne $script:instanceMutex) {
        try { $script:instanceMutex.ReleaseMutex() } catch {}
        try { $script:instanceMutex.Dispose() } catch {}
        $script:instanceMutex = $null
    }
    Write-Host '[terminal-worker] stopped'
}

if ($Once -and $ExitHost) {
    # Invoked in an interactive -NoExit PowerShell host. Terminate that host
    # from inside the script so Windows Terminal closes the one-shot window.
    [Environment]::Exit(0)
}
