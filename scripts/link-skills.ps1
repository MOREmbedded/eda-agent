# SPDX-License-Identifier: Apache-2.0
<#
.SYNOPSIS
  Link the generic and the client skills into one design workspace.

.DESCRIPTION
  Generic skills live once, in this checkout's skills folder. Client skills
  live in <workspace>\.eda-agent\skills. Claude Code reads skills from
  <workspace>\.claude\skills, so that folder gets one directory junction per
  skill and nothing else. A client skill with the same name as a generic one
  wins. A real (non-junction) folder in the way is reported and left alone.

.EXAMPLE
  .\scripts\link-skills.ps1 -Workspace D:\workspace_client\hw
#>
param(
    [Parameter(Mandatory = $true)][string]$Workspace
)
$ErrorActionPreference = 'Stop'

$ws = (Resolve-Path $Workspace).Path
$generic = Join-Path (Split-Path $PSScriptRoot -Parent) 'skills'
$client = Join-Path $ws '.eda-agent\skills'
$claudeDir = Join-Path $ws '.claude'
$target = Join-Path $claudeDir 'skills'

New-Item -ItemType Directory -Force $client, $target | Out-Null
$item = Get-Item -Force $claudeDir
$item.Attributes = $item.Attributes -bor [IO.FileAttributes]::Hidden

$wanted = [ordered]@{}
foreach ($src in @($generic, $client)) {
    Get-ChildItem -Directory $src | Where-Object { Test-Path (Join-Path $_.FullName 'SKILL.md') } |
        ForEach-Object { $wanted[$_.Name] = $_.FullName }
}

$failed = 0
foreach ($name in $wanted.Keys) {
    $link = Join-Path $target $name
    $existing = Get-Item -Force $link -ErrorAction SilentlyContinue
    if ($existing) {
        if ($existing.LinkType -ne 'Junction') {
            Write-Warning "$link is a real folder, not a junction: move its files to $client\$name, delete it, run again."
            $failed++
            continue
        }
        if ($existing.Target -eq $wanted[$name]) { "ok      $name"; continue }
        $existing.Delete()
    }
    New-Item -ItemType Junction -Path $link -Target $wanted[$name] | Out-Null
    "linked  $name -> $($wanted[$name])"
}

Get-ChildItem -Force $target | Where-Object { $_.LinkType -eq 'Junction' -and -not $wanted.Contains($_.Name) } |
    ForEach-Object { $_.Delete(); "removed $($_.Name) (source gone)" }

# The rule gate's Stop hook: a session cannot hand over library items that
# were edited and not checked against the rules (src/eda_agent/rules_gate.py).
& eda-agent skills install-hooks --workspace $ws
if ($LASTEXITCODE) { $failed++ }
if ($failed) { exit 1 }
