# Compiles and runs the fan simulation. Needs nothing beyond Windows; touches no hardware.
$out = Join-Path ([IO.Path]::GetTempPath()) 'SanguineCoolingTests.exe'
& "$env:WINDIR\Microsoft.NET\Framework64\v4.0.30319\csc.exe" -nologo "-out:$out" -r:System.Web.Extensions.dll `
    "$PSScriptRoot\CoolingTests.cs" "$PSScriptRoot\..\helper\Cooling.cs" "$PSScriptRoot\..\helper\Tuning.cs"
if ($LASTEXITCODE) { exit 1 }
& $out
exit $LASTEXITCODE
