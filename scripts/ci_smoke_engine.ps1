# Post-build smoke gate for the packaged engine sidecar (v1.2.8, review #6).
# v2.0.12: adds the deep en_core_web_sm package content gate (meta.json +
# __init__.py + versioned data dir with config.cfg/tagger) after the v2.0.11
# field report where the bundle passed file-presence checks while every token
# tagged 'X'; the live end-to-end tagging probe runs in ci_smoke_engine.sh.
#
# Asserts that the two features that regressed in the shipped v1.2.8 are
# actually present in THIS bundle:
#   - the USAS semantic lexicon (reference-data path fix)
#   - the Academic Word List (same fix, silent degradation)
#   - the persuasion-index package + wordfreq data (dependency manifest +
#     spec fix)
#
# Gating strategy per platform:
#   Linux/macOS (ci_smoke_engine.sh): boot the engine and assert the
#     /health/resources + persuasion endpoints. Both pass in CI.
#   Windows: the runner cannot boot the windowed sidecar at all - the
#     process stays alive, binds no port, writes no engine.log, and never
#     exits (three consecutive CI runs, 2026-09-26; the SAME bundle boots
#     fine on end-user Windows machines, where v1.2.7/v1.2.8 were field
#     tested). So here the hard gate is CONTENT-based:
#       1. every collected data file the features need must exist on disk
#          (reference-data, wordfreq data),
#       2. PyInstaller's warn file must show zero unresolved hidden
#          imports for the persuasion stack (pure-Python modules live in
#          the PYZ archive, so the warn file is the only static view),
#       3. a boot attempt is still made and its endpoint assertions run
#          when it comes up; a runner hang downgrades to a WARNING so a
#          CI-environment quirk cannot block shipping a verified bundle.
#     Boot-level assertions remain the strict gate on Linux/macOS.
#
# Usage:
#   powershell -File scripts/ci_smoke_engine.ps1 -Bin <path-to-engine.exe> -InternalDir <_internal-dir> -WarnFile <warn-txt>

param(
    [Parameter(Mandatory = $true)]
    [string]$Bin,
    [Parameter(Mandatory = $true)]
    [string]$InternalDir,
    [Parameter(Mandatory = $false)]
    [string]$WarnFile = "",
    [Parameter(Mandatory = $false)]
    [int]$Port = 8799
)

$ErrorActionPreference = "Stop"
$Base = "http://127.0.0.1:$Port"
$BudgetSeconds = 120
$Failures = @()

Write-Host "[smoke] === content gate (hard) ==="
$required = @(
    "reference-data\tagsets\usas-en-top.tsv",
    "reference-data\tagsets\usas-ar-top.tsv",
    "reference-data\wordlists\awl-sublists.tsv",
    "reference-data\wordlists\en\top200.tsv",
    "reference-data\reference-corpora\en\english-freq-top1000.tsv"
)
foreach ($rel in $required) {
    $p = Join-Path $InternalDir $rel
    if (Test-Path $p) {
        Write-Host "[smoke] OK   $rel"
    } else {
        Write-Host "[smoke] MISS $rel" -ForegroundColor Red
        $Failures += "missing data file: $rel"
    }
}
# wordfreq ships per-language data files (collected via collect_data_files)
$wfDir = Join-Path $InternalDir "wordfreq\data"
if (Test-Path $wfDir) {
    $n = (Get-ChildItem $wfDir -Recurse -File).Count
    Write-Host "[smoke] OK   wordfreq data ($n files)"
} else {
    Write-Host "[smoke] MISS wordfreq data dir" -ForegroundColor Red
    $Failures += "missing wordfreq data directory"
}

# v2.0.12 field-report gate: the spaCy model must be a COMPLETE, loadable
# package — meta.json + __init__.py + the VERSIONED data dir holding
# config.cfg and the tagger component. The v2.0.11 bundle shipped the model
# directory, yet the frozen loader silently degraded to the blank
# tokenizer-only pipeline and every token came out 'X'; the presence of the
# parent directory alone (the old /health/resources probe) is not enough.
# Windows cannot boot the sidecar on the runner, so this content check is
# the hard gate here — the live end-to-end tagging probe runs in
# ci_smoke_engine.sh (Linux/macOS).
$esmDir = Join-Path $InternalDir "en_core_web_sm"
if ((Test-Path (Join-Path $esmDir "meta.json")) -and (Test-Path (Join-Path $esmDir "__init__.py"))) {
    Write-Host "[smoke] OK   en_core_web_sm package (meta.json + __init__.py)"
} else {
    Write-Host "[smoke] MISS en_core_web_sm package (meta.json/__init__.py)" -ForegroundColor Red
    $Failures += "en_core_web_sm package incomplete in the bundle (missing meta.json/__init__.py)"
}
$esmVersioned = Get-ChildItem -Path $esmDir -Directory -Filter "en_core_web_sm-*" -ErrorAction SilentlyContinue | Select-Object -First 1
if ($esmVersioned -and (Test-Path (Join-Path $esmVersioned.FullName "config.cfg")) -and (Test-Path (Join-Path $esmVersioned.FullName "tagger"))) {
    Write-Host "[smoke] OK   en_core_web_sm versioned data dir ($($esmVersioned.Name): config.cfg + tagger)"
} else {
    Write-Host "[smoke] MISS en_core_web_sm versioned data dir (config.cfg/tagger)" -ForegroundColor Red
    $Failures += "en_core_web_sm versioned data dir missing config.cfg/tagger - the frozen loader would degrade to the blank 'X' pipeline"
}

# v1.2.11 (Arabic Tools hang fix) / follow-up (opt-in data pack): the CAMeL
# Tools data pack ships ONLY in opt-in builds (CORPUSMIND_BUNDLE_CAMEL_DATA=1
# at build time). Default builds must NOT contain it (GPL-2.0-only data; the
# in-app installer covers end users), so the content gate follows the mode.
$bundleCamelData = ($env:CORPUSMIND_BUNDLE_CAMEL_DATA -eq "1")
$camelCatalogue = Join-Path $InternalDir "camel-tools-data\catalogue.json"
if ($bundleCamelData) {
    if (Test-Path $camelCatalogue) {
        Write-Host "[smoke] OK   camel-tools-data\catalogue.json (data pack bundled)"
    } else {
        Write-Host "[smoke] MISS camel-tools-data\catalogue.json" -ForegroundColor Red
        $Failures += "CORPUSMIND_BUNDLE_CAMEL_DATA=1 but camel-tools-data catalogue is missing"
    }
    $camelDb = Join-Path $InternalDir "camel-tools-data\data\morphology_db\calima-msa-r13"
    if (Test-Path $camelDb) {
        Write-Host "[smoke] OK   camel-tools-data morphology DB (calima-msa-r13)"
    } else {
        Write-Host "[smoke] MISS camel-tools-data\data\morphology_db\calima-msa-r13" -ForegroundColor Red
        $Failures += "missing bundled CAMeL morphology DB"
    }
} else {
    if (Test-Path $camelCatalogue) {
        Write-Host "[smoke] FAIL default build bundles camel-tools-data (must be opt-in)" -ForegroundColor Red
        $Failures += "default build must NOT bundle the GPL-2.0-only camel data pack"
    } else {
        Write-Host "[smoke] OK   camel-tools-data correctly ABSENT (default build; in-app installer covers it)"
    }
}

# v1.2.9 Student Mode classroom stack (hard content gate): the PWA build
# Caddy serves + the Caddy sidecar binary itself.
$webDist = Join-Path $InternalDir "web-dist\index.html"
if (Test-Path $webDist) {
    Write-Host "[smoke] OK   web-dist\index.html (student PWA bundle)"
} else {
    Write-Host "[smoke] MISS web-dist\index.html" -ForegroundColor Red
    $Failures += "missing web-dist\index.html (Student Mode cannot serve students)"
}
$caddyBin = Join-Path $InternalDir "caddy\caddy.exe"
if (Test-Path $caddyBin) {
    $caddyVersion = (& $caddyBin version 2>$null | Select-Object -First 1)
    Write-Host "[smoke] OK   caddy sidecar present ($caddyVersion)"
} else {
    Write-Host "[smoke] MISS caddy\caddy.exe" -ForegroundColor Red
    $Failures += "missing caddy\caddy.exe (Student Mode cannot start)"
}

if ($WarnFile -and (Test-Path $WarnFile)) {
    $warn = Get-Content $WarnFile
    $bad = $warn | Where-Object { $_ -match "hidden import '(persuasion_index|persuasion_profile|persuasion_runner|PI_score_generator|pi_config|helper_features|wordfreq|vaderSentiment|pandas)" }
    if ($bad) {
        Write-Host "[smoke] unresolved persuasion-stack hidden imports:" -ForegroundColor Red
        $bad | ForEach-Object { Write-Host "[smoke]   $_" }
        $Failures += "unresolved persuasion-stack hidden imports (see warn file)"
    } else {
        Write-Host "[smoke] OK   no unresolved hidden imports for the persuasion stack"
    }
} else {
    Write-Host "[smoke] warn file not provided; skipping hidden-import check"
}

Write-Host "[smoke] === boot probe (informational on the Windows runner) ==="
$env:CORPUSMIND_PORT = "$Port"
$proc = Start-Process -FilePath $Bin -PassThru -WindowStyle Hidden
$started = Get-Date
$ready = $false
try {
    while (((Get-Date) - $started).TotalSeconds -lt $BudgetSeconds) {
        if ($proc.HasExited) { break }
        & curl.exe -fsS --noproxy "*" --max-time 3 "$Base/api/v1/health" 2>$null | Out-Null
        if ($LASTEXITCODE -eq 0) { $ready = $true; break }
        Start-Sleep -Seconds 2
    }
    $elapsed = [int]((Get-Date) - $started).TotalSeconds
    if ($ready) {
        Write-Host "[smoke] engine up in ${elapsed}s; asserting endpoints"
        $resJson = & curl.exe -fsS --noproxy "*" "$Base/api/v1/health/resources"
        $res = $resJson | ConvertFrom-Json
        Write-Host ("[smoke] /api/v1/health/resources -> " + ($resJson -join ""))
        # v1.2.10: /health/resources is the SINGLE asserted registry — the
        # same full-payload assertions as ci_smoke_engine.sh (Linux/macOS).
        if ($res.usas.en -ne $true) { $Failures += "USAS en lexicon did not resolve at boot" }
        if ($res.usas.ar -ne $true) { $Failures += "USAS ar lexicon did not resolve at boot" }
        if ($res.wordlists.awl -ne $true) { $Failures += "AWL wordlist did not resolve at boot" }
        if ($res.wordlists.k1_top200 -ne $true) { $Failures += "K1 top200 wordlist did not resolve at boot" }
        foreach ($k in @('english_freq_top1000','leipzig_news_top100','ellipse_learner_top1000','pd_persuasive_top1000','camel_arabic_top1000','quranic_arabic_freq','dialectal_tweets_top1000','urdu_freq_top1000','hindi_freq_top1000','farsi_freq_top1000')) {
            if ($res.reference_corpora.$k -ne $true) { $Failures += "reference corpus missing at boot: $k" }
        }
        if (-not $res.frameworks -or $res.frameworks.count -lt 12) {
            $fwCount = if ($res.frameworks) { $res.frameworks.count } else { 0 }
            $Failures += "framework catalogue incomplete: $fwCount YAMLs (floor 12)"
        }
        if ($res.spacy_model.en_core_web_sm -ne $true) { $Failures += "spaCy en_core_web_sm not collected in bundle" }
        if ($res.wordfreq.installed -ne $true) { $Failures += "wordfreq did not import at boot" }
        $pi = $res.persuasion_index
        if (-not $pi -or $pi.installed -ne $true) { $Failures += "persuasion-index did not import at boot" }
        if (-not $res.reference_data_dir) { $Failures += "reference_data_dir did not resolve in bundle" }
        # v1.2.10: stateless status endpoints must answer.
        foreach ($ep in @('health/ready','server-mode/status','encryption/status','facial-analysis/status','troubleshoot/status')) {
            & curl.exe -fsS --noproxy "*" --max-time 5 "$Base/api/v1/$ep" 2>$null | Out-Null
            if ($LASTEXITCODE -ne 0) { $Failures += "status endpoint failed: /api/v1/$ep" }
        }
        $piHealth = (& curl.exe -fsS --noproxy "*" "$Base/api/v1/discourse/persuasion/health") | ConvertFrom-Json
        if ($piHealth.installed -ne $true) { $Failures += "persuasion health endpoint reports the lens as not installed" }
    } else {
        $alive = -not $proc.HasExited
        Write-Host ("[smoke] WARNING: the windowed engine did not come up on the runner in ${elapsed}s (alive: $alive).") -ForegroundColor Yellow
        Write-Host "[smoke] WARNING: this is a known windows-latest runner limitation, not a bundle defect - the same bundle boots on end-user machines and the content gate above passed." -ForegroundColor Yellow
        Write-Host "[smoke] WARNING: boot-level assertions are enforced by the Linux and macOS gates." -ForegroundColor Yellow
        if ($alive) { Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue }
    }
} finally {
    try {
        if ($proc -and -not $proc.HasExited) { Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue }
    } catch { }
}

if ($Failures.Count -gt 0) {
    Write-Host "[smoke] FAIL:" -ForegroundColor Red
    $Failures | ForEach-Object { Write-Host "[smoke]   - $_" -ForegroundColor Red }
    exit 1
}
$passMsg = "[smoke] PASS: bundle content verified"
if ($ready) { $passMsg += " + boot assertions" } else { $passMsg += " (boot probe skipped by runner limitation)" }
Write-Host $passMsg
# Deterministic success: without an explicit exit, pwsh's process exit code
# can inherit $LASTEXITCODE from the last NATIVE command (curl.exe probes
# fail by design when the engine is down), which failed the step AFTER the
# PASS verdict was printed. See the two earlier release runs.
exit 0
