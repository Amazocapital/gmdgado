#Requires -Version 5.1
[CmdletBinding()]
param(
    [string]$JdkHome = 'C:\Program Files\Android\Android Studio\jbr',
    [string]$SdkHome = (Join-Path $env:LOCALAPPDATA 'Android\Sdk'),
    [string]$SigningDirectory = (Join-Path $env:USERPROFILE '.gmd-android'),
    [switch]$InitializeSigningKey,
    [switch]$UpdateDependencyLocks
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
Set-StrictMode -Version Latest

function Assert-Exit([string]$Step) {
    if ($LASTEXITCODE -ne 0) { throw "$Step falhou (codigo $LASTEXITCODE)." }
}

function Write-Utf8([string]$Path, [string]$Content) {
    [IO.File]::WriteAllText($Path, $Content, (New-Object Text.UTF8Encoding($false)))
}

$savedEnvironment = @{}
foreach ($name in @('JAVA_HOME', 'ANDROID_HOME', 'ANDROID_SDK_ROOT', 'GRADLE_USER_HOME', 'PATH')) {
    $savedEnvironment[$name] = [Environment]::GetEnvironmentVariable($name, 'Process')
}

Push-Location $PSScriptRoot
try {
    $JdkHome = [IO.Path]::GetFullPath($JdkHome)
    $SdkHome = [IO.Path]::GetFullPath($SdkHome)
    $SigningDirectory = [IO.Path]::GetFullPath($SigningDirectory)
    $repository = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..')).TrimEnd('\')
    if ($SigningDirectory.Equals($repository, [StringComparison]::OrdinalIgnoreCase) -or
        $SigningDirectory.StartsWith($repository + '\', [StringComparison]::OrdinalIgnoreCase)) {
        throw 'A pasta da chave de assinatura deve ficar fora do repositorio.'
    }
    if (-not (Test-Path -LiteralPath "$JdkHome\bin\javac.exe")) {
        throw 'Informe -JdkHome com um JDK 17 ou 21 completo (nao JRE).'
    }
    $buildTools = Join-Path $SdkHome 'build-tools\36.1.0'
    foreach ($required in @("$SdkHome\platforms\android-36\android.jar", "$buildTools\apksigner.bat", "$buildTools\aapt2.exe", "$buildTools\zipalign.exe")) {
        if (-not (Test-Path -LiteralPath $required)) { throw "SDK incompleto: $required" }
    }

    $env:JAVA_HOME = $JdkHome
    $env:ANDROID_HOME = $SdkHome
    $env:ANDROID_SDK_ROOT = $SdkHome
    $env:GRADLE_USER_HOME = Join-Path $PSScriptRoot '.tools\gradle-user-home'
    $env:PATH = "$JdkHome\bin;$env:PATH"
    & "$JdkHome\bin\java.exe" -version
    Assert-Exit 'Java'

    $tools = Join-Path $PSScriptRoot '.tools'
    $dist = Join-Path $PSScriptRoot 'dist'
    $evidence = Join-Path $dist 'verification'
    New-Item -ItemType Directory -Force $tools, $dist, $evidence | Out-Null

    # Fixed distribution + checksum; no global installation or machine-level changes.
    $gradleVersion = '8.13'
    $gradleSha256 = '20f1b1176237254a6fc204d8434196fa11a4cfb387567519c61556e8710aed78'
    $gradle = Join-Path $tools "gradle-$gradleVersion\bin\gradle.bat"
    if (-not (Test-Path -LiteralPath $gradle)) {
        $archive = Join-Path $tools "gradle-$gradleVersion-bin.zip"
        if (-not (Test-Path -LiteralPath $archive)) {
            Invoke-WebRequest -UseBasicParsing "https://services.gradle.org/distributions/gradle-$gradleVersion-bin.zip" -OutFile $archive
        }
        if ((Get-FileHash -LiteralPath $archive -Algorithm SHA256).Hash -ne $gradleSha256) {
            throw "Checksum incorreto: $archive. Remova esse download antes de tentar novamente."
        }
        Expand-Archive -LiteralPath $archive -DestinationPath $tools -Force
    }

    $keyStore = Join-Path $SigningDirectory 'confinamento-release.jks'
    $passwordFile = Join-Path $SigningDirectory 'senha.txt'
    if (-not (Test-Path -LiteralPath $keyStore)) {
        if (-not $InitializeSigningKey) {
            throw "Chave ausente em $keyStore. Restaure o backup; apenas para o PRIMEIRO release use -InitializeSigningKey."
        }
        New-Item -ItemType Directory -Force $SigningDirectory | Out-Null
        $identity = [Security.Principal.WindowsIdentity]::GetCurrent().Name
        & icacls.exe $SigningDirectory '/inheritance:r' '/grant:r' "${identity}:(OI)(CI)F" '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-544:(OI)(CI)F' | Out-Null
        Assert-Exit 'Protecao da pasta de assinatura'
        if (-not (Test-Path -LiteralPath $passwordFile)) {
            $random = New-Object byte[] 36
            $rng = [Security.Cryptography.RandomNumberGenerator]::Create()
            try { $rng.GetBytes($random) } finally { $rng.Dispose() }
            $passwordBytes = [Text.Encoding]::UTF8.GetBytes([Convert]::ToBase64String($random))
            $stream = [IO.File]::Open($passwordFile, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write, [IO.FileShare]::None)
            try { $stream.Write($passwordBytes, 0, $passwordBytes.Length) } finally { $stream.Dispose() }
            [Array]::Clear($random, 0, $random.Length)
            [Array]::Clear($passwordBytes, 0, $passwordBytes.Length)
        }
        # Password is read by keytool directly, never placed on the command line or in Gradle.
        & "$JdkHome\bin\keytool.exe" -genkeypair -noprompt -storetype JKS `
            -keystore $keyStore -alias confinamento -keyalg RSA -keysize 2048 `
            -sigalg SHA256withRSA -validity 10958 `
            -dname 'CN=Controle de Confinamento, O=Rural Cafe, C=BR' `
            -storepass:file $passwordFile -keypass:file $passwordFile
        Assert-Exit 'Criacao do keystore'
    }
    if (-not (Test-Path -LiteralPath $passwordFile)) {
        throw "Senha ausente em $passwordFile. Restaure o backup; o keystore existente sera preservado."
    }
    & "$JdkHome\bin\keytool.exe" -list -keystore $keyStore -alias confinamento -storepass:file $passwordFile | Out-Null
    Assert-Exit 'Leitura da chave de release'

    $gradleArgs = @('--no-daemon', '--console=plain', ':app:assembleRelease', ':app:bundleRelease', ':app:lintRelease')
    if ($UpdateDependencyLocks) { $gradleArgs += '--write-locks' }
    & $gradle @gradleArgs
    Assert-Exit 'Build e lint do Android'

    $unsignedApk = Join-Path $PSScriptRoot 'app\build\outputs\apk\release\app-release-unsigned.apk'
    $alignedApk = Join-Path $tools 'confinamento-aligned.apk'
    $apk = Join-Path $dist 'confinamento-1.0.0.apk'
    & "$buildTools\zipalign.exe" -P 16 -f 4 $unsignedApk $alignedApk
    Assert-Exit 'Alinhamento do APK'
    & "$buildTools\apksigner.bat" sign --ks $keyStore --ks-key-alias confinamento `
        --ks-pass "file:$passwordFile" `
        --v1-signing-enabled false --v2-signing-enabled true --v3-signing-enabled true `
        --v4-signing-enabled false --out $apk $alignedApk
    Assert-Exit 'Assinatura do APK'

    $verification = & "$buildTools\apksigner.bat" verify --verbose --print-certs $apk
    Assert-Exit 'Verificacao da assinatura do APK'
    $verification | Tee-Object -FilePath (Join-Path $evidence 'apksigner.txt') | Write-Output
    $certMatch = [regex]::Match(($verification -join "`n"), 'Signer #1 certificate SHA-256 digest: ([0-9a-fA-F]{64})')
    if (-not $certMatch.Success) { throw 'Nao foi possivel obter o SHA-256 do certificado.' }
    $fingerprint = ($certMatch.Groups[1].Value.ToUpperInvariant() -replace '(..)(?!$)', '$1:')
    $assetlinks = @{
        relation = @('delegate_permission/common.handle_all_urls')
        target = @{
            namespace = 'android_app'
            package_name = 'br.com.ruralcafe.confinamento'
            sha256_cert_fingerprints = @($fingerprint)
        }
    }
    Write-Utf8 (Join-Path $dist 'assetlinks.json') (ConvertTo-Json -InputObject @($assetlinks) -Depth 6)
    $published = Get-Content -LiteralPath (Join-Path $dist 'assetlinks.json') -Raw | ConvertFrom-Json
    if ($published[0].target.sha256_cert_fingerprints[0] -cne $fingerprint) { throw 'assetlinks divergente do APK.' }

    $unsignedBundle = Join-Path $PSScriptRoot 'app\build\outputs\bundle\release\app-release.aab'
    $bundle = Join-Path $dist 'confinamento-1.0.0.aab'
    & "$JdkHome\bin\jarsigner.exe" -keystore $keyStore -storepass:file $passwordFile `
        -keypass:file $passwordFile -sigalg SHA256withRSA -digestalg SHA-256 `
        -signedjar $bundle $unsignedBundle confinamento
    Assert-Exit 'Assinatura do AAB'
    & "$JdkHome\bin\jarsigner.exe" -verify $bundle | Tee-Object -FilePath (Join-Path $evidence 'jarsigner.txt') | Write-Output
    Assert-Exit 'Verificacao da assinatura do AAB'

    & "$buildTools\zipalign.exe" -c -P 16 4 $apk
    Assert-Exit 'Verificacao do alinhamento'
    & "$buildTools\aapt2.exe" dump badging $apk | Tee-Object -FilePath (Join-Path $evidence 'badging.txt') | Write-Output
    Assert-Exit 'Metadados do APK'
    Write-Output "SHA-256 do certificado: $fingerprint"
    Get-Item -LiteralPath $apk, $bundle | Select-Object Name, Length | Format-Table -AutoSize
    Get-FileHash -LiteralPath $apk, $bundle -Algorithm SHA256 | Format-List Path, Hash
    # Inventory only: never install onto a connected phone/emulator.
    & "$SdkHome\platform-tools\adb.exe" devices | Tee-Object -FilePath (Join-Path $evidence 'adb-devices.txt') | Write-Output
    Assert-Exit 'Inventario adb'
}
finally {
    Pop-Location
    foreach ($name in $savedEnvironment.Keys) {
        if ($null -eq $savedEnvironment[$name]) {
            Remove-Item "Env:$name" -ErrorAction SilentlyContinue
        } else {
            [Environment]::SetEnvironmentVariable($name, $savedEnvironment[$name], 'Process')
        }
    }
}
