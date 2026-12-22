# Makes dist\JP-<version>.msix for the Microsoft Store from the folders build.ps1 made. The Store signs it, so it stays unsigned here.
#   pwsh -NoProfile -File installer\store.ps1
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
$root = Split-Path $PSScriptRoot
$jp = "$root\build\app\JP"; $notes = "$root\build\notes-src\app\dist\win-unpacked"; $icons = "$root\build\icons"; $pkg = "$root\build\msix"
$id = Get-Content "$PSScriptRoot\store-identity.json" -Raw | ConvertFrom-Json
$version = [regex]::Match((Get-Content "$root\jp\desktop\__init__.py" -Raw), '__version__ = "([\d.]+)"').Groups[1].Value
if (Test-Path $pkg) { Remove-Item -Recurse -Force $pkg }
New-Item -ItemType Directory "$pkg\Assets" | Out-Null
Copy-Item -Recurse "$jp\*" $pkg
Copy-Item -Recurse $notes "$pkg\notes"
$x = Get-Content "$PSScriptRoot\AppxManifest.xml" -Raw
$fill = @{ NAME = $id.name; PUBLISHER = $id.publisher; PUBLISHER_DISPLAY = $id.publisherDisplay; DISPLAY = $id.display; VERSION = $version }
foreach ($k in $fill.Keys) { $x = $x.Replace("{{$k}}", [Security.SecurityElement]::Escape($fill[$k])) }
Set-Content "$pkg\AppxManifest.xml" $x -Encoding utf8
Add-Type -AssemblyName System.Drawing
function Icon($name, $size, $file) {
  $b = [Drawing.Bitmap]::new($size, $size); $g = [Drawing.Graphics]::FromImage($b); $g.InterpolationMode = 'HighQualityBicubic'
  $i = [Drawing.Image]::FromFile("$icons\$name-512.png"); $g.DrawImage($i, 0, 0, $size, $size); $b.Save("$pkg\Assets\$file.png"); $g.Dispose(); $b.Dispose(); $i.Dispose()
}
Icon jp 50 StoreLogo; Icon jp 44 Square44; Icon jp 150 Square150; Icon jp 300 'Square150.scale-200'; Icon jp 100 'StoreLogo.scale-200'
foreach ($s in 16, 24, 32, 48, 256) { Icon jp $s "Square44.targetsize-$s"; Icon jp $s "Square44.targetsize-${s}_altform-unplated" }
Icon notes 44 Notes44; Icon notes 150 Notes150
$make = Get-ChildItem 'C:\Program Files (x86)\Windows Kits\10\bin\*\x64\makeappx.exe' | Sort-Object FullName | Select-Object -Last 1
$out = "$root\dist\JP-$version.msix"
# the size and _altform icons are found by name only through a resource index
$pri = Join-Path (Split-Path $make.FullName) 'makepri.exe'
Push-Location $pkg
& $pri createconfig /cf "$root\build\priconfig.xml" /dq en-us /o | Out-Null
& $pri new /pr $pkg /cf "$root\build\priconfig.xml" /mn "$pkg\AppxManifest.xml" /of "$pkg\resources.pri" /o | Out-Null
Pop-Location
& $make.FullName pack /o /h SHA256 /d $pkg /p $out | Select-Object -Last 2
Write-Host ("== {0}  {1:n0} MB  for {2}, {3}" -f $out, ((Get-Item $out).Length / 1MB), $id.name, $id.publisher)
