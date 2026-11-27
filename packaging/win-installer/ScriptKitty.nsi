; ScriptKitty for Windows as one Setup .exe (built on the Pi by packaging/win-installer/build.sh; unsigned).
;   Setup:   ScriptKitty-Setup-<version>.exe            (one UAC prompt)      silent:  ScriptKitty-Setup-<version>.exe /S
;   Remove:  Apps & Features, or  "%ProgramFiles%\ScriptKitty\Uninstall.exe"     silent:  Uninstall.exe /S
; The install itself is packaging/install-win.ps1, the same file the one-line install runs (made by packaging/bundle.sh,
; so it holds win.py and ui\); this wrapper brings the pinned Python zip along so nothing is downloaded, then adds what a
; Setup program owes Windows: the Apps & Features entry, the Start menu shortcut and the uninstaller.
; Defines from build.sh:  VERSION  OUTFILE  PAYLOAD (folder holding install-win.ps1 and PYZIP)  PYZIP  ICON (.ico)  WELCOME_BMP (164x314 .bmp)
; NOT run on Windows by the one who wrote it: see tests/install/check-exe-extra.sh for what is checked on the Pi.
Unicode true
SetCompressor /SOLID lzma
RequestExecutionLevel admin
ManifestSupportedOS all

!include "MUI2.nsh"
!include "LogicLib.nsh"
!include "x64.nsh"
!include "FileFunc.nsh"

!define APP      "ScriptKitty"
!define UNINSTKEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\${APP}"
!define RUNKEY    "SOFTWARE\Microsoft\Windows\CurrentVersion\Run"

Name "${APP}"
OutFile "${OUTFILE}"
; install-win.ps1 always installs to %ProgramFiles%\ScriptKitty, so there is no folder page to change it
InstallDir "$PROGRAMFILES64\${APP}"
BrandingText "${APP} ${VERSION} (unsigned)"
Icon "${ICON}"
UninstallIcon "${ICON}"

VIProductVersion "${VERSION}.0"
VIAddVersionKey "ProductName" "${APP}"
VIAddVersionKey "FileDescription" "${APP} Setup"
VIAddVersionKey "FileVersion" "${VERSION}"
VIAddVersionKey "ProductVersion" "${VERSION}"
VIAddVersionKey "CompanyName" "${APP}"
VIAddVersionKey "LegalCopyright" "${APP}"

!define MUI_ICON "${ICON}"
!define MUI_UNICON "${ICON}"
; the Welcome and Finish pages show the cat (drawn by build.sh), not NSIS's default blue computer
!define MUI_WELCOMEFINISHPAGE_BITMAP "${WELCOME_BMP}"
!define MUI_WELCOMEPAGE_TEXT "This puts ScriptKitty on this computer: a diary of every change to your files, with the old version kept first, so a change can be undone.$\r$\n$\r$\nIt runs quietly in the background and puts a cat in the notification area. Removing it later leaves the diary and the kept old versions in place."
!define MUI_FINISHPAGE_TEXT "ScriptKitty is on and keeping old versions of your files now.$\r$\n$\r$\nThe cat lives in the notification area, bottom right (click the little arrow if you do not see it). Double-click it to open the window, or find ScriptKitty in the Start menu."
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH
; Three lines at most: the hand rehearsal (21 Nov, 0.2.537) saw a fourth line cut off at the bottom of the box.
!define MUI_UNCONFIRMPAGE_TEXT_TOP "ScriptKitty and its own snapshots will be removed (not Windows' restore points). The diary and the kept old versions of deleted and replaced files stay where they are (C:\ProgramData\ScriptKitty and the .scriptkitty folder on each drive)."
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "English"

; Windows PowerShell as the 64-bit program it must be: this installer is a 32-bit program, and without this
; "powershell.exe" would be the 32-bit one, which sees %ProgramFiles% as "Program Files (x86)".
Function .onInit
  ${IfNot} ${RunningX64}
    MessageBox MB_OK|MB_ICONSTOP "ScriptKitty needs 64-bit Windows. Nothing was changed." /SD IDOK
    SetErrorLevel 3
    Abort
  ${EndIf}
  SetRegView 64
FunctionEnd

; $R0 = the pythonw.exe that install-win.ps1 chose, read from the Run entry it wrote ("<pythonw>" "<tray.py>"); empty if none.
Function FindPythonw
  StrCpy $R0 ""
  ReadRegStr $R1 HKLM "${RUNKEY}" "${APP}"
  StrCpy $R2 $R1 1
  ${If} $R2 == '"'
    StrCpy $R1 $R1 "" 1
    StrCpy $R3 0
    ${Do}
      StrCpy $R2 $R1 1 $R3
      ${If} $R2 == ""
        ${Break}
      ${EndIf}
      ${If} $R2 == '"'
        StrCpy $R0 $R1 $R3
        ${Break}
      ${EndIf}
      IntOp $R3 $R3 + 1
    ${Loop}
  ${EndIf}
  ${If} $R0 == ""
  ${OrIfNot} ${FileExists} "$R0"
    StrCpy $R0 "$INSTDIR\python\pythonw.exe"
    ${IfNot} ${FileExists} "$R0"
      StrCpy $R0 ""
    ${EndIf}
  ${EndIf}
FunctionEnd

Section "Install"
  SetShellVarContext all
  SetRegView 64
  InitPluginsDir
  SetOutPath "$PLUGINSDIR\payload"
  File "${PAYLOAD}\install-win.ps1"
  File "${PAYLOAD}\${PYZIP}"

  ; short and plain: the longer line was cut off mid-word in the box (hand rehearsal, 21 Nov)
  DetailPrint "Installing ${APP} ${VERSION}..."
  ${DisableX64FSRedirection}
  nsExec::ExecToLog '"$SYSDIR\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "$PLUGINSDIR\payload\install-win.ps1" -BundleDir "$PLUGINSDIR\payload"'
  Pop $0
  ${EnableX64FSRedirection}
  ${If} $0 != 0
    DetailPrint "The install step stopped (exit code $0). The sentence above says why. No Apps & Features entry was made."
    MessageBox MB_OK|MB_ICONSTOP "ScriptKitty could not be installed (exit code $0). The details page says why." /SD IDOK
    SetErrorLevel 2
    Abort
  ${EndIf}

  ; what Setup owes Windows
  SetOutPath "$INSTDIR"
  File "/oname=scriptkitty.ico" "${ICON}"
  WriteUninstaller "$INSTDIR\Uninstall.exe"

  Call FindPythonw
  ${If} $R0 != ""
  ${AndIf} ${FileExists} "$INSTDIR\ui\window.py"
    SetOutPath "$INSTDIR\ui"
    CreateShortcut "$SMPROGRAMS\${APP}.lnk" "$R0" '"$INSTDIR\ui\window.py"' "$INSTDIR\scriptkitty.ico" 0 SW_SHOWNORMAL "" "Open the ScriptKitty window"
  ${Else}
    DetailPrint "No window was installed, so there is no Start menu shortcut (sk still works)."
  ${EndIf}

  ${GetSize} "$INSTDIR" "/S=0K" $1 $2 $3
  WriteRegStr   HKLM "${UNINSTKEY}" "DisplayName" "${APP}"
  WriteRegStr   HKLM "${UNINSTKEY}" "DisplayVersion" "${VERSION}"
  WriteRegStr   HKLM "${UNINSTKEY}" "Publisher" "${APP}"
  WriteRegStr   HKLM "${UNINSTKEY}" "DisplayIcon" "$INSTDIR\scriptkitty.ico"
  WriteRegStr   HKLM "${UNINSTKEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr   HKLM "${UNINSTKEY}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
  WriteRegStr   HKLM "${UNINSTKEY}" "QuietUninstallString" '"$INSTDIR\Uninstall.exe" /S'
  WriteRegDWORD HKLM "${UNINSTKEY}" "NoModify" 1
  WriteRegDWORD HKLM "${UNINSTKEY}" "NoRepair" 1
  WriteRegDWORD HKLM "${UNINSTKEY}" "EstimatedSize" $1
SectionEnd

Section "Uninstall"
  SetShellVarContext all
  SetRegView 64
  ; $INSTDIR comes from the place the uninstaller sits; only ever work on a folder named ScriptKitty
  StrCpy $0 $INSTDIR 12 -12
  ${If} $0 != "\ScriptKitty"
    MessageBox MB_OK|MB_ICONSTOP "This does not look like the ScriptKitty folder ($INSTDIR). Nothing was removed." /SD IDOK
    SetErrorLevel 2
    Abort
  ${EndIf}

  ${If} ${FileExists} "$INSTDIR\uninstall.ps1"
    DetailPrint "Stopping ScriptKitty and removing it"
    DetailPrint "(the same steps as: sk uninstall)..."
    ${DisableX64FSRedirection}
    nsExec::ExecToLog '"$SYSDIR\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "$INSTDIR\uninstall.ps1"'
    Pop $0
    ${EnableX64FSRedirection}
    ${If} $0 != 0
      DetailPrint "Removing stopped (exit code $0); the Apps & Features"
      DetailPrint "entry is kept so this can be run again."
      MessageBox MB_OK|MB_ICONSTOP "ScriptKitty could not be removed completely (exit code $0). The details page says why. Run this again." /SD IDOK
      SetErrorLevel 2
      Abort
    ${EndIf}
  ${Else}
    DetailPrint "uninstall.ps1 is not there (a half-removed install):"
    DetailPrint "only the entries below are cleaned."
  ${EndIf}

  Delete "$SMPROGRAMS\${APP}.lnk"
  Delete "$INSTDIR\Uninstall.exe"
  Delete "$INSTDIR\scriptkitty.ico"
  RMDir "$INSTDIR"
  ; last, so that "the entry is gone" means "everything above has been done"
  DeleteRegKey HKLM "${UNINSTKEY}"
SectionEnd
