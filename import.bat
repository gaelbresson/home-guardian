@echo off
rem home-guardian : redemarre le conteneur avec les donnees de home-hub et freebox-audit
rem montees en lecture seule, pour l'assistant d'import (Reglages > Import).
setlocal
cd /d "%~dp0"
docker volume inspect freebox-audit_freebox-audit-data >nul 2>&1
if errorlevel 1 (
  echo Volume freebox-audit introuvable : import de home-hub seulement.
  docker compose -f docker-compose.yml -f docker-compose.import-hh.yml up -d --build || exit /b 1
) else (
  docker compose -f docker-compose.yml -f docker-compose.import.yml up -d --build || exit /b 1
)
echo.
echo Donnees montees. Ouvrez Reglages ^> Import dans home-guardian, lancez l'import,
echo puis relancez start.bat pour retirer les montages.
endlocal
