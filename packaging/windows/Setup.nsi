Unicode true
!include "MUI2.nsh"
!include "x64.nsh"
!include "LogicLib.nsh"
!define PRODUCT "SuperComputeScheduler"
!define REGKEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\SuperComputeScheduler"
!define EXE "SuperComputeScheduler.exe"
Name "SuperComputeScheduler ${VER}"
OutFile "${TARGET}"
InstallDir "$LOCALAPPDATA\Programs\SuperComputeScheduler"
RequestExecutionLevel user
SetCompressor /SOLID lzma
CRCCheck force
BrandingText "SuperComputeScheduler   /   Windows x64"
VIProductVersion "${VER}.0"
VIAddVersionKey "ProductName" "SuperComputeScheduler"
VIAddVersionKey "FileDescription" "SuperComputeScheduler Windows Setup"
VIAddVersionKey "ProductVersion" "${VER}"
VIAddVersionKey "FileVersion" "${VER}.0"
VIAddVersionKey "LegalCopyright" "SuperComputeScheduler contributors"

!define MUI_ICON "${ART}\app.ico"
!define MUI_UNICON "${ART}\app.ico"
!define MUI_WELCOMEFINISHPAGE_BITMAP "${ART}\splash.bmp"
!define MUI_WELCOMEPAGE_TITLE "安装 SuperComputeScheduler"
!define MUI_WELCOMEPAGE_TEXT "本机计算工作台   /   ${VER}$\r$\n$\r$\n包含客户端、管理员控制台、本机示例与独立运行环境。无需另装 Python。$\r$\n$\r$\n仅为当前 Windows 用户安装。升级前请完成活动任务并退出本软件。$\r$\n$\r$\n项目和连接资料独立保留。商业软件和许可需自行准备。"
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_INSTFILES
!define MUI_FINISHPAGE_RUN "$INSTDIR\${EXE}"
!define MUI_FINISHPAGE_RUN_TEXT "打开启动中心"
!define MUI_FINISHPAGE_SHOWREADME "$INSTDIR\docs\local-lab.html"
!define MUI_FINISHPAGE_SHOWREADME_NOTCHECKED
!define MUI_FINISHPAGE_SHOWREADME_TEXT "查看离线图解"
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "SimpChinese"

Function .onInit
  ${IfNot} ${RunningX64}
    MessageBox MB_OK|MB_ICONSTOP "需要 64 位 Windows。" /SD IDOK
    Abort
  ${EndIf}
  SetShellVarContext current
  ; Unregistered extraction must never replace the interactive installation.
  IfSilent 0 initialized
  StrCmp $INSTDIR "$LOCALAPPDATA\Programs\SuperComputeScheduler" 0 initialized
  SetErrorLevel 2
  Abort
initialized:
FunctionEnd

Section "SuperComputeScheduler"
  IfFileExists "$INSTDIR\*.*" 0 ready
  ReadINIStr $0 "$INSTDIR\scs-product.ini" "Application" "Name"
  StrCmp $0 "SuperComputeScheduler" ready
  MessageBox MB_OK|MB_ICONSTOP "此位置已有其他文件。请保留原有内容并联系管理员。" /SD IDOK
  Abort
ready:
  SetOutPath "$INSTDIR"
  WriteINIStr "$INSTDIR\scs-product.ini" "Application" "Name" "SuperComputeScheduler"
  File /r "${APP}\*.*"
  DetailPrint "校验程序文件…"
  ClearErrors
  ExecWait '"$INSTDIR\${EXE}" --verify' $0
  IfErrors failed
  IntCmp $0 0 verified failed failed
failed:
  MessageBox MB_OK|MB_ICONSTOP "文件校验未通过，请关闭本软件后重新安装。" /SD IDOK
  Abort
verified:
  WriteINIStr "$INSTDIR\scs-product.ini" "Application" "Version" "${VER}"
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  ; Silent extraction for offline validation and unpacking never registers this copy.
  IfSilent complete
  CreateDirectory "$SMPROGRAMS\SuperComputeScheduler"
  CreateShortcut "$SMPROGRAMS\SuperComputeScheduler\启动中心.lnk" "$INSTDIR\${EXE}"
  CreateShortcut "$SMPROGRAMS\SuperComputeScheduler\普通客户端.lnk" "$INSTDIR\${EXE}" "--client"
  CreateShortcut "$SMPROGRAMS\SuperComputeScheduler\管理端和服务.lnk" "$INSTDIR\${EXE}" "--server"
  CreateShortcut "$SMPROGRAMS\SuperComputeScheduler\本机双角色示例.lnk" "$INSTDIR\${EXE}" "--lab"
  CreateShortcut "$DESKTOP\SuperComputeScheduler.lnk" "$INSTDIR\${EXE}"
  WriteRegStr HKCU "${REGKEY}" "DisplayName" "SuperComputeScheduler"
  WriteRegStr HKCU "${REGKEY}" "DisplayVersion" "${VER}"
  WriteRegStr HKCU "${REGKEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "${REGKEY}" "DisplayIcon" "$INSTDIR\${EXE}"
  WriteRegStr HKCU "${REGKEY}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
  WriteRegDWORD HKCU "${REGKEY}" "NoModify" 1
  WriteRegDWORD HKCU "${REGKEY}" "NoRepair" 1
complete:
SectionEnd

Section "Uninstall"
  SetShellVarContext current
  ReadINIStr $0 "$INSTDIR\scs-product.ini" "Application" "Name"
  StrCmp $0 "SuperComputeScheduler" +2
  Abort
  ReadRegStr $0 HKCU "${REGKEY}" "InstallLocation"
  StrCmp $0 "$INSTDIR" 0 unregister_done
  Delete "$SMPROGRAMS\SuperComputeScheduler\启动中心.lnk"
  Delete "$SMPROGRAMS\SuperComputeScheduler\普通客户端.lnk"
  Delete "$SMPROGRAMS\SuperComputeScheduler\管理端和服务.lnk"
  Delete "$SMPROGRAMS\SuperComputeScheduler\本机双角色示例.lnk"
  RMDir "$SMPROGRAMS\SuperComputeScheduler"
  Delete "$DESKTOP\SuperComputeScheduler.lnk"
  DeleteRegKey HKCU "${REGKEY}"
unregister_done:
  !include "${ART}\remove.nsh"
  Delete "$INSTDIR\scs-product.ini"
  Delete "$INSTDIR\Uninstall.exe"
  RMDir "$INSTDIR"
SectionEnd
