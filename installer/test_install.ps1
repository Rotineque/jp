# Installs the built JP-Setup silently into a scratch folder, runs JP.exe with nothing of this PC's developer setup visible
# (no Python, no PATH, an empty user profile), checks what it reports, installs over itself, and uninstalls.
#   pwsh -NoProfile -File installer\test_install.ps1
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot
$setup = Get-ChildItem "$root\dist\JP-Setup-*.exe" | Sort-Object LastWriteTime | Select-Object -Last 1
$t = "$root\build\install test"            # a space in the path on purpose
$uninst = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\JP-desktop'
if (Test-Path $uninst) { throw 'JP is installed for this account already: this test would overwrite its uninstall entry' }
if (Test-Path $t) { Remove-Item -Recurse -Force $t }
New-Item -ItemType Directory "$t\user\AppData\Local", "$t\user\AppData\Roaming", "$t\user\AppData\Local\Temp" | Out-Null
$dir = "$t\Programs\JP"
function Check($ok, $what) { if ($ok) { "ok    $what" } else { "FAIL  $what"; $script:failed = $true } }
function Run($exe, $arguments, $clean) {
  $i = [Diagnostics.ProcessStartInfo]::new($exe, $arguments); $i.UseShellExecute = $false
  if ($clean) {
    $i.Environment.Clear()
    foreach ($k in 'SystemRoot', 'SystemDrive', 'windir', 'ProgramFiles', 'ProgramFiles(x86)', 'ProgramData', 'COMPUTERNAME', 'NUMBER_OF_PROCESSORS', 'PROCESSOR_ARCHITECTURE', 'OS') {
      $i.Environment[$k] = [Environment]::GetEnvironmentVariable($k) }
    $i.Environment['PATH'] = "$env:SystemRoot\System32;$env:SystemRoot"
    $i.Environment['USERPROFILE'] = "$t\user"; $i.Environment['LOCALAPPDATA'] = "$t\user\AppData\Local"; $i.Environment['APPDATA'] = "$t\user\AppData\Roaming"
    $i.Environment['TEMP'] = $i.Environment['TMP'] = "$t\user\AppData\Local\Temp"
  }
  $p = [Diagnostics.Process]::Start($i)
  if (-not $p.WaitForExit(240000)) { $p.Kill($true); throw "$exe did not end" }
  $p.ExitCode
}
Check ((Run $setup.FullName "/S /D=$dir") -eq 0) 'silent install'
Check (Test-Path "$dir\JP.exe") 'JP.exe is there'
Check (Test-Path "$dir\notes\JP Notes.exe") 'JP Notes is there'
Check (Test-Path "$dir\licenses\THIRD_PARTY_PYTHON.txt") 'licences are there'
Check ((Get-ItemProperty $uninst).DisplayVersion) 'listed in installed apps'
$code = Run "$dir\JP.exe" '--self-test' $true
$r = Get-Content "$t\user\AppData\Local\JP\self-test.json" -Raw | ConvertFrom-Json
$r | Format-List | Out-String | Write-Host
Check ($code -eq 0 -and $r.ok) 'self-test: imports, sealed key, PDF through Edge, window'
Check ($r.data -like "$t*") 'data goes to the user''s own folder'
Check ($r.notes -like '*JP Notes.exe') 'JP finds JP Notes'
Check ((Run $setup.FullName "/S /D=$dir") -eq 0) 'install over the top'
Set-Content "$dir\mine.md" 'a file the person put here'
$u = "$t\Uninstall.exe"; Copy-Item "$dir\Uninstall.exe" $u    # a copy, so the exit can be waited for (_?=)
Check ((Run $u "/S _?=$dir") -eq 0) 'silent uninstall'
Check (-not (Test-Path "$dir\JP.exe") -and -not (Test-Path "$dir\_internal") -and -not (Test-Path "$dir\notes")) 'program files are gone'
Check (Test-Path "$dir\mine.md") 'a stranger''s file in the folder is kept'
Check (Test-Path "$t\user\AppData\Local\JP") 'the person''s data is kept'
Check (-not (Test-Path $uninst)) 'no longer listed in installed apps'
if ($script:failed) { exit 1 }
