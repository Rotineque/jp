; JP-Setup.exe: per user, no administrator prompt. makensis /DVERSION=1.0.0 /DJPDIR=... /DNOTESDIR=... /DICON=... /DOUT=... jp.nsi
Unicode true
ManifestDPIAware true
SetCompressor /SOLID lzma
SetCompressorDictSize 64
!include MUI2.nsh
!include LogicLib.nsh
!include x64.nsh
!include WinVer.nsh
!include FileFunc.nsh

!define UNKEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\JP-desktop"
Name "JP"
OutFile "${OUT}"
InstallDir "$LOCALAPPDATA\Programs\JP"
InstallDirRegKey HKCU "${UNKEY}" "InstallLocation"
RequestExecutionLevel user
BrandingText "JP ${VERSION}"
VIProductVersion "${VERSION}.0"
VIAddVersionKey ProductName "JP"
VIAddVersionKey FileDescription "JP installer"
VIAddVersionKey FileVersion "${VERSION}"
VIAddVersionKey ProductVersion "${VERSION}"
VIAddVersionKey LegalCopyright "JP"

!define MUI_ICON "${ICON}"
!define MUI_UNICON "${ICON}"
!define MUI_ABORTWARNING
!define MUI_WELCOMEPAGE_TITLE "Install JP"
!define MUI_WELCOMEPAGE_TEXT "JP finds jobs that fit you and makes a CV for each one from facts you confirmed.$\r$\n$\r$\nYou need:$\r$\n  -  Windows 10 or 11 (64-bit) with Microsoft Edge$\r$\n  -  an Anthropic API key with a few dollars of credit (JP shows you where to get one)$\r$\n$\r$\nJP keeps your data on this PC. It is installed only for your Windows account."
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_LICENSE "${NSISDIR_TERMS}"
!insertmacro MUI_PAGE_COMPONENTS
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
!define MUI_FINISHPAGE_RUN "$INSTDIR\JP.exe"
!define MUI_FINISHPAGE_RUN_TEXT "Open JP"
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "English"

; Installing over a running copy would leave a mix of old and new files.
!macro CloseCheck UN
Function ${UN}CloseCheck
  retry:
  ClearErrors
  ${If} ${FileExists} "$INSTDIR\JP.exe"
    FileOpen $0 "$INSTDIR\JP.exe" a
    ${If} ${Errors}
      MessageBox MB_RETRYCANCEL|MB_ICONEXCLAMATION "JP is open. Close it, then choose Retry." /SD IDCANCEL IDRETRY retry
      SetErrorLevel 2
      Quit
    ${EndIf}
    FileClose $0
  ${EndIf}
  ${If} ${FileExists} "$INSTDIR\notes\JP Notes.exe"
    FileOpen $0 "$INSTDIR\notes\JP Notes.exe" a
    ${If} ${Errors}
      MessageBox MB_RETRYCANCEL|MB_ICONEXCLAMATION "JP Notes is running (look for its icon near the clock). Quit it, then choose Retry." /SD IDCANCEL IDRETRY retry
      SetErrorLevel 2
      Quit
    ${EndIf}
    FileClose $0
  ${EndIf}
FunctionEnd
!macroend
!insertmacro CloseCheck ""
!insertmacro CloseCheck "un."

Function .onInit
  ${IfNot} ${RunningX64}
    MessageBox MB_ICONSTOP "JP needs 64-bit Windows." /SD IDOK
    Abort
  ${EndIf}
  ${IfNot} ${AtLeastWin10}
    MessageBox MB_ICONSTOP "JP needs Windows 10 or 11." /SD IDOK
    Abort
  ${EndIf}
FunctionEnd

Section "JP" SecJP
  SectionIn RO
  ; a folder that is not ours is never cleared
  ${If} ${FileExists} "$INSTDIR\*.*"
  ${AndIfNot} ${FileExists} "$INSTDIR\JP.exe"
    ${GetSize} "$INSTDIR" "/S=0B" $1 $2 $3
    ${If} $2 > 0
      MessageBox MB_ICONSTOP "This folder has other files in it. Go back and choose an empty folder." /SD IDOK
      Abort "The folder is not empty."
    ${EndIf}
  ${EndIf}
  Call CloseCheck
  RMDir /r "$INSTDIR\_internal"
  RMDir /r "$INSTDIR\licenses"
  SetOutPath "$INSTDIR"
  File /r "${JPDIR}\*.*"
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  CreateShortcut "$SMPROGRAMS\JP.lnk" "$INSTDIR\JP.exe"
  WriteRegStr HKCU "${UNKEY}" "DisplayName" "JP"
  WriteRegStr HKCU "${UNKEY}" "DisplayVersion" "${VERSION}"
  WriteRegStr HKCU "${UNKEY}" "DisplayIcon" "$INSTDIR\JP.exe"
  WriteRegStr HKCU "${UNKEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "${UNKEY}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
  WriteRegStr HKCU "${UNKEY}" "QuietUninstallString" '"$INSTDIR\Uninstall.exe" /S'
  WriteRegDWORD HKCU "${UNKEY}" "NoModify" 1
  WriteRegDWORD HKCU "${UNKEY}" "NoRepair" 1
  ; WebView2 draws JP's window; Windows 11 and an up-to-date Windows 10 have it
  ReadRegStr $0 HKLM "SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}" "pv"
  ${If} $0 == ""
    ReadRegStr $0 HKCU "Software\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}" "pv"
  ${EndIf}
  ${If} $0 == ""
    MessageBox MB_YESNO|MB_ICONINFORMATION "This PC is missing Microsoft Edge WebView2, which JP needs to open its window. It is free, from Microsoft.$\r$\n$\r$\nOpen Microsoft's download page now?" /SD IDNO IDNO skip
    ExecShell "open" "https://developer.microsoft.com/microsoft-edge/webview2/#download-section"
    skip:
  ${EndIf}
SectionEnd

Section "Meeting notes (JP Notes)" SecNotes
  RMDir /r "$INSTDIR\notes"
  SetOutPath "$INSTDIR\notes"
  File /r "${NOTESDIR}\*.*"
SectionEnd

Section "Desktop shortcut" SecDesk
  SetOutPath "$INSTDIR"
  CreateShortcut "$DESKTOP\JP.lnk" "$INSTDIR\JP.exe"
SectionEnd

Section -Size
  ${GetSize} "$INSTDIR" "/S=0K" $0 $1 $2
  IntFmt $0 "0x%08X" $0
  WriteRegDWORD HKCU "${UNKEY}" "EstimatedSize" "$0"
SectionEnd

!insertmacro MUI_FUNCTION_DESCRIPTION_BEGIN
  !insertmacro MUI_DESCRIPTION_TEXT ${SecJP} "Job search, scoring, CVs and application forms."
  !insertmacro MUI_DESCRIPTION_TEXT ${SecNotes} "Records and transcribes calls on this PC. Needs 8 GB of memory; downloads 5 to 12 GB of speech and notes models on first use. A modified version of Yogurt (MIT)."
  !insertmacro MUI_DESCRIPTION_TEXT ${SecDesk} "Puts JP on your desktop."
!insertmacro MUI_FUNCTION_DESCRIPTION_END

Section "Uninstall"
  ; only ever remove a folder that holds JP
  ${IfNot} ${FileExists} "$INSTDIR\JP.exe"
    Abort "JP is not in this folder."
  ${EndIf}
  Call un.CloseCheck
  RMDir /r "$INSTDIR\_internal"
  RMDir /r "$INSTDIR\licenses"
  RMDir /r "$INSTDIR\notes"
  Delete "$INSTDIR\JP.exe"
  Delete "$INSTDIR\TERMS.txt"
  Delete "$INSTDIR\Uninstall.exe"
  RMDir "$INSTDIR"
  Delete "$SMPROGRAMS\JP.lnk"
  Delete "$DESKTOP\JP.lnk"
  DeleteRegKey HKCU "${UNKEY}"
  DeleteRegValue HKCU "Software\Microsoft\Windows\CurrentVersion\Run" "jp-desktop.notes"
  ; the person's own files stay unless they say otherwise; a silent uninstall never deletes them
  MessageBox MB_YESNO|MB_ICONQUESTION|MB_DEFBUTTON2 "Delete your JP data too? That is your CV facts, jobs, tailored CVs, saved API key, and any meeting recordings and notes. This cannot be undone.$\r$\n$\r$\nChoose No to keep them." /SD IDNO IDNO keep
  RMDir /r "$LOCALAPPDATA\JP"
  RMDir /r "$APPDATA\JP Notes"
  keep:
SectionEnd
