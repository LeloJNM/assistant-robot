$ErrorActionPreference = 'Stop'

$root = Split-Path -Parent $PSScriptRoot
$pins = Get-Content -Raw (Join-Path $root 'pins.h')
$ui = Get-Content -Raw (Join-Path $root 'ui.cpp')

if ($pins -notmatch '#define EXT_PROVISIONING_LONG_PRESS_MS\s+5000') {
  throw 'IO4 must use a 5 second provisioning threshold.'
}

if ($ui -notmatch 'IO4 long-press.*PROVISIONING') {
  throw 'IO4 must request provisioning after its long-press threshold.'
}

if ($ui -notmatch 'IO4 sleep button.*DEEP SLEEP') {
  throw 'IO4 must keep its deep-sleep path below the provisioning threshold.'
}

if ($ui -notmatch 'case STATE_PROVISIONING:[\s\S]*CRGB::Purple') {
  throw 'Provisioning must show purple LEDs.'
}

Write-Host 'IO4 provisioning contract: PASS'
