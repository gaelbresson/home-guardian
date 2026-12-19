# home-guardian : prepare le fichier .env
#  - le cree a partir de .env.example s'il n'existe pas ;
#  - genere la cle maitre HG_MASTER_KEY si elle est absente ou vide ;
#  - ecrit le fichier en UTF-8 (sans BOM) et conserve les valeurs deja renseignees.
# Ce fichier est volontairement en ASCII (compatible Windows PowerShell 5.1).

$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$envPath = Join-Path $root '.env'
$examplePath = Join-Path $root '.env.example'
$utf8 = New-Object System.Text.UTF8Encoding $false

# Valeurs deja presentes dans .env (lignes CLE=valeur non vides)
$values = [ordered]@{}
if (Test-Path -LiteralPath $envPath) {
    foreach ($line in [System.IO.File]::ReadAllLines($envPath, [System.Text.Encoding]::UTF8)) {
        if ($line -match '^\s*([A-Z0-9_]+)\s*=(.*)$') {
            $v = $Matches[2].Trim()
            if ($v) { $values[$Matches[1]] = $v }
        }
    }
}

if ($values.Contains('HG_MASTER_KEY')) {
    Write-Host 'Fichier .env present, cle maitre deja definie.'
    exit 0
}

# Nouvelle cle Fernet : 32 octets aleatoires, base64 "url-safe"
$bytes = New-Object byte[] 32
[System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
$values['HG_MASTER_KEY'] = [Convert]::ToBase64String($bytes).Replace('+', '-').Replace('/', '_')

# Reconstruit .env depuis le modele (commentaires intacts), avec les valeurs connues
$template = [System.IO.File]::ReadAllText($examplePath, [System.Text.Encoding]::UTF8)
$used = @{}
$out = New-Object System.Collections.Generic.List[string]
foreach ($line in ($template -split "`r?`n")) {
    if ($line -match '^([A-Z0-9_]+)=' -and $values.Contains($Matches[1])) {
        $out.Add("$($Matches[1])=$($values[$Matches[1]])")
        $used[$Matches[1]] = $true
    } else {
        $out.Add($line)
    }
}
# Variables ajoutees a la main dans .env et absentes du modele : conservees a la fin
foreach ($k in $values.Keys) {
    if (-not $used.ContainsKey($k)) { $out.Add("$k=$($values[$k])") }
}

$text = ($out -join "`r`n").TrimEnd() + "`r`n"
[System.IO.File]::WriteAllText($envPath, $text, $utf8)

Write-Host ''
Write-Host '  Cle maitre generee dans .env.'
Write-Host '  SAUVEGARDEZ ce fichier hors du PC : sans cette cle, les secrets'
Write-Host '  enregistres (jeton Freebox, cles Tuya...) sont perdus.'
Write-Host ''
exit 0
