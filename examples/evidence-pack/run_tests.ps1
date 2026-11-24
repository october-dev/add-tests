# Reproduces the add-tests run. Generated; safe to edit.
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
New-Item -ItemType Directory -Force -Path "$Root/test-results" | Out-Null
$status = 0
Push-Location "$Root/js"; node --test --test-reporter=junit --test-reporter-destination=$Root/test-results/node_js.results.xml --test-reporter=spec --test-reporter-destination=stdout --experimental-test-coverage; if ($LASTEXITCODE -ne 0) { $status = 1 }; Pop-Location
Push-Location "$Root/py"; python3 -m unittest discover -v; if ($LASTEXITCODE -ne 0) { $status = 1 }; Pop-Location
exit $status
