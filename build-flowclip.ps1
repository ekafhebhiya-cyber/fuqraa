param([string]$BuildFolder = (Join-Path $PSScriptRoot '.flowclip-build'))

$ErrorActionPreference = 'Stop'
Push-Location $PSScriptRoot
try {
    $BuildFolder = [IO.Path]::GetFullPath($BuildFolder)
    $env:PYTHONPATH = Join-Path $BuildFolder 'tools'
    $payload = Join-Path $BuildFolder 'payload'
    $runtime = & python -B -c "import sys; print(sys.base_prefix)"
    $packaging = @('--noconfirm', '--onefile', '--windowed', '--name', 'FlowClip',
        '--distpath', $payload, '--workpath', (Join-Path $BuildFolder 'work'),
        '--specpath', $BuildFolder, '--add-data', "$PSScriptRoot\flowclip_chrome.ps1;.",
        '--add-data', "$PSScriptRoot\flowclip-assets;flowclip-assets",
        '--add-data', "$runtime\Lib\tkinter;tkinter", '--add-data', "$runtime\tcl\tcl8.6;_tcl_data",
        '--add-data', "$runtime\tcl\tk8.6;_tk_data", '--add-binary', "$runtime\DLLs\_tkinter.pyd;.",
        '--add-binary', "$runtime\DLLs\tcl86t.dll;.", '--add-binary', "$runtime\DLLs\tk86t.dll;.",
        'flowclip.pyw')
    & python -B -m PyInstaller @packaging
    if ($LASTEXITCODE -ne 0) { throw 'FlowClip executable build failed.' }

    $compiler = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
    $pythonLicense = & python -B -c "from pathlib import Path; import sys; print(Path(sys.base_prefix) / 'LICENSE.txt')"
    $tkLicense = Join-Path (Split-Path $pythonLicense) 'tcl\tk8.6\license.terms'
    $executable = Join-Path $payload 'FlowClip.exe'
    $installer = @('/nologo', '/target:winexe', '/platform:x64', '/reference:Microsoft.CSharp.dll',
        '/reference:System.Windows.Forms.dll', "/out:$PSScriptRoot\FlowClipSetup.exe",
        "/resource:$executable,FlowClip.Application", "/resource:$PSScriptRoot\LICENSE,FlowClip.License",
        "/resource:$pythonLicense,FlowClip.PythonLicense", "/resource:$tkLicense,FlowClip.TclTkLicense", 'FlowClipInstaller.cs')
    & $compiler @installer
    if ($LASTEXITCODE -ne 0) { throw 'FlowClip installer build failed.' }
}
finally {
    Pop-Location
}
