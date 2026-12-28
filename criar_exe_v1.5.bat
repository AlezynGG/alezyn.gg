@echo off
setlocal
cd /d "%~dp0"
title Montando o alezyn.gg
:aberto
tasklist /FI "IMAGENAME eq alezyn_gg.exe" 2>nul | find /I "alezyn_gg.exe" >nul
if not errorlevel 1 (
  echo O alezyn.gg esta aberto. Feche ele e aperte uma tecla.
  pause >nul
  goto aberto
)
echo Montando o alezyn.gg. Leva uns minutos e precisa de internet.
echo.
set "OBRA=%LOCALAPPDATA%\alezyn_montagem"
python -m venv "%OBRA%" || goto erro
"%OBRA%\Scripts\python.exe" -m pip install --quiet --disable-pip-version-check pyinstaller pillow || goto erro
"%OBRA%\Scripts\python.exe" -m PyInstaller --noconfirm --clean --onefile --noconsole --name alezyn_gg --icon "%~dp0alezyn.ico" --distpath "%OBRA%\pronto" --workpath "%OBRA%\work" --specpath "%OBRA%" "%~dp0alezyn_gg_v1.5.pyw" || goto erro
if exist alezyn_gg.exe move /Y alezyn_gg.exe alezyn_gg_anterior.exe >nul
move /Y "%OBRA%\pronto\alezyn_gg.exe" "%~dp0alezyn_gg.exe" >nul || goto erro
echo.
echo Pronto! O alezyn_gg.exe, versao 1.5, esta nesta pasta. Pode fechar esta janela.
pause
exit /b 0
:erro
echo.
echo Nao deu certo. Me mande as ultimas linhas acima.
pause
exit /b 1
