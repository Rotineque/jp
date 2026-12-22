# Builds dist\JP-Setup-<version>.exe: JP (Python, frozen) + JP Notes (our modified Yogurt) in one per-user installer.
#   pwsh -NoProfile -File installer\build.ps1              everything
#   pwsh -NoProfile -File installer\build.ps1 -SkipNotes   reuse the JP Notes build already in build\
# Needs: Python 3.13, Node 24, pnpm, Rust, CMake, the Vulkan SDK and Visual Studio C++ Build Tools (for Yogurt's helpers), Microsoft Edge.
# Yogurt comes from its public repository at a pinned version, plus installer\yogurt.patch and notes_brand.py. The compiled speech
# helpers are kept in build\helpers. JP_YOGURT_MIRROR (optional) is a local Yogurt clone that saves the download.
#   ... -Store   also makes the unsigned Microsoft Store package (installer\store.ps1)
# Runs at below-normal priority. Publishes nothing.
param([switch]$SkipNotes, [switch]$Store)
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
(Get-Process -Id $PID).PriorityClass = 'BelowNormal'
$root = Split-Path $PSScriptRoot
Set-Location $root
$build = Join-Path $root 'build'
New-Item -ItemType Directory -Force $build, "$root\dist" | Out-Null
$version = [regex]::Match((Get-Content jp\desktop\__init__.py -Raw), '__version__ = "([\d.]+)"').Groups[1].Value
$py = "$build\venv\Scripts\python.exe"
if (-not $SkipNotes -and -not (Test-Path "$build\helpers") -and -not $env:VULKAN_SDK) { throw 'Install the Vulkan SDK (vulkan.lunarg.com) and set VULKAN_SDK: the speech helpers need it' }

Write-Host "== JP $version"
if (-not (Test-Path $py)) {
  python -m venv "$build\venv"
  & $py -m pip install -q -r installer\requirements.txt
  & $py -m pip install -q --no-deps 'rac @ git+https://github.com/jamesbiederbeck/rac@cfd697688ea07500d6af32421d38bae3700101ac'
}
& $py installer\make_icons.py "$build\icons"
$v = ($version -split '\.') -join ', '
@"
VSVersionInfo(ffi=FixedFileInfo(filevers=($v, 0), prodvers=($v, 0)), kids=[StringFileInfo([StringTable('040904B0', [
  StringStruct('FileDescription', 'JP'), StringStruct('ProductName', 'JP'), StringStruct('FileVersion', '$version'),
  StringStruct('ProductVersion', '$version'), StringStruct('OriginalFilename', 'JP.exe')])]), VarFileInfo([VarStruct('Translation', [1033, 1200])])])
"@ | Set-Content "$build\version.txt"
& $py -m PyInstaller --noconfirm --clean --log-level WARN --distpath "$build\app" --workpath "$build\work" installer\JP.spec
$jp = "$build\app\JP"
New-Item -ItemType Directory -Force "$jp\licenses" | Out-Null
Copy-Item installer\TERMS.txt "$jp\TERMS.txt"
Copy-Item (Join-Path (& $py -c 'import sys; print(sys.base_prefix)') 'LICENSE.txt') "$jp\licenses\PYTHON.txt"
Get-ChildItem "$jp\_internal\playwright\driver" -File | Where-Object Name -match 'LICENSE|NOTICE' | Copy-Item -Destination { "$jp\licenses\PLAYWRIGHT-$($_.Name).txt" }

$src = "$build\notes-src"
$notes = "$src\app\dist\win-unpacked"
if (-not $SkipNotes) {
  Write-Host '== JP Notes'
  # a copy: the working Yogurt repository is only read
  if (Test-Path $src) { Remove-Item -Recurse -Force $src }
  $mirror = if ($env:JP_YOGURT_MIRROR) { '--reference-if-able', $env:JP_YOGURT_MIRROR, '--dissociate' } else { @() }
  git clone -q @mirror https://github.com/FrigadeHQ/yogurt.git $src
  git -C $src checkout -q c10a35489d8c3f2b8f5cc63cad5320be61f33b77   # Yogurt 0.3.113, see installer/CLAUDE.md before changing it
  git -C $src apply "$root\installer\yogurt.patch"
  & $py installer\notes_brand.py $src "$build\icons"
  $helpers = "$build\helpers"   # compiled once and kept: bin, vad, dict
  if (Test-Path $helpers) { foreach ($d in 'bin', 'vad', 'dict') { New-Item -ItemType Directory -Force "$src\app\resources\$d" | Out-Null; Copy-Item -Recurse -Force "$helpers\$d\*" "$src\app\resources\$d" } }
  Push-Location $src
  pnpm install --frozen-lockfile --prefer-offline
  if (-not (Test-Path $helpers)) {
    pnpm -C app native
    foreach ($d in 'bin', 'vad', 'dict') { New-Item -ItemType Directory -Force "$helpers\$d" | Out-Null; Copy-Item -Recurse -Force "$src\app\resources\$d\*" "$helpers\$d" }
  }
  Set-Location "$src\app\native\yogurt-mcp-relay"
  cargo build --release --locked
  Copy-Item -Force target\release\yogurt-mcp.exe "$src\app\resources\bin\"
  # Rust writes the builder's home folder into the programs; the same number of bytes, so nothing moves
  & $py "$root\installer\scrub_paths.py" "$src\app\resources\bin"
  Set-Location "$src\app"
  pnpm exec electron-vite build
  pnpm exec electron-builder --win dir --config "$root\installer\notes-builder.cjs"
  Pop-Location
}
if (-not (Test-Path "$notes\JP Notes.exe")) { throw 'JP Notes is not built: run without -SkipNotes' }
# licences next to the program: Yogurt's own, its notices, and the generated lists for its JavaScript
New-Item -ItemType Directory -Force "$notes\licenses" | Out-Null
Copy-Item -Force "$src\LICENSE" "$notes\licenses\YOGURT-MIT.txt"
Copy-Item -Force "$src\THIRD_PARTY_NOTICES.md" "$notes\licenses\"
Copy-Item -Force "$src\app\out\main\LICENSES.txt" "$notes\licenses\JAVASCRIPT-main.txt"
Copy-Item -Force "$src\app\out\renderer\LICENSES.txt" "$notes\licenses\JAVASCRIPT-window.txt"

Write-Host '== checks'
& $py installer\check_build.py $jp
& $py installer\check_build.py --files-only $notes

Write-Host '== installer'
$nsis = (Get-ChildItem "$env:LOCALAPPDATA\electron-builder\Cache\nsis-3*" -Recurse -Filter makensis.exe | Where-Object FullName -match '\\Bin\\' | Select-Object -First 1).FullName
if (-not $nsis) { throw 'NSIS not found' }
$env:NSISDIR = Split-Path (Split-Path $nsis)
$out = "$root\dist\JP-Setup-$version.exe"
& $nsis /V2 "/DVERSION=$version" "/DJPDIR=$jp" "/DNOTESDIR=$notes" "/DICON=$build\icons\jp.ico" "/DNSISDIR_TERMS=$root\installer\TERMS.txt" "/DOUT=$out" installer\jp.nsi
Write-Host ("== {0}  {1:n0} MB  SHA-256 {2}" -f $out, ((Get-Item $out).Length / 1MB), (Get-FileHash $out).Hash)
if ($Store) { & "$root\installer\store.ps1" }
