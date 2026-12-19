@echo off
rem home-guardian : prepare .env (cle maitre), construit et demarre le conteneur.
setlocal
cd /d "%~dp0"

powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0init-env.ps1"
if errorlevel 1 (
  echo Echec de la preparation du fichier .env : rien n'a ete demarre.
  exit /b 1
)

docker compose up -d --build
if errorlevel 1 exit /b 1

echo.
echo Demarrage du conteneur...
timeout /t 6 /nobreak >nul
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$state = docker inspect -f '{{.State.Status}}' home-guardian 2>$null;" ^
  "$logs = docker logs home-guardian 2>&1;" ^
  "if ($state -ne 'running') { Write-Host ('Le conteneur ne tourne pas (etat : ' + $state + '). Derniers messages :'); $logs | Select-Object -Last 15; exit 1 }" ^
  "$code = $logs | Select-String 'home-guardian : ([A-Z0-9]{10})' | Select-Object -Last 1;" ^
  "if ($code) { Write-Host ('Code de demarrage (premier compte ou administrateur de secours) : ' + $code.Matches[0].Groups[1].Value) }"

echo.
echo Adresse : https://example.com/home-guardian/
echo (route a creer une fois dans votre frontal : /home-guardian vers home-guardian:8000)
endlocal
