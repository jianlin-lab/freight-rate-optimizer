$ErrorActionPreference = 'Stop'
$projectDirectory = $PSScriptRoot
$sourceFile = Join-Path $projectDirectory 'app.py'
$dataDirectory = Join-Path $projectDirectory 'data'
$webDirectory = Join-Path $projectDirectory 'web'
python -m PyInstaller --noconfirm --onefile --console --name LogisticsAgent --add-data "$dataDirectory;data" --add-data "$webDirectory;web" --distpath (Join-Path $projectDirectory 'dist') --workpath (Join-Path $projectDirectory 'build') --specpath $projectDirectory $sourceFile
if ($LASTEXITCODE -ne 0) { throw '构建失败，请检查PyInstaller安装和Python版本' }
