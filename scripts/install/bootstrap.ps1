<#
.SYNOPSIS
    Gets a Windows machine with nothing installed ready for CS Powerhouse Hub, then runs its installer.

.DESCRIPTION
    Double-clicking "Install CS Powerhouse Hub.cmd" runs this. It checks for Python 3.12 or later and
    for git (both required) and the GitHub CLI (optional). For anything required and missing it asks
    first, in this window, whether to install it with winget; when winget is not there or the answer is
    no, it prints the download page (and offers to open it) and stops, because the install cannot go on
    without them. Only then does it hand the rest to scripts\install\install.py with the Python it found.

    Nothing is installed without a yes typed here. -Yes is the one unattended switch: it accepts the
    offers for Python and git, and still leaves the optional GitHub CLI alone.

    Every other argument is passed to install.py unchanged (--target FOLDER, --uninstall, ...).
    With --uninstall only Python is checked for: removing the program needs nothing else.

    Set CSPH_BOOTSTRAP_NO_PATH_REFRESH=1 to skip re-reading PATH from the registry after a winget
    install; the bootstrap's own tests use it so a real Python on the test machine cannot be found.
#>
[CmdletBinding()]
param(
    [switch]$Yes,
    [Parameter(ValueFromRemainingArguments = $true)][string[]]$InstallArguments
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version 2

$MinimumPython = [version]'3.12'
$PythonDownload = 'https://www.python.org/downloads/windows/'
$GitDownload = 'https://git-scm.com/download/win'
$GitHubCliDownload = 'https://cli.github.com/'
$InstallerScript = Join-Path $PSScriptRoot 'install.py'

function Write-Step([string]$Text) {
    Write-Host $Text
}

function Invoke-Probe([string]$Executable, [string[]]$Arguments) {
    <# Runs a program to ask it a question; answers its output and exit code, never throwing.
       A Windows "App execution alias" for python opens the Microsoft Store instead of running, so a
       program is judged by what it prints, never by being found on PATH. #>
    $previous = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $text = (& $Executable @Arguments 2>&1 | Out-String)
        return [pscustomobject]@{ Output = $text; ExitCode = $LASTEXITCODE }
    } catch {
        return [pscustomobject]@{ Output = "$_"; ExitCode = 1 }
    } finally {
        $ErrorActionPreference = $previous
    }
}

function Find-Application([string]$Name) {
    $found = Get-Command $Name -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($found) { return $found.Source }
    return $null
}

function Find-Python {
    <# The first of `py -3` and `python` that really is Python 3.12 or later, or $null. `py` comes first:
       python.org's installer leaves "Add python.exe to PATH" off by default. #>
    foreach ($candidate in @(@('py', '-3'), @('python'))) {
        $path = Find-Application $candidate[0]
        if (-not $path) { continue }
        $arguments = @($candidate | Select-Object -Skip 1)
        $probe = Invoke-Probe $path ($arguments + '--version')
        if ($probe.Output -notmatch 'Python (\d+)\.(\d+)(?:\.(\d+))?') { continue }
        $version = [version]("$($Matches[1]).$($Matches[2])")
        if ($probe.ExitCode -eq 0 -and $version -ge $MinimumPython) {
            return [pscustomobject]@{ Executable = $path; Arguments = $arguments; Version = $version }
        }
    }
    return $null
}

function Find-Git {
    $path = Find-Application 'git'
    if (-not $path) { return $null }
    if ((Invoke-Probe $path @('--version')).ExitCode -eq 0) { return $path }
    return $null
}

function Find-GitHubCli {
    $path = Find-Application 'gh'
    if (-not $path) { return $null }
    if ((Invoke-Probe $path @('--version')).ExitCode -eq 0) { return $path }
    return $null
}

function Read-Answer([string]$Question, [bool]$DefaultYes) {
    <# Asks a yes-or-no question. Enter takes the default; no input at all (a closed or piped-out
       window) is a no, so an unattended run never installs anything it was not told to. #>
    if ($Yes -and $DefaultYes) { return $true }
    $hint = if ($DefaultYes) { '[Y/n]' } else { '[y/N]' }
    Write-Host "$Question $hint " -NoNewline
    $line = [Console]::In.ReadLine()
    if ($null -eq $line) { Write-Host ''; return $false }
    $line = $line.Trim().ToLowerInvariant()
    if (-not $line) { return $DefaultYes }
    return $line -in @('y', 'yes')
}

function Update-SessionPath {
    <# A program winget just installed is on the registry's PATH, not on this window's. Reading it
       again is what lets the check that follows find it without a new window. #>
    if ($env:CSPH_BOOTSTRAP_NO_PATH_REFRESH) { return }
    $machine = [Environment]::GetEnvironmentVariable('Path', 'Machine')
    $user = [Environment]::GetEnvironmentVariable('Path', 'User')
    $env:Path = (@($machine, $user, $env:Path) | Where-Object { $_ }) -join ';'
}

function Install-WithWinget([string]$Name, [string]$Id) {
    Write-Step "Installing $Name with winget (a Windows prompt may ask to allow it)..."
    $probe = Invoke-Probe 'winget' @('install', '--id', $Id, '-e', '--source', 'winget', '--silent',
                                     '--accept-package-agreements', '--accept-source-agreements')
    if ($probe.ExitCode -ne 0) {
        Write-Step "winget could not install $Name (exit code $($probe.ExitCode))."
        return $false
    }
    Update-SessionPath
    return $true
}

function Open-DownloadPage([string]$Url) {
    <# The one place this script opens a browser. A test run sets CSPH_BOOTSTRAP_NO_OPEN, so it can never open a page on the machine it runs on. #>
    if ($env:CSPH_BOOTSTRAP_NO_OPEN) {
        Write-Host "(Test run: would open $Url)"
        return
    }
    Start-Process $Url
}

function Stop-WithDownloadPage([string]$Name, [string]$Url, [string]$Reason) {
    Write-Host ''
    Write-Host "$Name is required, and $Reason"
    Write-Host "Download it from: $Url"
    Write-Host 'Install it, then double-click Install CS Powerhouse Hub.cmd again.'
    if (-not $Yes -and (Read-Answer 'Open that page now?' $true)) { Open-DownloadPage $Url }
    exit 1
}

function Resolve-Required([string]$Name, [string]$Id, [string]$Url, [scriptblock]$Find) {
    <# Answers what `$Find` found, installing it first when the person agrees; otherwise stops with the download page. #>
    Write-Step "$Name was not found."
    if (-not (Find-Application 'winget')) {
        Stop-WithDownloadPage $Name $Url 'winget, the Windows installer that could add it for you, is not on this machine.'
    }
    if (-not (Read-Answer "Install $Name now with winget?" $true)) {
        Stop-WithDownloadPage $Name $Url 'you chose not to install it here.'
    }
    if (-not (Install-WithWinget $Name $Id)) {
        Stop-WithDownloadPage $Name $Url 'winget did not manage it.'
    }
    $found = & $Find
    if (-not $found) {
        Stop-WithDownloadPage $Name $Url "winget finished, but this window still cannot find it (a new window may)."
    }
    return $found
}

function Offer-GitHubCli {
    <# The GitHub CLI only reads GitHub issues. It is offered, never required, and never installed on Enter or -Yes. #>
    if (Find-GitHubCli) { Write-Step 'GitHub CLI (gh): found.'; return }
    if (-not (Find-Application 'winget')) {
        Write-Step "GitHub CLI (gh): not found. Optional: it only reads GitHub issues. Get it later from $GitHubCliDownload"
        return
    }
    Write-Step 'GitHub CLI (gh): not found. It is optional: the page uses it only to show your open GitHub issues.'
    if ($Yes) { Write-Step 'Skipping it: -Yes never installs optional programs.'; return }
    $install = Read-Answer 'Install it now with winget?' $false
    if ($install -and -not (Install-WithWinget 'the GitHub CLI' 'GitHub.cli')) {
        Write-Step "Carrying on without it. You can get it later from $GitHubCliDownload"
    }
}

function Start-Installer([pscustomobject]$Python) {
    Write-Host ''
    Write-Step 'Starting the installer...'
    & $Python.Executable @($Python.Arguments) $InstallerScript @InstallArguments
    exit $LASTEXITCODE
}

function Invoke-Bootstrap {
    Write-Host 'CS Powerhouse Hub: checking what this machine has.'
    $python = Find-Python
    if ($python) {
        Write-Step "Python $($python.Version): found."
    } else {
        $python = Resolve-Required 'Python 3.12 or later' 'Python.Python.3.12' $PythonDownload { Find-Python }
        Write-Step "Python $($python.Version): ready."
    }
    if ($InstallArguments -contains '--uninstall') { Start-Installer $python }
    if (Find-Git) {
        Write-Step 'git: found.'
    } else {
        $null = Resolve-Required 'git' 'Git.Git' $GitDownload { Find-Git }
        Write-Step 'git: ready.'
    }
    Offer-GitHubCli
    Start-Installer $python
}

Invoke-Bootstrap
