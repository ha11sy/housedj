Unicode true
Name "HouseDJ"
OutFile "dist\HouseDJ-Setup.exe"
InstallDir "$LOCALAPPDATA\Programs\HouseDJ"
RequestExecutionLevel user
AutoCloseWindow true
Page instfiles
ShowInstDetails nevershow
Icon "icon.ico"
SetCompressor /SOLID lzma
VIProductVersion "1.0.0.0"
VIAddVersionKey "ProductName" "HouseDJ"
VIAddVersionKey "FileDescription" "HouseDJ Setup"
VIAddVersionKey "FileVersion" "1.0.0"
VIAddVersionKey "LegalCopyright" "HouseDJ"
!define KEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\HouseDJ"

Section
  nsExec::Exec 'taskkill /F /IM HouseDJ.exe'
  Sleep 500
  RMDir /r "$INSTDIR\resources"
  RMDir /r "$INSTDIR\locales"
  SetOutPath "$INSTDIR"
  File /r "dist\win-unpacked\*.*"
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  CreateShortcut "$SMPROGRAMS\HouseDJ.lnk" "$INSTDIR\HouseDJ.exe"
  CreateShortcut "$DESKTOP\HouseDJ.lnk" "$INSTDIR\HouseDJ.exe"
  WriteRegStr HKCU "${KEY}" "DisplayName" "HouseDJ"
  WriteRegStr HKCU "${KEY}" "DisplayIcon" "$INSTDIR\HouseDJ.exe"
  WriteRegStr HKCU "${KEY}" "DisplayVersion" "1.0.0"
  WriteRegStr HKCU "${KEY}" "Publisher" "HouseDJ"
  WriteRegStr HKCU "${KEY}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
  WriteRegDWORD HKCU "${KEY}" "NoModify" 1
  WriteRegDWORD HKCU "${KEY}" "NoRepair" 1
  Exec '"$INSTDIR\HouseDJ.exe"'
SectionEnd

Section "Uninstall"
  nsExec::Exec 'taskkill /F /IM HouseDJ.exe'
  Sleep 500
  Delete "$SMPROGRAMS\HouseDJ.lnk"
  Delete "$DESKTOP\HouseDJ.lnk"
  DeleteRegValue HKCU "Software\Microsoft\Windows\CurrentVersion\Run" "app.housedj.desktop"
  DeleteRegKey HKCU "${KEY}"
  RMDir /r "$LOCALAPPDATA\Programs\HouseDJ"
SectionEnd
